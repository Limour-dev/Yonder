"""Replay execution time, deposits and single-use grants without the write handlers."""

from dataclasses import dataclass

from . import transitions
from .audit_checks import Records, require
from .codes import PERMISSION
from .common import deadline_after
from . import originals
from .store import request_digest
from .outages import tick
from .parameters import MAX_TERM_SECONDS


RECORDS = {
    'attempts': 'id,task_id,version,worker,taken_at,deadline_at',
    'extensions': 'attempt_id,starts_at,deadline_at,event_id',
    'failure_notes': 'attempt_id,event_id,body_bytes',
    'submissions': 'attempt_id,submitted_at,review_until,event_id,body_bytes',
    'delegations': 'delegation_id,principal_id,agent_id,attempt_id,permission,expires_at',
    'delegation_ends': 'delegation_id,event_id',
}


@dataclass
class Attempt:
    id: int
    worker: int
    locked: int
    last_execution_at: int
    start: int
    deadline: int
    last_extension: int | None = None
    offer: tuple | None = None

    def record_execution(self, at):
        # A child publication also advances the parent's clock, not its deadline.
        require(self.last_execution_at <= at < self.deadline, 'execution window')
        self.last_execution_at = at

    def receipt(self, data, state, reward, review):
        require(data['state'] == state and data['deadline_at'] == self.deadline and
                data['deposit_g'] == self.locked and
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
        elif action == 'revoke-delegation':
            request = dict(delegation_id=data['delegation_id'])
        else:
            attempt = data['attempt_id']
            request = (dict(delegation_id=data['delegation_id']) if action.startswith('proxy-')
                       else dict(attempt_id=attempt))
            if action in ('extend', 'proxy-extend'):
                request['extension_seconds'] = data['extension_seconds']
                if action == 'extend':
                    link = 'after_id' if 'after_id' in data else 'offer_id'
                    request[link] = data[link]
            if action == 'abandon':
                row = next(self.rows['failure_notes'], None)
                require(row is not None and row[:2] == (attempt, data['event_id']), 'failure_notes record')
                request['body'] = row['body_bytes']
            elif action in ('submit', 'proxy-submit'):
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
        require('specified_terms' not in data, 'unexpected worker terms')
        at, obj = data['at'], data['attempt_id']
        start = tick(self.db, at)
        deadline = deadline_after(start, funding.duration_seconds)
        require(deadline <= funding.execution_until, 'take limit')
        self.record('attempts', obj, data['task_id'], funding.version, actor, at, deadline)
        return Attempt(obj, actor, funding.deposit, start, start, deadline)

    def check_extension(self, attempt, funding, seconds):
        require(type(seconds) is int and 0 < seconds <= 604800, 'extension period')
        end = deadline_after(attempt.deadline, seconds)
        require(end <= funding.execution_until and end <= deadline_after(attempt.start, 604800),
                'extension limit')
        return end

    def extend(self, attempt, data, funding, actor):
        seconds = data['extension_seconds']
        end = self.check_extension(attempt, funding, seconds)
        require(actor in (funding.publisher, attempt.worker), 'extension actor')
        if 'after_id' in data:
            require('offer_id' not in data and data['after_id'] == (attempt.last_extension or attempt.id)
                    and data['proposer_id'] == actor and data['proposed_deadline_at'] == end, 'extension proposal')
            attempt.offer = actor, seconds
        else:
            other = funding.publisher if actor == attempt.worker else attempt.worker
            require('delegation_id' not in data and data['offer_id'] == attempt.last_extension
                    and attempt.offer == (other, seconds), 'extension consent')
            self.record('extensions', attempt.id, attempt.deadline, end, data['event_id'])
            attempt.deadline = end
            attempt.offer = None
        attempt.last_extension = data['event_id']

    def end(self, attempt, action, actor, data, at, funding):
        if action == 'timeout':
            require(actor is None and at >= attempt.deadline, 'premature timeout')
            ended = attempt.deadline
        else:
            require(actor == attempt.worker, 'abandon actor')
            ended = at
        return ended

    def reopen(self, attempt, data, at, funding, ended):
        require(data['deadline_at'] == attempt.deadline and data['attempt_id'] == attempt.id, 'reopen deadline')
        until = deadline_after(ended, 604800)
        if at >= until or deadline_after(at, funding.duration_seconds) > funding.execution_until:
            require(data['state'] == 'cancelled', 'late reopen')
        else:
            require(data['state'] == 'open', 'missing reopen')
            cutoff = funding.execution_until - funding.duration_seconds * 1000 + 1
            funding.open_until = min(until, cutoff)
        require(data['refund_g'] == attempt.locked, 'deposit refund')

    def grant(self, obj, actor, data, attempt, funding, accounts):
        agent, permission = data['agent_id'], data['permission']
        if permission == 'extend':
            self.check_extension(attempt, funding, 1)
        duration = data['duration_seconds']
        require(type(duration) is int and 0 < duration <= MAX_TERM_SECONDS, 'delegation duration')
        expires = deadline_after(data['at'], duration)
        require(obj == data['delegation_id'] == data['event_id'] and data['principal_id'] == actor == attempt.worker
                and agent not in (actor, funding.publisher) and agent in accounts and funding.delegable
                and permission in ('submit', 'extend')
                and data['expires_at'] == expires, 'task delegation')
        attempt.record_execution(tick(self.db, data['at']))
        grant = actor, agent, attempt.id, permission, expires
        self.record('delegations', obj, actor, agent, attempt.id, PERMISSION.index(permission), expires)
        self.grants[obj] = grant, data['at']

    def close_grant(self, action, obj, actor, data, worker=None):
        # Revocation can happen even after expiry, submission or a new attempt.
        key = data['delegation_id']
        require(key in self.grants, 'task delegation')
        grant, issued = self.grants.pop(key)
        principal, agent, attempt, permission, expires = grant
        require(data['at'] >= issued, 'delegation before issuance')
        require(data['principal_id'] == principal and data['agent_id'] == agent, 'task delegation')
        if action == 'revoke-delegation':
            require(obj == key and actor == principal, 'delegation revocation')
        else:
            require(obj == attempt and actor == agent and worker == principal and action == 'proxy-' + permission
                    and data['at'] < expires, 'task delegation')
        self.record('delegation_ends', key, data['event_id'])

    def finish(self, db, active, stakes):
        self.check_exhausted()
        # Only now compare the scan inputs. Submitted attempts still hold their deposits,
        # but must not be timed out, even if the execution deadline has passed.
        expected = {(task, stakes[task].version, a.id, a.deadline, a.locked)
                    for task, a in active.items() if stakes[task].review_until is None}
        for row in db.execute(transitions.ACTIVE):
            timer = tuple(row)
            require(timer in expected, 'active task timer')
            expected.remove(timer)
        require(not expected, 'missing active task timer')
