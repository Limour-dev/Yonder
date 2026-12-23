"""Publish, withdraw and perform commissions. Subcontracts fund their own escrow."""

import json

from . import fund, jury_pool, opportunities, originals
from .common import COMMUNICATION, deadline_after, encode
from .opportunities import priority_active
from .outages import tick
from .parameters import check_fields
from .settlement import cancel_task, next_open_version
from .store import FORBIDDEN, MAX_G, Problem, transfer, uid
from .task_state import (CONFLICT, REVIEW_LIMIT, check_execution_time, check_open_time, periods,
                         task_by_id, waiting_terms)
from .transitions import advance, checked_task

FIELDS = {
    'post': {'title': None, 'criteria': originals.validate, 'reward_g': int},
    'take': {'task_id': 16, 'version': int},
    'decline-priority': {'task_id': 16, 'version': int},
    'cancel': {'task_id': 16, 'version': int},
    'extend': {'attempt_id': 16, 'extension_seconds': int},
    'submit': {'attempt_id': 16, 'body': originals.validate}, 'accept': {'attempt_id': 16},
    'abandon': {'attempt_id': 16, 'body': originals.validate},
}


def check_communication(notes, criteria):
    if type(notes) is not dict or not notes or not notes.keys() <= set(COMMUNICATION):
        raise Problem('invalid_fields', 'supply known communication fields or omit communication')
    if isinstance(criteria, dict):
        if any(type(n) is not int or n <= 0 for n in notes.values()) or sum(notes.values()) >= criteria['bytes']:
            raise Problem('invalid_fields', 'check note lengths and criteria')
    else:
        for value in notes.values():
            if not isinstance(value, str):
                raise Problem(*originals.INVALID)
            originals.validate(value)


def check_subcontract(value):
    if type(value) is not bool:
        raise Problem('invalid_fields', 'allow_subcontract must be boolean')


def validate(action, data, key):
    fields = FIELDS[action].copy()
    if action == 'post':
        if 'deposit_g' in data:
            fields['deposit_g'] = int
        if 'parent_attempt_id' in data:
            fields['parent_attempt_id'] = 16
        fields.update({k: v for k, v in opportunities.LABELS.items() if k in data})
        if 'communication' in data:
            fields['communication'] = lambda notes: check_communication(notes, data['criteria'])
        if 'budget_id' in data and 'parent_attempt_id' not in data:
            fields['budget_id'] = 16
        if 'target_member_id' in data:
            fields['target_member_id'] = 16
            if 'priority_seconds' in data:
                fields['priority_seconds'] = int
        if 'excluded_member_ids' in data:
            fields['excluded_member_ids'] = list
    if action == 'extend':
        fields['offer_id' if 'offer_id' in data else 'after_id'] = 16
    if action in ('post', 'take'):
        fields.update({key: int for key in periods(data) if key in data})
        if 'allow_subcontract' in data:
            fields['allow_subcontract'] = check_subcontract
    check_fields(data, fields, bounds={'review_seconds': (1, REVIEW_LIMIT), 'fallback_seconds': (1, REVIEW_LIMIT),
                                       'deposit_g': (0, MAX_G)})


def eligibility_terms(db, publisher, data, now):
    target = data.get('target_member_id')
    excluded = data.get('excluded_member_ids', [])
    if not target and not excluded:
        return {'eligible': 'one_other_member'}
    ids = excluded + ([target] if target else [])
    if publisher in ids or target in excluded:
        raise Problem('invalid_fields', 'omit the publisher and never exclude the target')
    placeholders = ','.join('?' for _ in ids)
    count = db.execute(f'SELECT count(*) FROM members WHERE id IN ({placeholders})', ids).fetchone()[0]
    if count != len(ids):
        raise Problem('invalid_fields', 'check member IDs against this guild')
    if not target and db.execute('SELECT count(*) FROM members').fetchone()[0] <= len(excluded) + 1:
        raise Problem('invalid_fields', 'leave at least one other member eligible')
    rules = {'eligible': 'target_only' if target else 'open_except', 'eligibility_scope': 'task_only',
             'has_exclusions': bool(excluded),
             'member_filter': {'target_member_id': target, 'excluded_member_ids': excluded}}
    if 'priority_seconds' in data:
        rules.update(eligible='priority_then_open', priority_until=deadline_after(tick(db, now), data['priority_seconds']))
    return rules


def mutate(db, actor, action, data, event, now):
    if action == 'cancel':
        task = data['task_id']
        row = task_by_id(db, task)
        if actor != row['publisher']:
            raise Problem(*FORBIDDEN)
        if not row['cancellable'] or row['version'] != data['version']:
            raise Problem(*CONFLICT)
        check_open_time(db, row, json.loads(row['terms']), now)
        return task, cancel_task(db, row, event, now)
    if action == 'decline-priority':
        row = task_by_id(db, data['task_id'])
        terms = json.loads(row['terms'])
        if terms['eligible'] != 'priority_then_open' or actor != terms['member_filter']['target_member_id']:
            raise Problem(*FORBIDDEN)
        if row['state'] != 'open' or row['version'] != data['version'] or not priority_active(db, terms, now):
            raise Problem(*CONFLICT)
        check_open_time(db, row, terms, now)
        # Invalidate a concurrent take of the same version without creating an attempt.
        terms['priority_declined_at'] = now
        result = next_open_version(db, row, encode(terms).decode())
        return row['task_id'], result | {'priority_declined_at': now}
    if action == 'post':
        task = root = uid(db)
        if 'parent_attempt_id' in data:
            parent = checked_task(db, actor, action, data, now)
            if parent['state'] != 'working' or not json.loads(parent['terms'])['allow_subcontract']:
                raise Problem(*CONFLICT)
            check_execution_time(db, parent, now)
            root, = db.execute('SELECT root_task_id FROM tasks WHERE id=?', (parent['task_id'],)).fetchone()
        times = periods(data)
        official = 'budget_id' in data
        terms = times | eligibility_terms(db, actor, data, now)
        terms.update(waiting_terms(times, tick(db, now)))
        terms['initial_reward_g'] = data['reward_g']
        terms.update({k: data[k] for k in opportunities.LABELS if k in data})
        size, notes = originals.save_terms(db, event, data['criteria'], data.get('communication', {}))
        if notes:
            terms['communication'] = notes
        deposit = data.get('deposit_g', 0)
        terms['allow_subcontract'] = data.get('allow_subcontract', True)
        if official:
            terms['official'] = fund.authorize(db, actor, data)
        ready = jury_pool.sufficient(db, root, actor, terms, data.get('target_member_id'))
        seq = db.execute('''INSERT INTO tasks(id,root_task_id,publisher,version,state,created_at,open_until)
                            VALUES (?,?,?,1,0,?,?)''', (task, root, actor, now, terms['open_until'])).lastrowid
        db.execute('INSERT INTO contracts VALUES (?,1,?,?,?,?,?,?,?,NULL)',
                   (task, data['title'], event, size, data['reward_g'], deposit,
                    encode(terms).decode(), data.get('parent_attempt_id')))
        opportunities.index_open(db, seq, terms, data['title'], event)
        if 'official' in terms:
            source = data['budget_id']
            db.execute("INSERT INTO accounts VALUES (?,7,NULL)", (task,))
        else:
            source = actor
            db.execute("INSERT INTO accounts VALUES (?,1,?)", (task, actor))
        transfer(db, event, 'fund', task, source, task, data['reward_g'])
        return task, {'task_id': task, 'state': 'open', 'version': 1,
                      **({'official': terms['official']} if 'official' in terms else {}),
                      'reward_g': data['reward_g'], 'deposit_g': deposit,
                      **times, 'jury_ready': ready, 'allow_subcontract': terms['allow_subcontract'],
                      'specified_terms': sorted(data.keys() & (times.keys() | {'deposit_g', 'allow_subcontract'})),
                      'parent_attempt_id': data.get('parent_attempt_id')}
    row = checked_task(db, actor, action, data, now)
    return advance(db, row, actor, action, data, event, now)
