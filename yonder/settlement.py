"""Synchronous escrow release, reopening and license allocation for a contract version."""

import json

from . import fund, opportunities
from .common import deadline_after, encode
from .outages import tick
from .store import transfer
from .task_state import REOPEN_SECONDS
from .transaction import Source


def next_open_version(db, row, terms, increase=0, *, sponsor_event=None):
    task = row['task_id']
    title, publication = db.execute('''INSERT INTO contracts
        SELECT task_id,version+1,title,publication_id,criteria_bytes,reward_g+?,deposit_g,?,parent_attempt_id,?
        FROM contracts WHERE task_id=? AND version=? RETURNING title,publication_id''',
        (increase, terms, sponsor_event, task, row['version'])).fetchone()
    rules = json.loads(terms)
    seq = db.execute("""UPDATE tasks SET state=0,version=version+1,current_attempt=NULL,open_until=?
                        WHERE id=? RETURNING seq""", (rules['open_until'], task)).fetchone()[0]
    db.changed(Source.TASK, task)
    opportunities.index_open(db, seq, rules, title, publication)
    return {'task_id': task, 'state': 'open', 'version': row['version'] + 1,
            'reward_g': row['reward_g'] + increase}


def allocation(row, refund, *, full=False):
    # A zero-refund offer is still a settlement, not a finding of full performance.
    base = row['reward_g'] if full else json.loads(row['terms'])['initial_reward_g']
    result = dict(publisher_refund_g=refund, worker_reward_g=base - refund,
                  deposit_g=row['deposit_g'])
    if base < row['reward_g']:
        result['extras_refund_g'] = row['reward_g'] - base
    return result


def refund_reward(db, row, event, amount):
    # Namespace reward returns separately from deposit returns (bare attempt IDs).
    pool = row['task_id']
    transfer(db, event, 'return', pool, pool, fund.refund_destination(db, row['task_id']), amount)


def license_beneficiary(db, publisher, terms):
    if 'official' in terms:
        guild, = db.execute('SELECT guild_id FROM genesis').fetchone()
        return dict(beneficiary_kind='guild', beneficiary_id=guild)
    return dict(beneficiary_kind='member', beneficiary_id=publisher)


def complete(db, row, event, now, basis, refund=0, *, full, items=()):
    terms = json.loads(row['terms'])
    split = allocation(row, refund, full=full)
    task, attempt = row['task_id'], row['attempt_id']
    worker = row['worker']
    pool = task
    if refund:
        refund_reward(db, row, event, refund)
    if split.get('extras_refund_g'):
        refund_extras(db, task, event)
    reward = split['worker_reward_g']
    if reward:
        transfer(db, event, 'pay', task, pool, worker, reward)
        split['license'] = dict(**license_beneficiary(db, row['publisher'], terms),
                                task_id=task, version=row['version'], attempt_id=attempt, rights='nonexclusive_use',
                                scope='whole_delivery' if full else 'listed_items_only', license_items=list(items),
                                basis=basis, event_id=event, effective_at=now)
    if row['deposit_g']:
        transfer(db, event, 'return', attempt, attempt, worker, row['deposit_g'])
    db.execute("UPDATE tasks SET state=3,completed_at=? WHERE id=?", (now, task))
    db.changed(Source.TASK, task)
    return split


def cancel_task(db, row, event, now):
    task = row['task_id']
    initial = db.execute("SELECT amount_g FROM transfers WHERE kind=0 AND reference=?", (task,)).fetchone()[0]
    refund_reward(db, row, event, initial)
    refund_extras(db, task, event)
    db.execute("UPDATE tasks SET state=4,current_attempt=NULL,cancelled_at=? WHERE id=?", (now, task))
    db.changed(Source.TASK, task)
    return dict(task_id=task, version=row['version'], state='cancelled', publisher_refund_g=initial)


def refund_extras(db, task, event):
    extras = db.execute('''SELECT reference,source,amount_g FROM transfers
                           WHERE destination=? AND +kind=9 ORDER BY seq''', (task,)).fetchall()
    for ref, sponsor, amount in extras:
        transfer(db, event, 'sponsor_refund', ref, task, sponsor, amount)


def reopen(db, row, event, now, start):
    attempt = row['attempt_id']
    terms = json.loads(row['terms'])
    # Count from the execution end or final ruling deadline, not a late scan.
    # A take ending exactly on day 30 fits. Use an exclusive millisecond cutoff.
    latest = terms['execution_until'] - terms['duration_seconds'] * 1000
    terms['open_until'] = min(deadline_after(start, REOPEN_SECONDS), latest + 1)
    refund = row['deposit_g']
    if refund:
        transfer(db, event, 'return', attempt, attempt, row['worker'], refund)
    if tick(db, now) >= terms['open_until']:
        result = cancel_task(db, row, event, now)
    else:
        result = next_open_version(db, row, encode(terms).decode())
    return result | dict(attempt_id=attempt, deadline_at=row['deadline_at'], refund_g=refund)
