"""Member balances, payment history and voluntary contributions to open commissions."""

import json

from . import income, jury_pool
from .common import encode
from .history import transfer_history
from .parameters import check_fields
from .settlement import next_open_version
from .store import Problem, transfer, wallet
from .task_state import CONFLICT, check_open_time, task_by_id

FIELDS = {
    'wallet': {}, 'history': {'before': int},
    'ubi': {}, 'claim-ubi': {'amount_g': int}, 'gift': {'member_id': 16, 'amount_g': int},
    'sponsor': {'task_id': 16, 'version': int, 'amount_g': int},
}


def validate(action, data, key):
    fields = FIELDS[action].copy()
    if action in ('history', 'ubi') and 'with_account' in data:
        fields['with_account'] = bool
    if action == 'history':
        # Filters are mutually exclusive: leave any second one as an extra field.
        for name in ('event_id', 'task_id', 'payments', 'counterparty_id'):
            if name in data:
                fields[name] = bool if name == 'payments' else 16
                break
    check_fields(data, fields)


def query(db, actor, action, data, now, page):
    if action == 'ubi':
        return income.status(db, actor, now)
    if action == 'wallet':
        return wallet(db, actor)
    return transfer_history(db, actor, page, **data)


def sponsorship_open(db, actor, row, terms):
    return (row['state'] == 'open' and terms['eligible'] == 'one_other_member'
            and not row['parent_attempt_id']
            and not jury_pool.judging_tree(db, row['task_id'], actor)
            and terms.get('sponsorship_count', 0) < income.MAX_SPONSORSHIPS)


def mutate(db, actor, action, data, event, now):
    if action in ('claim-ubi', 'gift'):
        return income.mutate(db, actor, action, data, event, now)
    if action == 'sponsor':
        task, amount = data['task_id'], data['amount_g']
        row = task_by_id(db, task)
        terms = json.loads(row['terms'])
        if data['version'] != row['version'] or not sponsorship_open(db, actor, row, terms):
            raise Problem(*CONFLICT)
        check_open_time(db, row, terms, now)
        jury_pool.require_available(db, task, row['publisher'], terms, actor)
        income.check_surplus(db, actor, amount, now)
        transfer(db, event, 'sponsor', event, actor, task, amount)
        terms['sponsorship_count'] = terms.get('sponsorship_count', 0) + 1
        terms['sponsored_g'] = terms.get('sponsored_g', 0) + amount
        result = next_open_version(db, row, encode(terms).decode(), amount, sponsor_event=event)
        return task, result | {'amount_g': amount}
    raise AssertionError('missing economy handler')
