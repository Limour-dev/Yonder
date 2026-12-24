"""Personal statement of one signed round. All queries run in the caller's read transaction."""

from . import attempts
from .store import PUBLIC_FUND


def children(db, actor, parent, page, before):
    # The immutable post sequence also covers unclaimed and cancelled children.
    # Only the current version of each direct child holds/disposed of its stake.
    sql = '''SELECT t.seq,t.id task_id,t.current_attempt attempt_id,t.state,c.title,
                    f.event_id funding_event_id,coalesce(p.event_id,r.event_id) closing_event_id,
                    f.amount_g funding_g,coalesce(r.amount_g,0) refund_g,
                    CASE WHEN t.base_state IN (3,4) THEN f.amount_g-coalesce(r.amount_g,0) ELSE 0 END spent_g,
                    CASE WHEN t.base_state IN (3,4) THEN 0 ELSE f.amount_g END escrow_g
             FROM contracts c JOIN effective_tasks t ON t.id=c.task_id AND t.version=c.version
             JOIN transfers f ON f.kind=0 AND f.reference=t.id AND f.source=?1
             LEFT JOIN transfers r ON r.kind=1 AND r.reference=t.id AND r.destination=?1
             LEFT JOIN transfers p ON p.kind=3 AND p.reference=t.id
             WHERE t.publisher=?1 AND c.parent_attempt_id=?2 AND (?3=0 OR t.seq<?3)
             ORDER BY t.seq DESC LIMIT ?'''
    return attempts.child_totals(db, actor, parent) | page(db, sql, (actor, parent, before))


def reward_pool(db, actor, record):
    task, closing = record['task_id'], record['closing_event_id']
    source, funded, event, target, returned = db.execute('''
        SELECT f.source,f.amount_g,f.event_id,r.destination,coalesce(r.amount_g,0)
        FROM transfers f LEFT JOIN transfers r ON r.kind=1 AND r.reference=f.reference AND r.event_id=?
        WHERE f.kind=0 AND f.reference=?''', (closing, task)).fetchone()
    pool = dict(initial_funding_g=funded, initial_refund_g=returned)
    if actor == record['publisher'] or source != record['publisher']:
        pool['funding_event_id'] = event
    if source != record['publisher']:
        pool['budget_id'] = source
    if returned:
        pool['initial_refund_to'] = ('publisher' if target == record['publisher'] else
                                     'fund' if target == PUBLIC_FUND else 'budget')

    # Both signatories can also sponsor. Report only aggregates, not identities
    # or unrelated event IDs. One reward pool is bounded by total issuance.
    sql = '''SELECT coalesce(sum(s.amount_g),0),coalesce(sum(r.amount_g),0),
                    coalesce(sum(s.amount_g) FILTER (WHERE s.source=?1),0),
                    coalesce(sum(r.amount_g) FILTER (WHERE r.destination=?1),0)
             FROM contracts c JOIN transfers s ON s.kind=9 AND s.reference=c.sponsor_event_id
             LEFT JOIN transfers r ON r.kind=10 AND r.reference=s.reference AND r.event_id=?2
             WHERE c.task_id=?3 AND c.version<=?4'''
    extra, refunds, mine, back = db.execute(sql, (actor, closing, task, record['version'])).fetchone()
    pool.update(sponsored_g=extra, sponsor_refund_g=refunds, own_sponsored_g=mine, own_sponsor_refund_g=back)
    # After a reopening the shared pool belongs to the successor, not to every
    # failed round. A failure that cancelled instead has its own refund receipt.
    rolled = record['state'] in ('abandoned', 'timed_out') and not returned
    pool['status'] = 'carried' if rolled else 'released' if closing else 'held'
    pool['initial_spent_g'] = funded - returned if pool['status'] == 'released' else 0
    pool['sponsor_spent_g'] = extra - refunds if pool['status'] == 'released' else 0
    personal = 0 if rolled else mine + (funded if source == actor else 0)
    refund = back + (returned if target == actor else 0)
    return pool, personal, refund


def statement(db, actor, record, page, before=0):
    """record must be the actor's signed attempt, never a public task row."""
    pool, funding, refund = reward_pool(db, actor, record)
    worker = record['worker'] == actor
    attempt = record['attempt_id']
    income = record['worker_reward_g'] if worker else 0
    held = funding if pool['status'] == 'held' else 0
    spent = funding - refund - held
    result = dict(role='worker' if worker else 'publisher', attempt_id=attempt, task_id=record['task_id'],
                  take_event_id=record['take_event_id'], closing_event_id=record['closing_event_id'],
                  worker_reward_g=record['worker_reward_g'], pool=pool, funding_g=funding,
                  refund_g=refund, spent_g=spent, reward_escrow_g=held)
    net = income - spent
    escrow = held
    if worker:
        lock = db.execute('SELECT amount_g FROM transfers WHERE kind=2 AND reference=? AND source=?',
                          (attempt, actor)).fetchone()
        locked, returned = lock[0] if lock else 0, record['deposit_returned_g']
        result.update(deposit_locked_g=locked, deposit_returned_g=returned, deposit_escrow_g=locked - returned)
        escrow += locked - returned
        costs = children(db, actor, attempt, page, before)
        result['children'] = costs
        net -= int(costs['total_spent_g'])
        escrow += costs['unclosed']['publisher_funding_g']
    return result | dict(settled_net_g=str(net), wallet_delta_g=str(net - escrow), escrow_g=escrow)


def for_history(db, actor, attempt_id, now, page):
    if record := attempts.lookup(db, actor, attempt_id, now):
        return statement(db, actor, record, page)
