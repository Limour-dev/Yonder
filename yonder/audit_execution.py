"""Replay execution time, segmented deposits and single-use grants without the write handlers."""

from dataclasses import dataclass

from . import transitions
from .audit_checks import Records, require
from .codes import PERMISSION
from .common import deadline_after, encode
from . import originals
from .store import request_digest
from .outages import tick
from .parameters import MAX_DURATION


RECORDS = {
    'attempts': 'id,task_id,version,worker,taken_at,deadline_at',
    'extensions': 'attempt_id,starts_at,deadline_at,lock_seq',
    'failure_notes': 'attempt_id,event_id,body_bytes',
    'submissions': 'attempt_id,submitted_at,review_until,event_id,body_bytes',
    'delegations': 'delegation_id,principal_id,agent_id,attempt_id,permission,amount_g,expires_at',
    'delegation_ends': 'delegation_id,event_id',
}


@dataclass
class Attempt:
    id: int
    worker: int
    locked: int
    last_execution_at: str
    segments: list  # contiguous (start, deadline, amount) intervals, not lock times
    claim: dict | None = None

    @property
    def deadline(self):
        return self.segments[-1][1]

    def record_execution(self, at):
        # A child publication also advances the parent's clock, not its deadline.
        require(self.last_execution_at <= at < self.deadline, 'execution window')
        self.last_execution_at = at

    def receipt(self, data, state, reward, review):
        require(data['state'] == state and data['deadline_at'] == self.deadline and
                data['deposit_g'] == self.segments[0][2] and data['total_deposit_g'] == self.locked and
                data['reward_g'] == reward and data['review_seconds'] == review, 'execution receipt')


class Execution(Records):
    def __init__(self, db):
        super().__init__(db, RECORDS)
        self.db = db
        self.grants = {}

    def check_request(self, action, data, fingerprint):
        # Match private inputs in this snapshot only. Do not retain the body in
        # replay state, copy it into receipts or include it in diagnostics.
        if action == 'delegate':
            request = {k: data[k] for k in ('attempt_id', 'agent_id', 'permission', 'duration_seconds')}
            if data['permission'] == 'extend':
                request['add_deposit_g'] = data['add_deposit_g']
            else:
                require('add_deposit_g' not in data, 'task delegation')
        elif action == 'revoke-delegation':
            request = dict(delegation_id=data['delegation_id'])
        else:
            attempt = data['attempt_id']
            request = (dict(delegation_id=data['delegation_id']) if action.startswith('proxy-')
                       else dict(attempt_id=attempt))
            if action in ('extend', 'proxy-extend'):
                request['add_deposit_g'] = data['add_deposit_g']
            elif action == 'abandon':
                row = next(self.rows['failure_notes'], None)
                require(row is not None and row[:2] == (attempt, data['event_id']), 'failure_notes record')
                request['body'] = row['body_bytes']
            else:
                row = next(self.rows['submissions'], None)
                require(row is not None and row[:3] == (attempt, data['at'], data['review_until']), 'submission record')
                request['body'] = row['body_bytes']
        problem = 'task delegation request' if 'delegation_id' in data else 'execution request'
        if 'body' in request:
            require(row['event_id'] == data['event_id'], problem)
            digest = originals.stored_digest(self.db, row['event_id'], request, 'body')
        else:
            digest = request_digest(request)
        require(digest == fingerprint, problem)

    def take(self, data, actor, funding):
        at, obj = data['at'], data['attempt_id']
        start = tick(self.db, at)
        deadline = deadline_after(start, funding.duration_seconds)
        require(deadline <= funding.execution_until, 'take limit')
        self.record('attempts', obj, data['task_id'], funding.version, actor, at, deadline)
        return Attempt(obj, actor, funding.deposit, start, [(start, deadline, funding.deposit)])

    def check_extension(self, attempt, funding):
        end = deadline_after(attempt.deadline, funding.extension_seconds)
        require(end <= funding.execution_until and end <= deadline_after(attempt.segments[0][0], 604800),
                'extension limit')
        return end

    def extend(self, attempt, data, funding, seq):
        start = attempt.deadline
        end = self.check_extension(attempt, funding)
        require(data['add_deposit_g'] == attempt.locked and data['deadline_at'] == end, 'extension terms')
        self.record('extensions', attempt.id, start, end, seq)
        attempt.segments.append((start, end, attempt.locked))
        attempt.locked *= 2

    def end(self, attempt, action, actor, data, at, funding):
        if action == 'timeout':
            require(actor is None and at >= attempt.deadline, 'premature timeout')
            ended = attempt.deadline
        else:
            require(actor == attempt.worker, 'abandon actor')
            ended = at
        if funding.penalty:
            segments = []
            for start, stop, amount in attempt.segments:
                length = stop - start
                used = ended - start
                cap = (amount * min(length, max(0, used)) + length - 1) // length
                segments.append(dict(start=start, deadline=stop, lock_g=amount, cap_g=cap))
            attempt.claim = dict(reason=action, ended_at=ended, segments=segments, cap_g=sum(s['cap_g'] for s in segments))
            require(encode(data['penalty_claim']) == encode(attempt.claim), 'penalty claim')
        return ended

    def reopen(self, attempt, data, at, funding, ended, deduction):
        require(data['deadline_at'] == attempt.deadline and data['attempt_id'] == attempt.id, 'reopen deadline')
        until = deadline_after(ended, 604800)
        if at >= until or deadline_after(at, funding.duration_seconds) > funding.execution_until:
            require(data['state'] == 'cancelled', 'late reopen')
            deduction = 0
        else:
            require(data['state'] == 'open', 'missing reopen')
            cutoff = funding.execution_until - funding.duration_seconds * 1000 + 1
            funding.open_until = min(until, cutoff)
        require(data['refund_g'] == attempt.locked - deduction and data['forfeit_g'] == deduction, 'deposit split')

    def grant(self, obj, actor, data, attempt, funding, accounts):
        agent, permission = data['agent_id'], data['permission']
        amount = attempt.locked if permission == 'extend' else 0
        if permission == 'extend':
            self.check_extension(attempt, funding)
        duration = data['duration_seconds']
        require(type(duration) is int and 0 < duration <= MAX_DURATION, 'delegation duration')
        expires = deadline_after(data['at'], duration)
        require(obj == data['delegation_id'] == data['event_id'] and data['principal_id'] == actor == attempt.worker
                and agent not in (actor, funding.publisher) and agent in accounts and funding.delegable
                and permission in ('submit', 'extend')
                and data.get('add_deposit_g', 0) == amount and data['expires_at'] == expires, 'task delegation')
        attempt.record_execution(tick(self.db, data['at']))
        grant = actor, agent, attempt.id, permission, amount, expires
        self.record('delegations', obj, actor, agent, attempt.id, PERMISSION.index(permission), amount, expires)
        self.grants[obj] = grant, data['at']

    def close_grant(self, action, obj, actor, data, worker=None):
        # Revocation can happen even after expiry, submission or a new attempt.
        key = data['delegation_id']
        require(key in self.grants, 'task delegation')
        grant, issued = self.grants.pop(key)
        principal, agent, attempt, permission, amount, expires = grant
        require(data['at'] >= issued, 'delegation before issuance')
        require(data['principal_id'] == principal and data['agent_id'] == agent, 'task delegation')
        if action == 'revoke-delegation':
            require(obj == key and actor == principal, 'delegation revocation')
        else:
            require(obj == attempt and actor == agent and worker == principal and action == 'proxy-' + permission
                    and data.get('add_deposit_g', 0) == amount and data['at'] < expires, 'task delegation')
        self.record('delegation_ends', key, data['event_id'])

    def finish(self, db, active, stakes):
        self.check_exhausted()
        # Only now compare the scan inputs. Submitted attempts still hold their deposits,
        # but must not be timed out, even if the execution deadline has passed.
        expected = {(task, stakes[task].version, a.id, a.deadline, a.locked)
                    for task, a in active.items() if not a.claim and stakes[task].review_until is None}
        for row in db.execute(transitions.ACTIVE):
            timer = tuple(row)
            require(timer in expected, 'active task timer')
            expected.remove(timer)
        require(not expected, 'missing active task timer')
