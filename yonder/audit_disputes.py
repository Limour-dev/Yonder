"""Reconstruct dispute authority and clocks without the write handlers or deadline views."""

from dataclasses import dataclass, field

from .audit_checks import Records, require
from .common import deadline_after, digest, encode
from .store import request_digest
from .outages import tick


def check_items(items):
    require(type(items) is list and len(items) <= 16 and
            all(type(i) is str and 1 <= len(i) <= 128 and i.isprintable() and i.strip() == i and
                not i.startswith('yonder:hpke:') for i in items) and len(items) == len(set(items)), 'license items')


def check_vote_request(db, event, data, fingerprint):
    # Rebuild the signed request, not the derived payout or decision. Never print the rationale.
    ballot = db.execute('SELECT body FROM ballots WHERE event_id=?', (event,)).fetchone()
    require(ballot, 'missing ballots record')
    v = data['verdict']
    request = dict(attempt_id=data['attempt_id'], case_id=data['case_id'], body=ballot[0],
                   publisher_refund_g=data['publisher_refund_g'], performance=v['performance'], liability=v['liability'])
    if v['performance'] == 'missing':
        request['deduction_g'] = v['deduction_g']
    if v['license_items']:
        request['license_items'] = v['license_items']
    require(request_digest(request) == fingerprint, 'ballots request')


# Replay append-only records in event order, independently of request fingerprints.
RECORDS = {
    'jury_draws': 'event_id,nonce',
    'disputes': 'attempt_id,event_id,initial_until,unresolved_until',
    'offers': 'attempt_id,event_id,after_id,publisher_refund_g',
    'arbitration_seats': 'attempt_id,juror,case_id',
    'seat_departures': 'attempt_id,juror,event_id,successor',
    'ballots': 'attempt_id,juror,event_id,publisher_refund_g,verdict',
    'initial_decisions': 'attempt_id,case_id,decision_id,publisher_refund_g,appeal_until',
    'appeals': 'attempt_id,event_id,fallback_at',
}


@dataclass
class Offer:
    event: int
    actor: int
    refund: int
    items: list


@dataclass
class Dispute:
    task: int
    dispute: int
    last_at: str
    release_at: str
    initial_until: str
    used: set = field(default_factory=set)
    offer: Offer | None = None
    case: int | None = None
    pending: set = field(default_factory=set)
    votes: list = field(default_factory=list)
    initial_case: int | None = None
    decision: int | None = None
    appeal_until: str | None = None
    award: int | None = None
    verdict: str | None = None
    appealed: bool = False
    claim: dict | None = None


class Disputes(Records):
    def __init__(self, db):
        super().__init__(db, RECORDS)
        self.db = db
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
        require(all(self.roots[d.task] != root or member not in d.used for d in self.active.values()), 'tree juror')
        self.related[root].add(member)

    def eligible(self, task, volunteers):
        return volunteers - self.related[self.roots[task]]

    def draw(self, d, event, volunteers, size=3):
        draw = next(self.rows['jury_draws'], None)
        require(draw is not None and draw[0] == event, 'jury draw')
        nonce = draw[1].hex()
        pool = self.eligible(d.task, volunteers) - d.used
        if len(pool) < size:
            return []
        return sorted(pool, key=lambda member: (digest(f'{nonce}:{member:016x}'), member))[:size]

    def seat(self, d, attempt, juror):
        self.record('arbitration_seats', attempt, juror, d.case)
        d.pending.add(juror)
        d.used.add(juror)

    def vote(self, d, actor, data, funding, immediate):
        attempt, event, refund = data['attempt_id'], data['event_id'], data['publisher_refund_g']
        require(actor in d.pending and data['case_id'] == d.case, 'vote seat')
        d.pending.remove(actor)
        v = data['verdict']
        paid = funding.amount - refund
        items = v['license_items']
        check_items(items)
        performance = v['performance']
        deduction = v['deduction_g']
        if d.claim:
            require(performance == 'missing' and refund == 0 and not items, 'non-delivery vote')
            require(type(deduction) is int and 0 <= deduction <= d.claim['cap_g'] and
                    (v['liability'] == 'breach' or (not deduction and v['liability'] == 'none')), 'penalty vote')
            paid = 0
        else:
            require((performance == 'full' and refund == 0 and not items) or
                    (performance == 'partial' and items and paid > 0) or
                    (performance == 'rejected' and paid == 0 and not items), 'delivery performance')
            require(v['liability'] == 'none' or (performance == 'rejected' and v['liability'] == 'intentional_false'),
                    'delivery liability')
            deduction = 0
        verdict = encode(dict(performance=performance, initial_paid_g=paid, license_items=items,
                              liability=v['liability'], deduction_g=deduction)).decode()
        require(encode(v).decode() == verdict, 'delivery award')
        self.record('ballots', attempt, actor, event, refund, verdict)
        majority = verdict in d.votes
        d.votes.append(verdict)
        provisional = not d.appealed
        require(immediate == (majority and not provisional), 'award majority')
        if not majority and len(d.votes) < 3:
            return
        d.pending.clear()
        if majority:
            d.award = refund
            d.verdict = verdict
        if provisional:
            d.initial_case = d.case
            d.decision = event
            d.appeal_until = deadline_after(tick(self.db, data['at']), funding.panel['appeal_seconds'])
            self.record('initial_decisions', attempt, d.case, event, d.award, d.appeal_until)
            d.release_at = d.appeal_until

    def member(self, action, actor, data, funding, worker, immediate, volunteers, claim=None):
        attempt, event, at = data['attempt_id'], data['event_id'], tick(self.db, data['at'])
        rules = funding.panel or {}
        if action not in ('recuse', 'vote', 'review-expired', 'timeout'):
            require(actor in (funding.publisher, worker), action + ' party')
        if action in ('vote', 'propose', 'settle'):
            refund = data['publisher_refund_g']
            require(type(refund) is int and 0 <= refund <= funding.amount, 'dispute refund')
        completed = immediate or action == 'settle'
        if immediate and self.active[attempt].claim:
            require(data['state'] in ('open', 'cancelled'), 'penalty closure')
        else:
            require(data['state'] == ('completed' if completed else 'disputed'), 'dispute state')
        if claim or action in ('dispute', 'review-expired'):
            start = claim['ended_at'] if claim else funding.review_until if action == 'review-expired' else at
            initial = deadline_after(start, funding.fallback_seconds)
            deadline = deadline_after(initial, rules['appeal_seconds'])
            require(attempt not in self.active and data['initial_until'] == initial and
                    data['release_at'] == deadline, 'dispute opening')
            self.record('disputes', attempt, event, initial, deadline)
            require(data['case_id'] == event, 'automatic case')
            d = self.active[attempt] = Dispute(data['task_id'], event, at, deadline, initial, case=event, claim=claim)
            for juror in self.draw(d, event, volunteers):
                self.seat(d, attempt, juror)
            return

        d = self.active[attempt]
        require(not d.claim or action not in ('propose', 'settle'), 'no delivery to settle')
        require(at >= d.last_at, action + ' dispute clock')
        require(at < d.release_at, action + ' after release deadline')
        d.last_at = at
        if not d.decision and at >= d.initial_until:
            require(action not in ('vote', 'recuse'), 'initial voting deadline')
            if action == 'appeal':
                d.decision = d.dispute
                d.appeal_until = d.release_at
                d.pending.clear()
        if action in ('propose', 'settle'):
            items = data['license_items']
            check_items(items)
            require(bool(items) == (refund < funding.amount), 'settlement scope')
        if action == 'propose':
            head = d.offer.event if d.offer else d.dispute
            require(data['after_id'] == head, 'offer head')
            self.record('offers', attempt, event, head, refund)
            d.offer = Offer(event, actor, refund, items)
        elif action == 'settle':
            require(d.offer and d.offer.event == data['offer_id'] and d.offer.actor != actor and
                    d.offer.refund == refund and d.offer.items == items, 'settlement confirmation')
            del self.active[attempt]
        elif action == 'appeal':
            require(data['case_id'] == event, 'case reference')
            require(d.decision and not d.appealed and data['decision_id'] == d.decision and
                    at < d.appeal_until, 'appeal decision')
            d.appealed = True
            d.votes.clear()
            d.release_at = deadline_after(at, funding.fallback_seconds)
            require(data['release_at'] == d.release_at, 'appeal deadline')
            self.record('appeals', attempt, event, d.release_at)
            panel = self.draw(d, event, volunteers)
            d.case = event
            for juror in panel:
                self.seat(d, attempt, juror)
        elif action == 'recuse':
            juror = data['juror_id']
            require(data['case_id'] == d.case and juror in d.pending, 'departure seat')
            d.pending.remove(juror)
            successor = next(iter(self.draw(d, event, volunteers, 1)), None)
            require(actor == juror, 'recusal actor')
            require(data['reserve_id'] == successor, 'reserve order')
            self.record('seat_departures', attempt, juror, event, successor)
            if successor:
                self.seat(d, attempt, successor)
        else:
            require(action == 'vote', 'unknown dispute action')
            self.vote(d, actor, data, funding, immediate)

    def release(self, action, data, at, funding):
        d = self.active.pop(data['attempt_id'])
        if 'release_at' in data:
            require(data['dispute_id'] == d.dispute and data['release_at'] == d.release_at <= at, 'release timer')
            if d.award is not None:
                require(data['decision_id'] == d.decision, 'release decision')
                d.case = d.initial_case
        else:
            require(d.award is not None and at < d.release_at, 'immediate award')
        if d.claim:
            if d.award is None:
                require(action == 'fallback-dispute' and 'verdict' not in data, 'penalty fallback')
            else:
                require(action == 'award-dispute' and data['case_id'] == d.case and
                        encode(data['verdict']).decode() == d.verdict, 'penalty award')
            return
        if d.award is not None:
            require(action == 'award-dispute' and data['case_id'] == d.case and
                    encode(data['verdict']).decode() == d.verdict and
                    data['publisher_refund_g'] == d.award and data['treasury_g'] == 0, 'release award')
        else:
            require(action == 'fallback-dispute' and 'verdict' not in data and
                    (data['publisher_refund_g'], data['treasury_g']) == funding.fallback, 'release fallback')

    def finish(self, db):
        self.check_exhausted()
        # Observe the scanner and evidence projections only after reconstructing their inputs.
        timers = set()
        seats = set()
        for attempt, d in self.active.items():
            initial = None if d.decision else d.initial_until
            timers.add((d.task, attempt, d.dispute, d.release_at, d.award, initial))
            seats.update((attempt, juror, d.case, initial or d.release_at) for juror in d.pending)
        releases = db.execute('SELECT task_id,attempt_id,dispute_id,release_at,award_g,initial_until FROM pending_releases')
        pending = db.execute('SELECT attempt_id,juror,case_id,release_at FROM pending_seats')
        require(timers == set(map(tuple, releases)), 'release projection')
        require(seats == set(map(tuple, pending)), 'seat projection')
