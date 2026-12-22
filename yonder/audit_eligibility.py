"""Bind the original member filter to publication and replay changes in take authority."""

from dataclasses import dataclass
from itertools import combinations

from . import originals
from .audit_checks import AuditError, require
from .common import deadline_after
from .store import request_digest
from .outages import tick
from .parameters import MAX_DURATION, MAX_EXCLUSIONS


FIELDS = {'eligible', 'member_filter', 'eligibility_scope', 'has_exclusions', 'priority_until', 'priority_declined_at'}


def check_post_request(db, funding, data, terms, options):
    # The post receipt omits the private filter, but the idempotency fingerprint
    # covers it. Reconstruct only this request; never report its contents.
    title, criteria, created, fingerprint = db.execute('''SELECT c.title,c.criteria_bytes,t.created_at,e.request_hash
        FROM tasks t JOIN contracts c ON c.task_id=t.id AND c.version=1 JOIN events e ON e.id=?
        WHERE t.id=?''', (data['event_id'], data['task_id'])).fetchone()
    require(created == data['at'], 'publication time')
    request = dict(title=title, criteria=criteria, reward_g=funding.amount, deposit_g=funding.deposit, **options)
    request.update({k: terms[k] for k in ('tags', 'language', 'communication') if k in terms})
    if funding.official:
        request['budget_id'] = funding.official['budget_id']
    if funding.parent:
        request['parent_attempt_id'] = funding.parent
    check_contract_request('post', funding, request, fingerprint,
                           digest=lambda values: originals.stored_digest(db, data['event_id'], values, 'criteria'))


def check_contract_request(action, funding, request, fingerprint, digest=request_digest):
    # Both parties must confirm the same periods and subcontract terms.
    if funding.subcontract:
        request['allow_subcontract'] = True
    if funding.penalty:
        request['penalty'] = True

    # Only the four periods can be supplied explicitly at their default
    # values or omitted (at most 16 encodings, usually the first one).
    defaults = dict(duration_seconds=86400, extension_seconds=funding.duration_seconds,
                    review_seconds=259200, fallback_seconds=259200)
    optional = []
    for key, default in defaults.items():
        value = getattr(funding, key)
        if value == default:
            optional.append(key)
        else:
            request[key] = value
    for count in range(len(optional) + 1):
        for keys in combinations(optional, count):
            candidate = request | {key: defaults[key] for key in keys}
            if digest(candidate) == fingerprint:
                return
    raise AuditError(action + ' request')


@dataclass
class Eligibility:
    target: int | None
    excluded: list
    until: str | None
    rules: dict
    opened_at: str

    @classmethod
    def published(cls, db, funding, data, terms, members):
        at = tick(db, data['at'])
        rules = dict(eligible='one_other_member')
        options = {}
        filters = terms.get('member_filter', {})
        target = filters.get('target_member_id')
        excluded = filters.get('excluded_member_ids', [])
        until = terms.get('priority_until')
        require(isinstance(excluded, list) and len(excluded) <= MAX_EXCLUSIONS and
                len(set(excluded)) == len(excluded) and set(excluded) <= members and
                funding.publisher not in excluded, 'exclusion list')
        if target is not None:
            require(target in members and target != funding.publisher and target not in excluded and
                    (not funding.official or target != funding.official['authorizer_id']), 'target member')
            options['target_member_id'] = target
        if excluded:
            require(len(excluded) + 1 < len(members), 'exclusion list')
            options['excluded_member_ids'] = excluded
        if target or excluded:
            rules.update(eligible='target_only' if target else 'open_except', eligibility_scope='task_only',
                         has_exclusions=bool(excluded),
                         member_filter=dict(target_member_id=target, excluded_member_ids=excluded))
        if until is not None:
            seconds = (until - at) // 1000
            require(target and 0 < seconds <= MAX_DURATION and deadline_after(at, seconds) == until, 'priority period')
            rules.update(eligible='priority_then_open', priority_until=until)
            options['priority_seconds'] = seconds
        check_post_request(db, funding, data, terms, options)
        return cls(target, excluded, until, rules, at)

    @property
    def unfiltered(self):
        return self.target is None and not self.excluded

    def check_version(self, terms, at):
        require(at >= self.opened_at and {k: terms[k] for k in FIELDS & terms.keys()} == self.rules and
                terms.get('has_exclusions') is self.rules.get('has_exclusions'), 'eligibility terms')
        self.opened_at = at

    def decline(self, actor, at, data):
        require(actor == self.target and self.until and self.opened_at <= at < self.until and
                'priority_declined_at' not in self.rules and data.get('priority_declined_at') == data['at'], 'priority decline')
        self.rules['priority_declined_at'] = data['at']

    def check_worker(self, worker, at):
        released = self.until and (at >= self.until or 'priority_declined_at' in self.rules)
        require(at >= self.opened_at and worker not in self.excluded and
                (not self.target or worker == self.target or released), 'worker eligibility')
