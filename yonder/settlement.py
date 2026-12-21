"""Synchronous escrow release, reopening and license allocation for a contract version."""

import json

from . import fund, opportunities
from .codes import TRANSFER
from .common import deadline_after, encode
from .outages import tick
from .store import transfer
from .task_state import WEEK


def next_open_version(db, row, terms, increase=0, *, sponsor_event=None):
    task = row['task_id']
    title, criteria = db.execute('''INSERT INTO contracts
                                    SELECT task_id,version+1,title,criteria,reward_g+?,deposit_g,?,parent_attempt_id,?
                                    FROM contracts WHERE task_id=? AND version=? RETURNING title,criteria''',
                                 (increase, terms, sponsor_event, task, row['version'])).fetchone()
    rules = json.loads(terms)
    seq = db.execute("""UPDATE tasks SET state=0,version=version+1,current_attempt=NULL,open_until=?
                        WHERE id=? RETURNING seq""", (rules['open_until'], task)).fetchone()[0]
    opportunities.index_open(db, seq, rules, title, criteria)
    return {'task_id': task, 'state': 'open', 'version': row['version'] + 1,
            'reward_g': row['reward_g'] + increase}


def own_forfeits(db, row):
    # A returning worker recovers their own previous stake, not income.
    return db.execute('''SELECT t.reference,t.amount_g FROM transfers t JOIN attempts a ON a.id=t.reference
                         WHERE t.destination=? AND +t.kind=5 AND a.worker=? ORDER BY t.seq''',
                      (row['task_id'], row['worker'])).fetchall()


def allocation(row, refund, *, full=False, own=()):
    # A zero-refund offer is still a settlement, not a finding of full performance.
    base = row['reward_g'] if full else json.loads(row['terms'])['initial_reward_g']
    result = dict(publisher_refund_g=refund, worker_reward_g=base - refund,
                  total_deposit_g=row['total_deposit_g'])
    if base < row['reward_g']:
        result['extras_refund_g'] = row['reward_g'] - base
    if own:
        result['own_forfeit_refund_g'] = sum(amount for _, amount in own)
        result['worker_reward_g'] -= result['own_forfeit_refund_g']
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
    own = own_forfeits(db, row) if full and terms.get('penalty') else ()
    split = allocation(row, refund, full=full, own=own)
    task, attempt = row['task_id'], row['attempt_id']
    worker = row['worker']
    pool = task
    if refund:
        refund_reward(db, row, event, refund)
    if split.get('extras_refund_g'):
        refund_extras(db, task, event)
    for ref, amount in own:
        transfer(db, event, 'forfeit_refund', ref, pool, worker, amount)
    reward = split['worker_reward_g']
    if reward:
        transfer(db, event, 'pay', task, pool, worker, reward)
        split['license'] = dict(**license_beneficiary(db, row['publisher'], terms),
                                task_id=task, version=row['version'], attempt_id=attempt, rights='nonexclusive_use',
                                scope='whole_delivery' if full else 'listed_items_only', license_items=list(items),
                                basis=basis, event_id=event, effective_at=now)
    transfer(db, event, 'return', attempt, attempt, worker, row['total_deposit_g'])
    db.execute("UPDATE tasks SET state=3,completed_at=? WHERE id=?", (now, task))
    return split


def cancel_task(db, row, event, now):
    task = row['task_id']
    initial = db.execute("SELECT amount_g FROM transfers WHERE kind=0 AND reference=?", (task,)).fetchone()[0]
    refund_reward(db, row, event, initial)
    refund_extras(db, task, event)
    db.execute("UPDATE tasks SET state=4,current_attempt=NULL,cancelled_at=? WHERE id=?", (now, task))
    return dict(task_id=task, version=row['version'], state='cancelled', publisher_refund_g=initial)


def refund_extras(db, task, event):
    pool = task
    # References are the original sponsorship event or the forfeiting attempt.
    # Never return penalties to the now-closed deposit account.
    extras = db.execute('''SELECT t.kind,t.reference,t.source,t.amount_g,a.worker FROM transfers t
                           LEFT JOIN attempts a ON a.id=t.reference AND t.kind=5
                           WHERE t.destination=? AND +t.kind IN (9,5) ORDER BY t.seq''', (pool,)).fetchall()
    for kind, ref, source, amount, worker in extras:
        kind = TRANSFER[kind]
        destination = source if kind == 'sponsor' else worker
        transfer(db, event, kind + '_refund', ref, pool, destination, amount)


def reopen(db, row, event, now, start, deduction=0):
    attempt = row['attempt_id']
    terms = json.loads(row['terms'])
    # Count from the execution end or final ruling deadline, not a late scan.
    # A take ending exactly on day 30 fits. Use an exclusive millisecond cutoff.
    latest = terms['execution_until'] - terms['duration_seconds'] * 1000
    terms['open_until'] = min(deadline_after(start, WEEK), latest + 1)
    if tick(db, now) >= terms['open_until']:
        deduction = 0  # no successor can earn this penalty
    refund = row['total_deposit_g'] - deduction
    if refund:
        transfer(db, event, 'return', attempt, attempt, row['worker'], refund)
    if deduction:
        transfer(db, event, 'forfeit', attempt, attempt, row['task_id'], deduction)
    if tick(db, now) >= terms['open_until']:
        result = cancel_task(db, row, event, now)
    else:
        result = next_open_version(db, row, encode(terms).decode(), deduction)
    return result | dict(attempt_id=attempt, deadline_at=row['deadline_at'], forfeit_g=deduction, refund_g=refund)
