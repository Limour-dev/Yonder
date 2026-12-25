"""Read-only worker history, unresolved disputes and publisher queues."""

import json
from functools import partial

from . import opportunities, originals
from .opportunities import open_clock_ok
from .outages import tick
from .store import PUBLIC_FUND, Problem
from .task_state import MISSING


PROFILE_STATES = ('accepted', 'settled', 'abandoned', 'timed_out')
CLOSED_STATES = PROFILE_STATES + ('arbitrated', 'fallback')
STATES = ('working', 'pending_timeout', 'submitted', 'disputed') + CLOSED_STATES

# Each successful take writes one immutable receipt. Count those instead of
# probing every wallet debit for a matching attempt.
TAKES = '''WITH taken AS (
    SELECT e.object_id attempt_id,
           (SELECT deadline_at FROM effective_attempts WHERE id=e.object_id) deadline_at
    FROM events e WHERE e.actor=? AND e.action=8
) '''

# Event order survives zero deposits, simultaneous takes and unpaid closures.
TAKE_HISTORY = '''WITH taken AS (
    SELECT e.rowid seq,a.id attempt_id,a.task_id,a.version,a.taken_at,a.deadline_at
    FROM events e JOIN effective_attempts a ON a.id=e.object_id
    WHERE e.actor=? AND e.action=8
) '''

# Keep the deadline last: counts need it only for unsubmitted, open attempts.
CLASSIFIED = ''', mine AS (
    SELECT a.*,s.submitted_at,
           CASE WHEN f.action IN (1,10) THEN f.rowid ELSE r.rowid END closed_seq,
           CASE WHEN d.attempt_id IS NULL AND f.action IN (1,10) THEN f.id ELSE r.id END closing_event_id,
           CASE WHEN d.attempt_id IS NULL AND f.action IN (1,10) THEN f.created_at ELSE r.created_at END closed_at,
           CASE WHEN d.attempt_id IS NOT NULL AND r.id IS NULL THEN 'disputed'
                WHEN f.action=1 THEN 'timed_out'
                WHEN f.action=10 THEN 'abandoned'
                WHEN r.action=9 THEN 'accepted'
                WHEN r.action=15 THEN 'settled'
                WHEN r.action=5 THEN 'arbitrated'
                WHEN r.action=6 THEN 'fallback'
                WHEN s.attempt_id IS NOT NULL THEN 'submitted'
                WHEN a.deadline_at<=? THEN 'pending_timeout'
                ELSE 'working' END state
    FROM taken a
    LEFT JOIN events f ON f.object_id=a.attempt_id AND f.action IN (11,12,1,10)
    LEFT JOIN events r ON r.object_id=a.attempt_id AND r.action IN (9,15,5,6)
    LEFT JOIN submissions s ON s.attempt_id=a.attempt_id
    LEFT JOIN disputes d ON d.attempt_id=a.attempt_id
) '''

# Payment references the task, not the attempt. Match the closing event too:
# an earlier worker (even the same member) never earned a later round's pay.
DETAILS = '''SELECT m.*,c.title,c.reward_g,c.parent_attempt_id,
                    EXISTS(SELECT 1 FROM contracts WHERE parent_attempt_id=m.attempt_id) has_children,
                    c.deposit_g,
                    coalesce(p.amount_g,0) worker_reward_g,coalesce(b.amount_g,0) deposit_returned_g
             FROM mine m JOIN contracts c ON c.task_id=m.task_id AND c.version=m.version
             LEFT JOIN transfers p ON p.kind=3 AND p.reference=m.task_id AND p.event_id=m.closing_event_id
             LEFT JOIN transfers b ON b.kind=1 AND b.reference=m.attempt_id'''


# Local snapshot inspection only. A later take or another reopening must not
# change the outcome or successor contract reported for this attempt.
INSPECT = '''WITH taken AS (
    SELECT id attempt_id,task_id,version,deadline_at FROM effective_attempts WHERE id=?
) ''' + CLASSIFIED + f'''
    SELECT a.state,a.version,a.deadline_at,a.deposit_g,a.deposit_returned_g,
           a.parent_attempt_id,a.worker_reward_g,
           c.version reopened_version,c.reward_g reopened_reward_g
    FROM ({DETAILS}) a LEFT JOIN contracts c ON c.task_id=a.task_id AND c.version=a.version+1
        AND a.state IN ('abandoned','timed_out')'''




def query(call):
    db, actor, action, data, now, page = call.db, call.actor, call.action, call.data, call.now, call.page
    if action == 'situation':
        counts = opportunities.work_counts(db, actor, now)
        current = opportunities.current_work(db, actor, now) if counts['working'] else None
        result = {'as_of': now, 'work_counts': counts, 'current': current}
        if current:
            result['reviews'] = reviews(db, actor, 0, now, partial(page, limit=data.get('page_size', 5)),
                                        parent_attempt_id=current['attempt_id'])
        return result
    before, parent = data['before'], data.get('parent_attempt_id')
    if action == 'attempts':
        return history(db, actor, before, now, page, closed=data.get('closed', False))
    if action == 'postings':
        return postings(db, actor, before, now, page, parent_attempt_id=parent)
    if action in ('reviews', 'deliveries'):
        return reviews(db, actor, before, now, page, as_worker=action == 'deliveries', parent_attempt_id=parent)
    if action == 'outcomes':
        return outcomes(db, actor, before, page, parent_attempt_id=parent)
    if action == 'failures':
        # Filter by the historical worker, never by the task's current assignee.
        rows = page(db, '''SELECT a.version seq,a.version,a.id attempt_id,a.worker,n.body_bytes,
                                  n.event_id,e.created_at
                           FROM tasks t JOIN attempts a ON a.task_id=t.id
                           JOIN failure_notes n ON n.attempt_id=a.id JOIN events e ON e.id=n.event_id
                           WHERE t.id=? AND (t.publisher=? OR a.worker=?)
                             AND (?=0 OR a.version<?) ORDER BY a.version DESC LIMIT ?''',
                    (data['task_id'], actor, actor, before, before))
        originals.fill(db, rows['items'], ref='event_id', cursor='seq', preview=data.get('preview'))
        return rows
    raise AssertionError('missing attempt query')


def inspect_attempt(db, attempt_id, now):
    row = db.execute(INSPECT, (attempt_id, tick(db, now))).fetchone()
    return dict(row) if row else {'state': 'missing'}


def has_accepted_task(db, actor):
    # One acceptance suffices for either role. Match the worker's original
    # attempt, not a previous worker on a reopened task.
    row = db.execute('''SELECT EXISTS(SELECT 1 FROM events WHERE actor=?1 AND action=9)
        OR EXISTS(SELECT 1 FROM events t WHERE t.actor=?1 AND t.action=8
                  AND (SELECT action FROM events WHERE object_id=t.object_id
                       AND action IN (9,15,5,6))=9)''', (actor,)).fetchone()
    return bool(row[0])


def attempt_counts(db, actor, now):
    counts = dict.fromkeys(STATES, 0)
    sql = TAKES + CLASSIFIED + 'SELECT state,count(*) FROM mine GROUP BY state'
    counts.update(db.execute(sql, (actor, tick(db, now))))
    return counts


def closed_counts(db, actor, now, *, profile=False):
    counts = attempt_counts(db, actor, now)
    return {state: counts[state] for state in (PROFILE_STATES if profile else CLOSED_STATES)}


# Bind both ends before paging. The take receipt, not current_attempt, identifies
# the signatories; a retake by either the same or another worker is a new row.
PARTIES = '''WITH taken AS (
    SELECT e.rowid seq,e.id take_event_id,a.id attempt_id,a.task_id,a.version,
           t.publisher,a.worker,a.taken_at,a.deadline_at
    FROM events e JOIN effective_attempts a ON a.id=e.object_id
    JOIN tasks t ON t.id=a.task_id WHERE e.action=8 AND e.actor=a.worker AND '''


def party_record(item, actor):
    del item['closed_seq']
    if actor == item['worker']:
        item['has_children'] = bool(item['has_children'])
    else:
        # A publisher owns neither the deposit account nor the child's contract.
        del item['deposit_returned_g'], item['has_children']
    return item


def cooperation(db, actor, peer, before, now, page):
    sql = PARTIES + '''e.actor IN (?1,?2) AND
        ((a.worker=?1 AND t.publisher=?2) OR (a.worker=?2 AND t.publisher=?1))
        AND (?3=0 OR e.rowid<?3)) ''' + CLASSIFIED + DETAILS
    result = page(db, sql + ' ORDER BY m.seq DESC LIMIT ?', (actor, peer, before, tick(db, now)))
    for item in result['items']:
        party_record(item, actor)
    return result


def lookup(db, actor, attempt_id, now):
    sql = PARTIES + 'a.id=? AND ? IN (t.publisher,a.worker)) ' + CLASSIFIED + DETAILS
    row = db.execute(sql, (attempt_id, actor, tick(db, now))).fetchone()
    return party_record(dict(row), actor) if row else None


def signed_attempt(db, actor, attempt_id, now):
    if not (row := lookup(db, actor, attempt_id, now)):
        raise Problem(*MISSING)
    return row


def history(db, actor, before, now, page, closed=False):
    counts = closed_counts(db, actor, now) if closed else attempt_counts(db, actor, now)
    cursor = 'closed_seq' if closed else 'seq'
    sql = TAKE_HISTORY + CLASSIFIED + DETAILS
    params = (actor, tick(db, now))
    if before:
        sql += f' WHERE m.{cursor}<?'
        params += (before,)
    elif closed:
        sql += ' WHERE m.closed_seq IS NOT NULL'
    result = page(db, sql + f' ORDER BY m.{cursor} DESC LIMIT ?', params, cursor=cursor)
    for item in result['items']:
        item['seq'] = item[cursor]
        del item['closed_seq']
        item['has_children'] = bool(item['has_children'])
    return result | {'total': sum(counts.values()), 'counts': counts}


# A reopened task keeps its original post sequence but loses the previous worker.
# A deadline reached before the scanner runs is not yet a new open version.
DIRECT_CHILDREN = ' AND (t.id,t.version) IN (SELECT task_id,version FROM contracts WHERE parent_attempt_id=?)'
ACTIVE_BY_PUBLISHER = '''
    SELECT t.seq,t.id task_id,t.version,t.created_at,t.cancellable can_cancel,
           t.current_attempt attempt_id,a.worker,a.taken_at,a.deadline_at,
           CASE WHEN a.deadline_at<=? THEN 'pending_timeout' ELSE t.state END state
    FROM effective_tasks t LEFT JOIN effective_attempts a ON a.id=t.current_attempt
    WHERE t.publisher=? AND t.base_state IN (0,1)
'''
ACTIVE = f'WITH active AS ({ACTIVE_BY_PUBLISHER}) '
CHILD_POSTINGS = f'WITH active AS ({ACTIVE_BY_PUBLISHER}{DIRECT_CHILDREN}) '


def postings(db, actor, before, now, page, *, parent_attempt_id=None):
    scope, params = ACTIVE, (tick(db, now), actor)
    if parent_attempt_id is not None:
        scope, params = CHILD_POSTINGS, (tick(db, now), actor, parent_attempt_id)
    counts = {'open': 0, 'working': 0, 'pending_timeout': 0}
    counts.update(db.execute(scope + 'SELECT state,count(*) FROM active GROUP BY state', params))
    sql = '''SELECT p.*,c.title,c.reward_g,c.terms,c.parent_attempt_id
             FROM active p JOIN contracts c ON c.task_id=p.task_id AND c.version=p.version
             WHERE (?=0 OR p.seq<?) ORDER BY p.seq DESC LIMIT ?'''
    result = page(db, scope + sql, (*params, before, before))
    for item in result['items']:
        terms = json.loads(item.pop('terms'))
        opportunities.extension_notice(db, actor, item)
        item['can_cancel'] = bool(item['can_cancel']) and open_clock_ok(db, item, terms, now)
        if item['state'] == 'open':
            item['open_until'] = terms['open_until']
        item['duration_seconds'] = terms['duration_seconds']
        if 'official' in terms:
            item['official'] = terms['official']
    return result | {'total': sum(counts.values()), 'counts': counts}


# Match the partial index on the base state. Disputes stay in it until settlement.
PENDING_BY_PUBLISHER = '''
    SELECT id task_id,current_attempt attempt_id,version,state,publisher
    FROM effective_tasks t WHERE publisher=? AND base_state=2
'''
PENDING = f'WITH pending AS ({PENDING_BY_PUBLISHER}) '
CHILD_REVIEWS = f'WITH pending AS ({PENDING_BY_PUBLISHER}{DIRECT_CHILDREN}) '
# A child can outlive its parent, or belong to a different attempt than the work shortcut.
PENDING_CHILDREN = f'''WITH pending AS ({PENDING_BY_PUBLISHER}
    AND EXISTS (SELECT 1 FROM contracts c WHERE c.task_id=t.id AND c.version=t.version
                AND c.parent_attempt_id IS NOT NULL)) '''

DELIVERIES = '''WITH pending AS (
    SELECT t.id task_id,t.current_attempt attempt_id,t.version,t.state,t.publisher
    FROM effective_tasks t JOIN attempts a ON a.id=t.current_attempt
    WHERE t.base_state=2 AND a.worker=?
) '''


def review_counts(db, actor, scope=PENDING, filters=()):
    counts = {'submitted': 0, 'disputed': 0}
    counts.update(db.execute(scope + 'SELECT state,count(*) FROM pending GROUP BY state', (actor, *filters)))
    return counts


def review_windows(db, actor, now, identity):
    # Overdue reviews awaiting a scan must not hide upcoming deadlines.
    # Rank the whole queue, not just the latest page of submissions.
    sql = ''', windows AS (
                 SELECT p.task_id,p.attempt_id,p.version,s.review_until,s.rowid seq,
                        CASE WHEN s.review_until<=? THEN 'ready' ELSE 'upcoming' END phase
                 FROM pending p JOIN submissions s ON s.attempt_id=p.attempt_id
                 WHERE p.state='submitted'
             ), ranked AS (
                 SELECT *,count(*) OVER (PARTITION BY phase) count,
                        row_number() OVER (PARTITION BY phase ORDER BY review_until,seq) position
                 FROM windows
             )
             SELECT phase,count,r.task_id,r.attempt_id,r.review_until,c.parent_attempt_id
             FROM ranked r JOIN contracts c ON c.task_id=r.task_id AND c.version=r.version
             WHERE position=1'''
    result = {'publisher': {}, 'worker': {}}
    for role, scope, counts in (('publisher', PENDING, 'review_counts'),
                                ('children', PENDING_CHILDREN, 'review_counts'),
                                ('worker', DELIVERIES, 'delivery_counts')):
        if identity[counts]['submitted']:
            for row in db.execute(scope + sql, (actor, tick(db, now))):
                item = dict(row)
                phase = item.pop('phase')
                if item['parent_attempt_id'] is None:
                    del item['parent_attempt_id']
                result.setdefault(role, {})[phase] = item
    return result


def review_status(until, now):
    left = until - now
    return {'review_until': until, 'review_seconds_left': max(0, left // 1000), 'review_expired': left <= 0}


def reviews(db, actor, before, now, page, *, as_worker=False, parent_attempt_id=None):
    scope = DELIVERIES if as_worker else PENDING
    filters = ()
    if parent_attempt_id is not None:
        scope, filters = CHILD_REVIEWS, (parent_attempt_id,)
    # Page by submission, not the most recent offer or objection.
    sql = ''', batch AS (
                 SELECT x.rowid seq,p.*,s.submitted_at,s.review_until
                 FROM pending p JOIN submissions s ON s.attempt_id=p.attempt_id
                 JOIN events x ON x.id=s.event_id
                 WHERE (?=0 OR x.rowid<?) ORDER BY x.rowid DESC LIMIT ?
             )
             SELECT p.*,
                    a.worker,c.title,c.reward_g,c.parent_attempt_id,c.terms,
                    c.deposit_g,
                    e.actor latest_offer_actor
             FROM batch p
             JOIN attempts a ON a.id=p.attempt_id
             JOIN contracts c ON c.task_id=p.task_id AND c.version=p.version
             LEFT JOIN events e ON e.id=(SELECT event_id FROM offers WHERE attempt_id=p.attempt_id
                                         ORDER BY seq DESC LIMIT 1)
             ORDER BY p.seq DESC'''
    result = page(db, scope + sql, (actor, *filters, before, before))
    for item in result['items']:
        terms = json.loads(item.pop('terms'))
        if 'official' in terms:
            item['official'] = terms['official']
        until = item.pop('review_until')
        if item['state'] == 'submitted':
            item.update(review_status(until, tick(db, now)))
    counts = review_counts(db, actor, scope, filters)
    return result | {'total': sum(counts.values()), 'counts': counts}


# Both scopes bind the caller as ?1. Classify only unresolved attempts, not archived disputes.
# Replacing an offer never moves the dispute cursor.
OFFER_STATUS = ''', statuses AS (
    SELECT d.rowid seq,p.task_id,p.version,p.publisher,p.attempt_id,d.event_id,
           CASE WHEN d.attempt_id IS NULL THEN 'submitted'
                WHEN e.actor IS NULL THEN 'no_offer'
                WHEN e.actor=?1 THEN 'outgoing' ELSE 'incoming' END offer_status
    FROM pending p LEFT JOIN disputes d ON d.attempt_id=p.attempt_id
    LEFT JOIN events e ON e.id=(SELECT event_id FROM offers WHERE attempt_id=d.attempt_id ORDER BY seq DESC LIMIT 1)
) '''
WORKER_STATUS = DELIVERIES + OFFER_STATUS
DISPUTED = WORKER_STATUS + ''', selected AS (
    SELECT * FROM statuses WHERE seq IS NOT NULL AND (?=0 OR offer_status='incoming')
) '''


def dispute_windows(db, actor, now, identity):
    # Both parties can propose. Keep incoming offers visible even when another case closes first.
    sql = ''', ranked AS (
                 SELECT s.task_id,s.attempt_id,s.offer_status,d.release_at,d.release_at<=?2 due,
                        count(*) OVER queue count,
                        row_number() OVER (queue ORDER BY d.release_at,s.seq) position
                 FROM statuses s JOIN dispute_deadlines d USING(attempt_id)
                 WINDOW queue AS (PARTITION BY s.offer_status,d.release_at<=?2)
             ) SELECT task_id,attempt_id,offer_status,release_at,due,count FROM ranked WHERE position=1'''
    result = []
    for role, scope, counts in (('publisher', PENDING, 'review_counts'), ('worker', DELIVERIES, 'delivery_counts')):
        if identity[counts]['disputed']:
            for row in db.execute(scope + OFFER_STATUS + sql, (actor, tick(db, now))):
                result.append(dict(row, role=role, due=bool(row['due'])))
    return result


def worker_counts(db, actor):
    # One pass for both reminders. Disputed deliveries are a subset, not extra jobs.
    counts = {'incoming': 0, 'outgoing': 0, 'no_offer': 0}
    sql = WORKER_STATUS + 'SELECT offer_status,count(*) FROM statuses GROUP BY offer_status'
    counts.update(db.execute(sql, (actor,)))
    submitted = counts.pop('submitted', 0)
    deliveries = {'submitted': submitted, 'disputed': sum(counts.values())}
    return {'delivery_counts': deliveries, 'dispute_counts': counts}


def disputes(db, actor, before, incoming, page):
    counts = worker_counts(db, actor)['dispute_counts']
    if incoming:
        counts.update(outgoing=0, no_offer=0)
    sql = ''', batch AS (
                 SELECT * FROM selected WHERE (?=0 OR seq<?) ORDER BY seq DESC LIMIT ?
             )
             SELECT b.seq,b.task_id,b.version,b.publisher,b.attempt_id,b.offer_status,
                    c.title,e.created_at disputed_at
             FROM batch b JOIN contracts c ON c.task_id=b.task_id AND c.version=b.version
             JOIN events e ON e.id=b.event_id ORDER BY b.seq DESC'''
    result = page(db, DISPUTED + sql, (actor, incoming, before, before))
    return result | {'total': sum(counts.values()), 'counts': counts}


CLOSED_BY_PUBLISHER = '''
    SELECT id task_id,version,current_attempt attempt_id,state
    FROM tasks t WHERE publisher=? AND state IN (3,4)
'''
CLOSED = f'WITH closed AS ({CLOSED_BY_PUBLISHER}) '
CHILD_OUTCOMES = f'WITH closed AS ({CLOSED_BY_PUBLISHER}{DIRECT_CHILDREN}) '


def outcome_counts(db, actor, scope=CLOSED, filters=()):
    counts = {'accepted': 0, 'settled': 0, 'arbitrated': 0, 'fallback': 0, 'cancelled': 0}
    # release_once identifies the closing action even when the worker confirmed a settlement.
    sql = '''SELECT CASE WHEN o.state=4 THEN 'cancelled'
                         WHEN e.action=9 THEN 'accepted' WHEN e.action=15 THEN 'settled'
                         WHEN e.action=5 THEN 'arbitrated'
                         WHEN e.action=6 THEN 'fallback' END,
                    count(*)
             FROM closed o LEFT JOIN events e ON e.object_id=o.attempt_id AND e.action IN (9,15,5,6)
             GROUP BY 1'''
    counts.update(db.execute(scope + sql, (actor, *filters)))
    return counts


def child_escrow(db, actor, parent_attempt_id):
    # Unlike cumulative spending, concurrent reward pools are bounded by issuance.
    # Match only the current version: a reopen carries the same original funding.
    sql = '''SELECT count(*) FILTER (WHERE t.state IN (0,1)) postings,
                    count(*) FILTER (WHERE t.state=2) reviews,
                    coalesce(sum(f.amount_g),0) publisher_funding_g
             FROM contracts c JOIN tasks t ON t.id=c.task_id AND t.version=c.version
             JOIN transfers f ON f.kind=0 AND f.reference=t.id AND f.source=?1
             WHERE t.publisher=?1 AND c.parent_attempt_id=?2 AND t.state IN (0,1,2)'''
    return dict(db.execute(sql, (actor, parent_attempt_id)).fetchone())


def child_totals(db, actor, parent_attempt_id):
    # Paid or cancelled once per task, even across retakes. Turnover can exceed
    # both SQLite SUM and browser safe integers as refunded G are reused.
    sql = CHILD_OUTCOMES + '''SELECT f.amount_g,coalesce(r.amount_g,0)
        FROM closed o JOIN transfers f ON f.kind=0 AND f.reference=o.task_id AND f.source=?1
        LEFT JOIN transfers r ON r.kind=1 AND r.reference=o.task_id AND r.destination=?1'''
    funded = refunded = 0
    for cost, refund in db.execute(sql, (actor, parent_attempt_id)):
        funded += cost
        refunded += refund
    pending = child_escrow(db, actor, parent_attempt_id)
    return dict(total_funded_g=str(funded + pending['publisher_funding_g']), total_refunded_g=str(refunded),
                total_spent_g=str(funded - refunded), unclosed=pending)


# Prefer the payment cursor for a partial refund; a full refund has no payment.
OUTCOME_ROWS = ''', batch AS (
                 SELECT coalesce(p.seq,r.seq) seq,o.task_id,o.version,o.attempt_id,o.state,
                        p.seq payment,r.seq refund
                 FROM closed o
                 LEFT JOIN transfers p ON p.kind=3 AND p.reference=o.task_id
                 LEFT JOIN transfers r ON r.kind=1 AND r.reference=o.task_id
                 WHERE (?=0 OR coalesce(p.seq,r.seq)<?) ORDER BY seq DESC LIMIT ?
             )
             SELECT o.seq,o.task_id,o.version,o.attempt_id,f.event_id funding_event_id,e.id closing_event_id,
                    (SELECT budget_id FROM budgets WHERE budget_id=f.source) budget_id,
                    f.amount_g publisher_funding_g,coalesce(r.amount_g,0) publisher_refund_g,
                    coalesce(p.amount_g,0) worker_reward_g,e.created_at closed_at,
                    CASE WHEN o.state=4 THEN 'cancelled' ELSE CASE e.action WHEN 9 THEN 'accepted' WHEN 15 THEN 'settled'
                                  WHEN 5 THEN 'arbitrated'
                                  WHEN 6 THEN 'fallback'
                                  END END state,
                    c.title,c.reward_g,c.parent_attempt_id,a.worker,
                    f.amount_g-coalesce(r.amount_g,0) publisher_spent_g,
                    c.reward_g-f.amount_g extra_g
             FROM batch o
             JOIN transfers f ON f.kind=0 AND f.reference=o.task_id
             LEFT JOIN transfers p ON p.seq=o.payment
             LEFT JOIN transfers r ON r.seq=o.refund
             JOIN events e ON e.id=coalesce(p.event_id,r.event_id)
             JOIN contracts c ON c.task_id=o.task_id AND c.version=o.version
             LEFT JOIN attempts a ON a.id=o.attempt_id
             ORDER BY o.seq DESC'''


def closing(db, actor, task, signed):
    """Project only this party's figures from the same records as the history lists."""
    fields = ('state', 'closed_at', 'closing_event_id', 'worker_reward_g')
    if actor == task['publisher']:
        scope = f'WITH closed AS ({CLOSED_BY_PUBLISHER} AND t.id=? AND t.current_attempt IS ?) '
        record = db.execute(scope + OUTCOME_ROWS, (actor, task['task_id'], task['attempt_id'], 0, 0, 1)).fetchone()
        fields += ('funding_event_id', 'publisher_funding_g', 'publisher_refund_g',
                   'publisher_spent_g',)
    else:
        record = signed
        fields += ('deposit_returned_g',)
    result = {key: record[key] for key in fields}
    refund = db.execute('''SELECT destination,amount_g FROM transfers
                           WHERE kind=1 AND reference=?''', (task['task_id'],)).fetchone()
    if refund:
        destination, amount = refund
        target = 'publisher' if destination == task['publisher'] else (
            'fund' if destination == PUBLIC_FUND else 'budget')
        result.update(initial_refund_to=target, initial_refund_g=amount)
    if actor == task['publisher']:
        if record['budget_id']:
            result['budget_id'] = record['budget_id']
        if record['extra_g']:
            result['sponsored_g'] = record['extra_g']
    return result


def outcomes(db, actor, before, page, *, parent_attempt_id=None):
    scope, filters = CLOSED, ()
    if parent_attempt_id is not None:
        scope, filters = CHILD_OUTCOMES, (parent_attempt_id,)
    counts = outcome_counts(db, actor, scope, filters)
    params = (actor, *filters)
    result = page(db, scope + OUTCOME_ROWS, (*params, before, before))
    for row in result['items']:
        if row['budget_id'] is None:
            del row['budget_id']
        if extra := row.pop('extra_g'):
            row['sponsored_g'] = extra
    if parent_attempt_id is not None:
        result.update(child_totals(db, actor, parent_attempt_id))
    return result | {'total': sum(counts.values()), 'counts': counts}
