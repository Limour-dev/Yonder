"""Task transitions, delegated actions and expiry under the service transaction."""

from datetime import datetime, timedelta
import json

from . import arbitration, bounties, delegation, fund, moderation, names, opportunities
from . import jury_pool
from .common import DISPUTE_ACTIONS, deadline_after, encode
from .outages import record, tick
from .opportunities import eligible, open_clock_ok
from .store import Problem, connect, transfer, uid, utc_now
from .validation import PAGE_SIZE, periods

FORBIDDEN = ('forbidden', 'check your role in this operation', 403)
CONFLICT = ('state_changed', 'refresh the task and check its version, terms and attempt', 409)
MISSING = ('not_found', 'check the task or attempt ID', 404)
EXPIRED = ('expired', 'attempt timed out; refresh the task before taking a new version', 409)

TASK = '''SELECT t.id task_id,t.publisher,t.state,t.version,t.created_at,t.completed_at,
                 t.cancelled_at,t.cancellable,
                 c.title,c.criteria,c.reward_g,c.deposit_g,c.terms,c.parent_attempt_id,
                 a.id attempt_id,a.worker,a.taken_at,a.deadline_at,a.initial_deadline_at,
                 (SELECT sum(amount_g) FROM transfers WHERE destination='deposit:' || a.id) total_deposit_g
          FROM effective_tasks t JOIN contracts c ON c.task_id=t.id AND c.version=t.version
          LEFT JOIN effective_attempts a ON a.id=t.current_attempt'''

# Fetch contracts only for a due batch.
ACTIVE = '''SELECT a.task_id,a.version,a.id attempt_id,a.deadline_at,
                   (SELECT sum(amount_g) FROM transfers WHERE destination='deposit:' || a.id) total_deposit_g
            FROM tasks t JOIN effective_attempts a ON a.id=t.current_attempt
            WHERE t.state='working' '''
DUE = f'''SELECT d.*,c.reward_g,c.terms,(SELECT worker FROM attempts WHERE id=d.attempt_id) worker
          FROM ({ACTIVE} AND a.deadline_at<=? ORDER BY a.deadline_at LIMIT ?) d
          JOIN contracts c ON c.task_id=d.task_id AND c.version=d.version
          ORDER BY d.deadline_at'''


def task_by_id(db, task):
    row = db.execute(TASK + ' WHERE t.id=?', (task,)).fetchone()
    if not row:
        raise Problem(*MISSING)
    return row


def check_open_time(db, row, terms, now):
    if tick(db, now) >= terms['open_until']:
        raise Problem('expired', 'the waiting period ended; refund pending', 409)
    if not open_clock_ok(db, row, terms, now):
        raise Problem('clock_error', 'server time precedes current contract version', 409)


def next_open_version(db, row, terms, increase=0):
    task = row['task_id']
    title, criteria = db.execute('''INSERT INTO contracts
                                    SELECT task_id,version+1,title,criteria,reward_g+?,deposit_g,?,parent_attempt_id
                                    FROM contracts WHERE task_id=? AND version=? RETURNING title,criteria''',
                                 (increase, terms, task, row['version'])).fetchone()
    rules = json.loads(terms)
    seq = db.execute("""UPDATE tasks SET state='open',version=version+1,current_attempt=NULL,open_until=?
                        WHERE id=? RETURNING seq""", (rules['open_until'], task)).fetchone()[0]
    opportunities.index_open(db, seq, rules, title, criteria)
    return {'task_id': task, 'state': 'open', 'version': row['version'] + 1,
            'reward_g': row['reward_g'] + increase}


WEEK = 7 * 86400


def waiting_terms(times, now):
    if max(times['duration_seconds'], times['extension_seconds']) > WEEK:
        raise Problem('invalid_duration', 'execution and extension periods cannot exceed seven days')
    return dict(window_rule='exclusive-window-v1', open_until=deadline_after(now, 2 * WEEK),
                execution_until=deadline_after(now, 30 * 86400), attempt_limit_seconds=WEEK)


def cancel_task(db, row, event, now):
    task = row['task_id']
    initial = db.execute("SELECT amount_g FROM transfers WHERE kind='fund' AND reference=?", (task,)).fetchone()[0]
    refund_reward(db, row, event, initial)
    refund_extras(db, task, event)
    db.execute("UPDATE tasks SET state='cancelled',current_attempt=NULL,cancelled_at=? WHERE id=?", (now, task))
    return dict(task_id=task, version=row['version'], state='cancelled', publisher_refund_g=initial)


def refund_extras(db, task, event):
    pool = 'reward:' + task
    # References are the original sponsorship event or the forfeiting attempt.
    # Never return penalties to the now-closed deposit account.
    extras = db.execute('''SELECT t.kind,t.reference,t.source,t.amount_g,a.worker FROM transfers t
                           LEFT JOIN attempts a ON a.id=t.reference AND t.kind='forfeit'
                           WHERE t.destination=? AND +t.kind IN ('sponsor','forfeit') ORDER BY t.seq''', (pool,)).fetchall()
    for kind, ref, source, amount, worker in extras:
        destination = source if kind == 'sponsor' else 'wallet:' + worker
        transfer(db, event, kind + '_refund', ref, pool, destination, amount)


def end_execution(db, row, event, now, reason):
    end = row['deadline_at'] if reason == 'timeout' else tick(db, now)
    if not json.loads(row['terms']).get('penalty'):
        return reopen(db, row, event, now, end)
    # Freeze both escrows. Use actual segment boundaries, not the earlier lock times.
    attempt = row['attempt_id']
    locks = db.execute('''SELECT a.taken_at,a.deadline_at,c.deposit_g FROM attempts a
                          JOIN contracts c USING(task_id,version) WHERE a.id=?1
                          UNION ALL SELECT x.starts_at,x.deadline_at,t.amount_g FROM extensions x
                          JOIN transfers t ON t.seq=x.lock_seq WHERE x.attempt_id=?1 ORDER BY 2''', (attempt,))
    segments = []
    for index, (start, deadline, amount) in enumerate(locks):
        if index == 0:
            start = tick(db, start)  # subsequent segments start at a service deadline
        stop = datetime.fromisoformat(deadline)
        duration = stop - datetime.fromisoformat(start)
        unused = stop - datetime.fromisoformat(min(deadline, max(start, end)))
        cap = amount - amount * (unused // timedelta.resolution) // (duration // timedelta.resolution)
        segments.append(dict(start=start, deadline=deadline, lock_g=amount, cap_g=cap))
    claim = dict(reason=reason, ended_at=end, segments=segments, cap_g=sum(s['cap_g'] for s in segments))
    db.execute("UPDATE tasks SET state='submitted' WHERE id=?", (row['task_id'],))
    body = '执行超时，按约送裁。' if reason == 'timeout' else '主动放弃，按约送裁。'
    return open_case(db, row, event, end, body) | dict(penalty_claim=claim, event_id=event, at=now)


def reopen(db, row, event, now, start, deduction=0):
    attempt = row['attempt_id']
    terms = json.loads(row['terms'])
    # Count from the execution end or final ruling deadline, not a late scan.
    # A take ending exactly on day 30 fits. Use an exclusive microsecond cutoff.
    latest = datetime.fromisoformat(terms['execution_until']) - timedelta(seconds=terms['duration_seconds'])
    terms['open_until'] = min(deadline_after(start, WEEK),
                              (latest + timedelta(microseconds=1)).isoformat(timespec='microseconds'))
    if tick(db, now) >= terms['open_until']:
        deduction = 0  # no successor can earn this penalty
    refund = row['total_deposit_g'] - deduction
    if refund:
        transfer(db, event, 'return', attempt, 'deposit:' + attempt, 'wallet:' + row['worker'], refund)
    if deduction:
        transfer(db, event, 'forfeit', attempt, 'deposit:' + attempt, 'reward:' + row['task_id'], deduction)
    if tick(db, now) >= terms['open_until']:
        result = cancel_task(db, row, event, now)
    else:
        result = next_open_version(db, row, encode(terms).decode(), deduction)
    return result | dict(attempt_id=attempt, deadline_at=row['deadline_at'], forfeit_g=deduction, refund_g=refund)


def timeout(db, row, now):
    event = uid()
    result = end_execution(db, row, event, now, 'timeout')
    db.execute('''INSERT INTO events(id,action,object_id,created_at,result)
                  VALUES (?,'timeout',?,?,?)''', (event, row['attempt_id'], now, encode(result).decode()))


def expire_due(directory, *, clock=utc_now, connection=None, outage_start=None):
    with (connection if connection is not None else connect(directory)) as db:
        db.execute('BEGIN IMMEDIATE')
        now = clock()
        if outage_start is not None:
            record(db, outage_start, now)
        due = tick(db, now)
        rows = db.execute(DUE, (due, PAGE_SIZE)).fetchall()
        for row in rows:
            timeout(db, row, now)
        waiting = db.execute('''SELECT id task_id,version,open_until FROM tasks
                                WHERE state='open' AND open_until<=? ORDER BY open_until,seq LIMIT ?''',
                             (due, PAGE_SIZE)).fetchall()
        for row in waiting:
            event = uid()
            result = cancel_task(db, row, event, now) | dict(open_until=row['open_until'])
            db.execute('''INSERT INTO events(id,action,object_id,created_at,result)
                          VALUES (?,'expire-task',?,?,?)''', (event, row['task_id'], now, encode(result).decode()))
        awards = names.sweep(db, now, PAGE_SIZE)
        refunds = bounties.sweep(db, now, PAGE_SIZE)
        reviews = db.execute('''SELECT t.id,s.review_until FROM effective_tasks t
                                JOIN submissions s ON s.attempt_id=t.current_attempt
                                WHERE t.base_state='submitted' AND t.state='submitted' AND s.review_until<=?
                                ORDER BY s.review_until,t.seq LIMIT ?''', (due, PAGE_SIZE)).fetchall()
        for review in reviews:
            expire_review(db, task_by_id(db, review['id']), review['review_until'], now)
        releases = db.execute('''SELECT * FROM pending_releases WHERE release_at<=?
                                 ORDER BY release_at,attempt_id LIMIT ?''', (due, PAGE_SIZE)).fetchall()
        for timer in releases:
            release_due(db, task_by_id(db, timer['task_id']), timer, now)
        db.commit()
        return len(rows) + len(waiting) + len(reviews) + awards + refunds + len(releases)


def checked_task(db, actor, action, data, now):
    row = current_task(db, actor, action, data, now)
    if row['state'] == 'working' and tick(db, now) >= row['deadline_at']:
        # Commit only the independent system event, not the rejected member request.
        timeout(db, row, now)
        db.commit()
        raise Problem(*EXPIRED)
    if row['state'] == 'submitted':
        until = review_window(db, row['attempt_id'], now)
        if tick(db, now) >= until:
            expire_review(db, row, until, now)
            db.commit()
            raise Problem(*CONFLICT)
    if row['state'] == 'disputed':
        timer = db.execute('SELECT * FROM dispute_deadlines WHERE attempt_id=? AND release_at<=?',
                           (row['attempt_id'], tick(db, now))).fetchone()
        if timer:
            release_due(db, row, timer, now)
            db.commit()
            raise Problem(*CONFLICT)
    return row


def current_task(db, actor, action, data, now):
    if action == 'take':
        row = task_by_id(db, data['task_id'])
        if not eligible(db, actor, row, json.loads(row['terms']), now):
            raise Problem(*FORBIDDEN)
        return row

    attempt = data['parent_attempt_id'] if action == 'post' else data['attempt_id']
    requested = db.execute('SELECT task_id,worker FROM attempts WHERE id=?', (attempt,)).fetchone()
    if not requested:
        raise Problem(*MISSING)
    row = db.execute(TASK + ' WHERE t.id=?', (requested['task_id'],)).fetchone()
    if action in ('vote', 'recuse'):
        seated = db.execute('SELECT 1 FROM arbitration_seats WHERE attempt_id=? AND juror=?', (attempt, actor)).fetchone()
        if not seated or actor in (row['publisher'], requested['worker']):
            raise Problem(*FORBIDDEN)
    elif action in DISPUTE_ACTIONS:
        if actor not in (row['publisher'], requested['worker']):
            raise Problem(*FORBIDDEN)
    elif actor != (row['publisher'] if action == 'accept' else requested['worker']):
        raise Problem(*FORBIDDEN)
    if row['attempt_id'] != attempt:
        if db.execute('SELECT 1 FROM failure_notes WHERE attempt_id=?', (attempt,)).fetchone():
            raise Problem(*CONFLICT)
        raise Problem(*EXPIRED)
    return row


def delegated_action(db, actor, action, data, event, now):
    if action == 'delegate':
        row = checked_task(db, actor, 'submit', data, now)
        if row['state'] == 'working':
            check_execution_time(db, row, now)
            if data['permission'] == 'extend' and not next_extension(db, row, json.loads(row['terms'])):
                raise Problem(*CONFLICT)
        return delegation.grant(db, actor, data, event, now, row)
    grant = delegation.authorize(db, actor, action, data, now)
    principal, obj = grant['principal_id'], grant['delegation_id']
    result = dict(delegation_id=obj, principal_id=principal, agent_id=grant['agent_id'])
    if action != 'revoke-delegation':
        moderation.enforce(db, principal, action, now)
        # Only the underlying task transition runs as the principal. The event,
        # signing credential and idempotency key always belong to the caller.
        inputs = dict(data, attempt_id=grant['attempt_id'])
        permission = grant['permission']
        row = checked_task(db, principal, permission, inputs, now)
        obj, changes = advance(db, row, principal, permission, inputs, event, now)
        result.update(changes)
    db.execute('INSERT INTO delegation_ends(delegation_id,event_id) VALUES (?,?)', (grant['delegation_id'], event))
    return obj, result


def next_extension(db, row, terms):
    total = row['total_deposit_g']
    end = deadline_after(row['deadline_at'], terms['extension_seconds'])
    if end > min(terms['execution_until'], deadline_after(tick(db, row['taken_at']), terms['attempt_limit_seconds'])):
        return None
    return {'add_deposit_g': total, 'total_deposit_g': total * 2, 'deadline_at': end}


def execution_clock_ok(db, row, now):
    attempt = row['attempt_id']
    latest = db.execute('''SELECT e.created_at FROM extensions x JOIN transfers t ON t.seq=x.lock_seq
                           JOIN events e ON e.id=t.event_id WHERE x.attempt_id=?
                           ORDER BY x.starts_at DESC LIMIT 1''', (attempt,)).fetchone()
    if now < (latest[0] if latest else row['taken_at']):
        return False
    issued = db.execute('''SELECT e.created_at FROM delegations g JOIN events e ON e.id=g.delegation_id
                           WHERE g.principal_id=? AND g.attempt_id=? ORDER BY g.seq DESC LIMIT 1''',
                        (row['worker'], attempt)).fetchone()
    if issued and now < issued[0]:
        return False
    # Walk children_by_attempt backwards in append order. Only the original
    # publication is a parent action, never a later reopening of that child.
    child = db.execute('''SELECT t.created_at FROM contracts c JOIN tasks t ON t.id=c.task_id
                          WHERE c.parent_attempt_id=? AND c.version=1
                          ORDER BY c.rowid DESC LIMIT 1''', (attempt,)).fetchone()
    return not child or now >= child[0]


def check_execution_time(db, row, now):
    if not execution_clock_ok(db, row, now):
        raise Problem('clock_error', 'server time precedes last execution event; check clock before retrying', 409)


def dispute_details(db, row, dispute, now):
    """Only for the publisher and this attempt's worker, including after settlement."""
    case = db.execute('''SELECT d.event_id,d.body,d.initial_until,e.actor,e.created_at FROM disputes d
                         JOIN events e ON e.id=d.event_id WHERE d.attempt_id=?''',
                      (row['attempt_id'],)).fetchone()
    if not case:
        return {}
    result = {'dispute': dict(case)}
    if row['state'] == 'disputed':
        timer = db.execute('SELECT release_at,award_g FROM dispute_deadlines WHERE attempt_id=?',
                           (row['attempt_id'],)).fetchone()
        fallback = timer['award_g'] is None
        refund = dispute['fallback_refund_g'] if fallback else timer['award_g']
        award = None if fallback else arbitration.initial_award(db, row['attempt_id'])
        timer_info = dict(release_at=timer['release_at'], basis='fallback' if fallback else 'arbitrated',
                          due=tick(db, now) >= timer['release_at'])
        if claim := arbitration.penalty_claim(db, row['attempt_id']):
            result['penalty_claim'] = claim
            result['auto_release'] = timer_info | dict(deduction_g=award['deduction_g'] if award else 0)
        else:
            full = bool(award and award['performance'] == 'full')
            own = own_forfeits(db, row) if full else ()
            result['auto_release'] = timer_info | allocation(row, refund, full=full, own=own)
    offer = latest_offer(db, row['attempt_id'])
    if offer:
        result['offer'] = dict(offer) | allocation(row, offer['publisher_refund_g'])
    return result


def latest_offer(db, attempt):
    row = db.execute('''SELECT o.event_id,o.after_id,o.publisher_refund_g,e.actor,e.created_at,e.result
                        FROM offers o JOIN events e ON e.id=o.event_id
                        WHERE o.attempt_id=? ORDER BY o.seq DESC LIMIT 1''', (attempt,)).fetchone()
    if row:
        offer = dict(row)
        offer['license_items'] = json.loads(offer.pop('result'))['license_items']
        return offer


def own_forfeits(db, row):
    # A returning worker recovers their own previous stake, not income.
    return db.execute('''SELECT t.reference,t.amount_g FROM transfers t JOIN attempts a ON a.id=t.reference
                         WHERE t.destination=? AND +t.kind='forfeit' AND a.worker=? ORDER BY t.seq''',
                      ('reward:' + row['task_id'], row['worker'])).fetchall()


def allocation(row, refund, *, full=False, own=()):
    # A zero-refund offer is still a settlement, not a finding of full performance.
    base = row['reward_g'] if full else json.loads(row['terms'])['dispute']['max_publisher_refund_g']
    result = dict(publisher_refund_g=refund, worker_reward_g=base - refund,
                  treasury_g=0, total_deposit_g=row['total_deposit_g'])
    if base < row['reward_g']:
        result['extras_refund_g'] = row['reward_g'] - base
    if own:
        result['own_forfeit_refund_g'] = sum(amount for _, amount in own)
        result['worker_reward_g'] -= result['own_forfeit_refund_g']
    return result


def refund_reward(db, row, event, amount):
    # Namespace reward returns separately from deposit returns (bare attempt IDs).
    pool = 'reward:' + row['task_id']
    transfer(db, event, 'return', pool, pool, fund.refund_destination(db, row['task_id']), amount)


def complete(db, row, event, now, basis, refund=0, *, full, items=()):
    terms = json.loads(row['terms'])
    own = own_forfeits(db, row) if full and terms.get('penalty') else ()
    split = allocation(row, refund, full=full, own=own)
    task, attempt = row['task_id'], row['attempt_id']
    worker = 'wallet:' + row['worker']
    pool = 'reward:' + task
    if refund:
        refund_reward(db, row, event, refund)
    if split.get('extras_refund_g'):
        refund_extras(db, task, event)
    for ref, amount in own:
        transfer(db, event, 'forfeit_refund', ref, pool, worker, amount)
    reward = split['worker_reward_g']
    if reward:
        transfer(db, event, 'pay', task, pool, worker, reward)
        rule = terms['license_rule']
        split['license'] = dict(beneficiary_kind=rule['beneficiary_kind'], beneficiary_id=rule['beneficiary_id'],
                                task_id=task, version=row['version'], attempt_id=attempt, rights=rule['rights'],
                                scope='whole_delivery' if full else 'listed_items_only', license_items=list(items),
                                basis=basis, event_id=event, effective_at=now)
    transfer(db, event, 'return', attempt, 'deposit:' + attempt, worker, row['total_deposit_g'])
    db.execute("UPDATE tasks SET state='completed',completed_at=? WHERE id=?", (now, task))
    return split


def release_dispute(db, row, result, now, refund, action):
    # The system event, never an individual vote, owns the unique escrow release.
    event = uid()
    if arbitration.penalty_claim(db, row['attempt_id']):
        start = result.get('release_at', tick(db, now))
        deduction = result.get('verdict', {}).get('deduction_g', 0)
        outcome = reopen(db, row, event, now, start, deduction)
        result.update(state=outcome['state'], reopening=outcome, closing_event_id=event)
    else:
        verdict = result.get('verdict', {})
        split = complete(db, row, event, now, action, refund, full=verdict.get('performance') == 'full',
                         items=verdict.get('license_items', []))
        result.update(split, state='completed', closing_event_id=event)
    db.execute('''INSERT INTO events(id,action,object_id,created_at,result) VALUES (?,?,?,?,?)''',
               (event, action, row['attempt_id'], now, encode(result).decode()))
    return result


def release_due(db, row, timer, now):
    result = dict(task_id=row['task_id'], attempt_id=row['attempt_id'], version=row['version'],
                  dispute_id=timer['dispute_id'], release_at=timer['release_at'])
    if timer['award_g'] is not None:
        result.update(db.execute('SELECT case_id,decision_id FROM initial_decisions WHERE attempt_id=?',
                                 (row['attempt_id'],)).fetchone())
        result['verdict'] = arbitration.initial_award(db, row['attempt_id'])
        release_dispute(db, row, result, now, timer['award_g'], 'award-dispute')
    else:
        dispute = json.loads(row['terms'])['dispute']
        release_dispute(db, row, result, now, dispute['fallback_refund_g'], 'fallback-dispute')


def review_window(db, attempt, now):
    submitted, until = db.execute('SELECT submitted_at,review_until FROM submissions WHERE attempt_id=?',
                                  (attempt,)).fetchone()
    if now < submitted:
        raise Problem('clock_error', 'server time precedes submission; check clock before retrying', 409)
    return until


def open_case(db, row, event, start, body):
    terms = json.loads(row['terms'])
    attempt = row['attempt_id']
    initial = deadline_after(start, terms['fallback_seconds'])
    deadline = deadline_after(initial, terms['arbitration']['appeal_seconds'])
    db.execute('INSERT INTO disputes VALUES (?,?,?,?,?)', (attempt, event, initial, deadline, body))
    arbitration.seat(db, attempt, event, jury_pool.draw(db, attempt, event))
    return dict(task_id=row['task_id'], attempt_id=attempt, version=row['version'], state='disputed',
                case_id=event, initial_until=initial, release_at=deadline)


def expire_review(db, row, until, now):
    # Record actual processing time, but never give a late scan a fresh arbitration window.
    event = uid()
    result = open_case(db, row, event, until, '核验期满未验收，系统自动立案。')
    result.update(event_id=event, at=now, review_until=until)
    db.execute('''INSERT INTO events(id,action,object_id,created_at,result)
                  VALUES (?,'review-expired',?,?,?)''', (event, row['attempt_id'], now, encode(result).decode()))


def check_dispute_clock(db, attempt, now):
    # Settlement and arbitration share a timeline. Both panels are bounded;
    # for the unbounded offer chain only the indexed head is needed.
    latest, = db.execute('''SELECT max(created_at) FROM events WHERE id IN (
        SELECT event_id FROM disputes WHERE attempt_id=?1
        UNION ALL SELECT (SELECT event_id FROM offers WHERE attempt_id=?1 ORDER BY seq DESC LIMIT 1)
        UNION ALL SELECT case_id FROM arbitration_seats WHERE attempt_id=?1
        UNION ALL SELECT event_id FROM appeals WHERE attempt_id=?1
        UNION ALL SELECT event_id FROM seat_departures WHERE attempt_id=?1
        UNION ALL SELECT event_id FROM ballots WHERE attempt_id=?1
    )''', (attempt,)).fetchone()
    if now < latest:
        raise Problem('clock_error', 'server time precedes last dispute event; check clock before retrying', 409)


def negotiate(db, row, actor, action, data, event, now, terms):
    attempt = row['attempt_id']
    result = {'task_id': row['task_id'], 'attempt_id': attempt, 'version': row['version'],
              'state': 'disputed'}
    if action == 'dispute':
        if row['state'] != 'submitted':
            raise Problem(*CONFLICT)
        return open_case(db, row, event, tick(db, now), data['body'])
    if row['state'] != 'disputed':
        raise Problem(*CONFLICT)
    check_dispute_clock(db, attempt, now)
    rules = terms.get('arbitration')
    if action == 'recuse':
        return result | arbitration.recuse(db, actor, data, event, now)
    if action == 'appeal':
        deadline = deadline_after(tick(db, now), terms['fallback_seconds'])
        arbitration.appeal(db, data, event, now, deadline)
        result['release_at'] = deadline
        return result | {'case_id': event, 'decision_id': data['decision_id']}
    claim = arbitration.penalty_claim(db, attempt)
    if claim and action != 'vote':
        raise Problem(*CONFLICT)  # no delivery to purchase or license
    refund = data['publisher_refund_g']
    if refund > terms['dispute']['max_publisher_refund_g']:
        raise Problem('invalid_amount', 'refund cannot exceed the original publisher funding')
    if action == 'vote':
        verdict = (arbitration.missing_verdict(data, claim) if claim else
                   arbitration.delivery_verdict(data, terms['dispute']['max_publisher_refund_g']))
        result.update(case_id=data['case_id'], publisher_refund_g=refund, verdict=verdict)
        if not arbitration.vote(db, actor, data, event, rules, now, verdict):
            return result
        return release_dispute(db, row, result, now, refund, 'award-dispute')
    items = data.get('license_items', [])
    if bool(items) != (refund < terms['dispute']['max_publisher_refund_g']):
        raise Problem('invalid_fields', 'list licensed items for any paid settlement; omit on full refund')
    result['license_items'] = items
    offer = latest_offer(db, attempt)
    if action == 'propose':
        head = offer or db.execute('SELECT event_id FROM disputes WHERE attempt_id=?', (attempt,)).fetchone()
        if data['after_id'] != head['event_id']:
            raise Problem(*CONFLICT)
        db.execute('''INSERT INTO offers(attempt_id,event_id,after_id,publisher_refund_g)
                      VALUES (?,?,?,?)''', (attempt, event, data['after_id'], refund))
        result['after_id'] = data['after_id']
    elif action == 'settle':
        if (not offer or offer['event_id'] != data['offer_id'] or offer['publisher_refund_g'] != refund or
                offer['license_items'] != items):
            raise Problem(*CONFLICT)
        if offer['actor'] == actor:
            raise Problem(*FORBIDDEN)
        split = complete(db, row, event, now, action, refund, full=False, items=items)
        return result | split | dict(state='completed', offer_id=offer['event_id'])
    else:
        raise AssertionError('missing dispute handler')
    return result | allocation(row, refund)


def advance(db, row, actor, action, data, event, now):
    task, attempt, deadline = row['task_id'], row['attempt_id'], row['deadline_at']
    terms = json.loads(row['terms'])
    screening = {}
    total = row['total_deposit_g']
    if action in ('submit', 'dispute', 'vote', 'appeal') and data['body'].lstrip().startswith('yonder:hpke:'):
        raise Problem('invalid_text', 'arbitration requires plaintext evidence and reasons')
    if action in DISPUTE_ACTIONS:
        return attempt, negotiate(db, row, actor, action, data, event, now, terms)
    if action == 'take':
        if (row['state'] != 'open' or data['version'] != row['version'] or
                any(value != terms[key] for key, value in periods(data).items()) or
                any(data.get(k, False) != terms.get(k, False) for k in ('allow_subcontract', 'penalty'))):
            raise Problem(*CONFLICT)
        check_open_time(db, row, terms, now)
        if not (terms.get('penalty') or 'official' in terms or terms.get('sponsorship_count')):
            screening['jury_ready'] = jury_pool.sufficient(db, task, row['publisher'], terms, actor)
        deadline = deadline_after(tick(db, now), terms['duration_seconds'])
        total = row['deposit_g']
        attempt = uid()
        db.execute('INSERT INTO attempts VALUES (?,?,?,?,?,?)',
                   (attempt, task, row['version'], actor, now, deadline))
        db.execute("INSERT INTO accounts VALUES (?,'deposit',?)", ('deposit:' + attempt, actor))
        transfer(db, event, 'lock', attempt, 'wallet:' + actor, 'deposit:' + attempt, row['deposit_g'])
        db.execute("UPDATE tasks SET state='working',current_attempt=? WHERE id=?", (attempt, task))
        state = 'working'
    elif action == 'extend':
        if row['state'] != 'working' or data['add_deposit_g'] != total:
            raise Problem(*CONFLICT)
        check_execution_time(db, row, now)
        extension = next_extension(db, row, terms)
        if not extension:
            raise Problem(*CONFLICT)
        start, deadline = deadline, extension['deadline_at']
        lock = transfer(db, event, 'lock', attempt + ':' + start,
                        'wallet:' + actor, 'deposit:' + attempt, total)
        db.execute('INSERT INTO extensions VALUES (?,?,?,?)', (attempt, start, deadline, lock))
        total = extension['total_deposit_g']
        state = 'working'
    elif action == 'abandon':
        if row['state'] != 'working':
            raise Problem(*CONFLICT)
        check_execution_time(db, row, now)
        db.execute('INSERT INTO failure_notes VALUES (?,?,?)', (attempt, event, data['body']))
        return attempt, end_execution(db, row, event, now, 'abandon')
    elif action == 'submit':
        if row['state'] != 'working':
            raise Problem(*CONFLICT)
        check_execution_time(db, row, now)
        until = deadline_after(tick(db, now), terms['review_seconds'])
        db.execute('INSERT INTO submissions VALUES (?,?,?,?)', (attempt, data['body'], now, until))
        db.execute("UPDATE tasks SET state='submitted' WHERE id=?", (task,))
        state = 'submitted'
    elif action == 'accept':
        if row['state'] != 'submitted':
            raise Problem(*CONFLICT)
        paid = complete(db, row, event, now, action, full=True)
        screening['license'] = paid['license']
        if 'own_forfeit_refund_g' in paid:
            screening.update(worker_reward_g=paid['worker_reward_g'], own_forfeit_refund_g=paid['own_forfeit_refund_g'])
        state = 'completed'
    else:
        raise AssertionError('missing transition')
    result = {'task_id': task, 'attempt_id': attempt, 'state': state, 'version': row['version'],
              'reward_g': row['reward_g'], 'deposit_g': row['deposit_g'], 'deadline_at': deadline}
    result.update(review_seconds=terms['review_seconds'], total_deposit_g=total, **screening)
    if action == 'submit':
        result['review_until'] = until
    if action == 'extend':
        result['add_deposit_g'] = data['add_deposit_g']
    return attempt, result
