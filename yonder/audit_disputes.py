"""Reconstruct dispute authority and clocks without the write handlers or deadline views."""

from collections import deque
from dataclasses import dataclass, field

from .audit_checks import Records, require
from .common import deadline_after, digest


# Read each append-only record once, in event order, without any evidence or reasons.
RECORDS = {
    'disputes': 'attempt_id,event_id,fallback_at',
    'offers': 'attempt_id,event_id,after_id,publisher_refund_g',
    'arbitration_seats': 'attempt_id,juror,case_id,replaceable_at',
    'seat_departures': 'attempt_id,juror,event_id,successor',
    'ballots': 'attempt_id,juror,event_id,publisher_refund_g',
    'initial_decisions': 'attempt_id,case_id,decision_id,publisher_refund_g,appeal_until',
    'appeals': 'attempt_id,event_id,fallback_at',
}


def check_panel(funding, terms, volunteers):
    rules = funding.panel
    require(rules.keys() <= {'juror_ids', 'reserve_ids', 'appeal_juror_ids', 'replacement_seconds', 'appeal_seconds'},
            'arbitration terms')
    jury = rules['juror_ids']
    reserves = rules.get('reserve_ids', [])
    appeal = rules.get('appeal_juror_ids', [])
    roster = jury + reserves + appeal
    target = terms.get('member_filter', {}).get('target_member_id')
    require(not funding.parent and not terms['allow_subcontract'] and len(jury) == 3 and
            len(set(roster)) == len(roster) and funding.publisher not in roster and target not in roster and
            (not funding.official or funding.official['authorizer_id'] not in roster), 'arbitration panel')
    require(set(roster) <= volunteers, 'jury consent at post')
    for key, wait, sizes in (('reserve_ids', 'replacement_seconds', (1, 2, 3)),
                             ('appeal_juror_ids', 'appeal_seconds', (3,))):
        require((key in rules) == (wait in rules), 'incomplete panel rules')
        if key in rules:
            require(len(rules[key]) in sizes and type(rules[wait]) is int and rules[wait] > 0, 'panel rules')


@dataclass
class Offer:
    event: str
    actor: str
    refund: int


@dataclass
class Dispute:
    task: str
    dispute: str
    last_at: str
    release_at: str
    reserves: deque
    used: set = field(default_factory=set)
    offer: Offer | None = None
    case: str | None = None
    pending: dict = field(default_factory=dict)
    votes: list = field(default_factory=list)
    initial_case: str | None = None
    decision: str | None = None
    appeal_until: str | None = None
    award: int | None = None
    appealed: bool = False


class Disputes(Records):
    def __init__(self, db):
        super().__init__(db, RECORDS)
        self.active = {}
        self.roots = {}
        self.related = {}

    def register(self, task, publisher, parent, official):
        root = self.roots[parent] if parent else task
        self.roots[task] = root
        self.related.setdefault(root, set()).add(publisher)
        if official:
            self.related[root].add(official['authorizer_id'])

    def participate(self, task, member):
        root = self.roots[task]
        if task != root:
            require(all(d.task != root or member not in d.used for d in self.active.values()), 'upstream juror')
        self.related[root].add(member)

    def eligible(self, task, volunteers):
        return volunteers - self.related[self.roots[task]]

    def draw(self, d, event, volunteers, size=3):
        pool = self.eligible(d.task, volunteers) - d.used
        if len(pool) < size:
            return []
        return sorted(pool, key=lambda member: (digest(event + ':' + member), member))[:size]

    def seat(self, d, attempt, juror, rules, at):
        wait = rules.get('replacement_seconds')
        replaceable = deadline_after(at, wait) if wait else None
        self.record('arbitration_seats', attempt, juror, d.case, replaceable)
        d.pending[juror] = replaceable
        d.used.add(juror)

    def vote(self, d, actor, data, rules, immediate):
        attempt, event, refund = data['attempt_id'], data['event_id'], data['publisher_refund_g']
        require(actor in d.pending and data['case_id'] == d.case, 'vote seat')
        del d.pending[actor]
        self.record('ballots', attempt, actor, event, refund)
        majority = refund in d.votes
        d.votes.append(refund)
        provisional = 'appeal_seconds' in rules and not d.appealed
        require(immediate == (majority and not provisional), 'award majority')
        if not majority and len(d.votes) < 3:
            return
        d.pending.clear()
        if majority:
            d.award = refund
        if provisional:
            d.initial_case = d.case
            d.decision = event
            d.appeal_until = deadline_after(data['at'], rules['appeal_seconds'])
            self.record('initial_decisions', attempt, d.case, event, d.award, d.appeal_until)
            d.release_at = d.appeal_until if majority else max(d.release_at, d.appeal_until)

    def member(self, action, actor, data, funding, worker, immediate, volunteers):
        attempt, event, at = data['attempt_id'], data['event_id'], data['at']
        rules = funding.panel or {}
        if action not in ('recuse', 'vote'):
            require(actor in (funding.publisher, worker), action + ' party')
        if action in ('vote', 'propose', 'settle'):
            refund = data['publisher_refund_g']
            require(type(refund) is int and 0 <= refund <= funding.amount, 'dispute refund')
        completed = immediate or action == 'settle'
        require(data['state'] == ('completed' if completed else 'disputed'), 'dispute state')
        if action == 'dispute':
            deadline = deadline_after(at, funding.fallback_seconds)
            require(attempt not in self.active and data['release_at'] == deadline, 'dispute opening')
            self.record('disputes', attempt, event, deadline)
            self.active[attempt] = Dispute(data['task_id'], event, at, deadline, deque(rules.get('reserve_ids', ())))
            if 'draw' in rules:
                require(data['case_id'] == event, 'automatic case')
                d = self.active[attempt]
                d.case = event
                for juror in self.draw(d, event, volunteers):
                    self.seat(d, attempt, juror, rules, at)
            return

        d = self.active[attempt]
        require(at >= d.last_at, action + ' dispute clock')
        require(at < d.release_at, action + ' after release deadline')
        d.last_at = at
        if action == 'propose':
            head = d.offer.event if d.offer else d.dispute
            require(data['after_id'] == head, 'offer head')
            self.record('offers', attempt, event, head, refund)
            d.offer = Offer(event, actor, refund)
        elif action == 'settle':
            require(d.offer and d.offer.event == data['offer_id'] and d.offer.actor != actor and
                    d.offer.refund == refund, 'settlement confirmation')
            del self.active[attempt]
        elif action in ('arbitrate', 'appeal'):
            require(data['case_id'] == event, 'case reference')
            if action == 'arbitrate':
                require(d.case is None and data['dispute_id'] == d.dispute, 'arbitration opening')
                panel = rules['juror_ids']
            else:
                require(d.decision and not d.appealed and data['decision_id'] == d.decision and
                        at < d.appeal_until, 'appeal decision')
                d.appealed = True
                d.votes.clear()
                d.release_at = deadline_after(at, funding.fallback_seconds)
                require(data['release_at'] == d.release_at, 'appeal deadline')
                self.record('appeals', attempt, event, d.release_at)
                panel = self.draw(d, event, volunteers) if 'draw' in rules else rules['appeal_juror_ids']
            d.case = event
            for juror in panel:
                self.seat(d, attempt, juror, rules, at)
        elif action in ('recuse', 'replace-juror'):
            juror = data['juror_id']
            require(data['case_id'] == d.case and juror in d.pending, 'departure seat')
            replaceable = d.pending.pop(juror)
            if 'draw' in rules:
                reserve = self.draw(d, event, volunteers, 1)
                successor = reserve[0] if reserve else None
            else:
                successor = d.reserves.popleft() if d.reserves else None
            if action == 'recuse':
                require(actor == juror, 'recusal actor')
            else:
                require(replaceable and at >= replaceable and successor, 'replacement wait or reserve')
            require(data['reserve_id'] == successor, 'reserve order')
            self.record('seat_departures', attempt, juror, event, successor)
            if successor:
                self.seat(d, attempt, successor, rules, at)
        else:
            require(action == 'vote', 'unknown dispute action')
            self.vote(d, actor, data, rules, immediate)

    def release(self, action, data, at, funding):
        d = self.active.pop(data['attempt_id'])
        if 'release_at' in data:
            require(data['dispute_id'] == d.dispute and data['release_at'] == d.release_at <= at, 'release timer')
            if d.award is not None:
                require(data['decision_id'] == d.decision, 'release decision')
                d.case = d.initial_case
        else:
            require(d.award is not None and at < d.release_at, 'immediate award')
        if d.award is not None:
            require(action == 'award-dispute' and data['case_id'] == d.case and
                    data['publisher_refund_g'] == d.award and data['treasury_g'] == 0, 'release award')
        else:
            require(action == 'fallback-dispute' and
                    (data['publisher_refund_g'], data['treasury_g']) == funding.fallback, 'release fallback')

    def finish(self, db):
        self.check_exhausted()
        # Observe the scanner and evidence projections only after reconstructing their inputs.
        timers = {(d.task, attempt, d.dispute, d.release_at, d.award) for attempt, d in self.active.items()}
        seats = {(attempt, juror, d.case, replaceable, d.release_at) for attempt, d in self.active.items()
                 for juror, replaceable in d.pending.items()}
        releases = db.execute('SELECT task_id,attempt_id,dispute_id,release_at,award_g FROM pending_releases')
        pending = db.execute('SELECT attempt_id,juror,case_id,replaceable_at,release_at FROM pending_seats')
        require(timers == set(map(tuple, releases)), 'release projection')
        require(seats == set(map(tuple, pending)), 'seat projection')
