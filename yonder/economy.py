"""Member balances, payment history and voluntary contributions to open commissions."""

import json

from . import income, jury_pool, statements
from .common import encode
from .history import transfer_history
from .settlement import next_open_version
from .store import Problem, transfer, wallet
from .task_state import CONFLICT, check_open_time, task_by_id



def query(call):
    db, actor, action, data, now, page = call.db, call.actor, call.action, call.data, call.now, call.page
    if action == 'ubi':
        return income.status(db, actor, now)
    if action == 'wallet':
        return wallet(db, actor)
    data.pop('page_size', None)
    result = transfer_history(db, actor, page, **data)
    if data.get('attempt_id') and not data['before']:
        if summary := statements.for_history(db, actor, data['attempt_id'], now, page):
            result['statement'] = summary
    return result


def sponsorship_open(db, actor, row, terms):
    return (row['state'] == 'open' and terms['eligible'] == 'one_other_member'
            and not row['parent_attempt_id']
            and not jury_pool.judging_tree(db, row['task_id'], actor))


def mutate(call, event):
    db, actor, action, data, now = call.db, call.actor, call.action, call.data, call.now
    if action in ('claim-ubi', 'gift'):
        return income.mutate(db, actor, action, data, event, now)
    if action == 'sponsor':
        task, amount = data['task_id'], data['amount_g']
        row = task_by_id(db, task)
        terms = json.loads(row['terms'])
        if data['version'] != row['version'] or not sponsorship_open(db, actor, row, terms):
            raise Problem(*CONFLICT)
        check_open_time(db, row, terms, now)
        income.check_surplus(db, actor, amount, now)
        transfer(db, event, 'sponsor', event, actor, task, amount)
        terms['sponsorship_count'] = terms.get('sponsorship_count', 0) + 1
        terms['sponsored_g'] = terms.get('sponsored_g', 0) + amount
        result = next_open_version(db, row, encode(terms).decode(), amount, sponsor_event=event)
        return task, result | {'amount_g': amount}
    raise AssertionError('missing economy handler')
