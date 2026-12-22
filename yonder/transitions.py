"""Task authorization, execution and expiry under the service transaction."""

import json

from . import bounties, jury_pool, names, originals
from .cases import expire_review, open_case, release_due, review_window
from .common import DISPUTE_ACTIONS, deadline_after, encode, epoch_ms
from .opportunities import eligible
from .outages import record, tick
from .parameters import PAGE_SIZE
from .settlement import cancel_task, complete, reopen
from .store import FORBIDDEN, Problem, connect, transfer, uid, utc_now
from .task_state import (CONFLICT, MISSING, check_execution_time, check_open_time,
                         next_extension, periods, task_by_id)

EXPIRED = ('expired', 'attempt timed out; refresh the task before taking a new version', 409)

# Fetch contracts only for a due batch.
ACTIVE = '''SELECT a.task_id,a.version,a.id attempt_id,a.deadline_at,
                   (SELECT sum(amount_g) FROM transfers WHERE destination=a.id) total_deposit_g
            FROM tasks t JOIN effective_attempts a ON a.id=t.current_attempt
            WHERE t.state=1 '''
DUE = f'''SELECT d.*,c.reward_g,c.terms,(SELECT worker FROM attempts WHERE id=d.attempt_id) worker
          FROM ({ACTIVE} AND a.deadline_at<=? ORDER BY a.deadline_at LIMIT ?) d
          JOIN contracts c ON c.task_id=d.task_id AND c.version=d.version
          ORDER BY d.deadline_at'''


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
        duration = deadline - start
        unused = deadline - min(deadline, max(start, end))
        cap = amount - amount * unused // duration
        segments.append(dict(start=start, deadline=deadline, lock_g=amount, cap_g=cap))
    claim = dict(reason=reason, ended_at=end, segments=segments, cap_g=sum(s['cap_g'] for s in segments))
    db.execute("UPDATE tasks SET state=2 WHERE id=?", (row['task_id'],))
    body = '执行超时，按约送裁。' if reason == 'timeout' else '主动放弃，按约送裁。'
    return open_case(db, row, event, end, body) | dict(penalty_claim=claim, event_id=event, at=now)


def timeout(db, row, now):
    event = uid(db)
    result = end_execution(db, row, event, now, 'timeout')
    db.execute('''INSERT INTO events(id,action,object_id,created_at,result)
                  VALUES (?,1,?,?,?)''', (event, row['attempt_id'], now, encode(result).decode()))


def expire_due(directory, *, clock=utc_now, connection=None, outage_start=None):
    with (connection if connection is not None else connect(directory)) as db:
        db.execute('BEGIN IMMEDIATE')
        now = epoch_ms(clock())
        if outage_start is not None:
            record(db, outage_start, now)
        due = tick(db, now)
        rows = db.execute(DUE, (due, PAGE_SIZE)).fetchall()
        for row in rows:
            timeout(db, row, now)
        waiting = db.execute('''SELECT id task_id,version,open_until FROM tasks
                                WHERE state=0 AND open_until<=? ORDER BY open_until,seq LIMIT ?''',
                             (due, PAGE_SIZE)).fetchall()
        for row in waiting:
            event = uid(db)
            result = cancel_task(db, row, event, now) | dict(open_until=row['open_until'])
            db.execute('''INSERT INTO events(id,action,object_id,created_at,result)
                          VALUES (?,2,?,?,?)''', (event, row['task_id'], now, encode(result).decode()))
        names.sweep(db, now, PAGE_SIZE)
        refunds = bounties.sweep(db, now, PAGE_SIZE)
        reviews = db.execute('''SELECT t.id,s.review_until FROM effective_tasks t
                                JOIN submissions s ON s.attempt_id=t.current_attempt
                                WHERE t.base_state=2 AND t.state='submitted' AND s.review_until<=?
                                ORDER BY s.review_until,t.seq LIMIT ?''', (due, PAGE_SIZE)).fetchall()
        for review in reviews:
            expire_review(db, task_by_id(db, review['id']), review['review_until'], now)
        releases = db.execute('''SELECT * FROM pending_releases WHERE release_at<=?
                                 ORDER BY release_at,attempt_id LIMIT ?''', (due, PAGE_SIZE)).fetchall()
        for timer in releases:
            release_due(db, task_by_id(db, timer['task_id']), timer, now)
        db.commit()
        return len(rows) + len(waiting) + len(reviews) + refunds + len(releases)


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
    row = task_by_id(db, requested['task_id'])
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


def leading_text(body):
    if isinstance(body, str):
        return body.lstrip()
    from codecs import getincrementaldecoder
    decoder = getincrementaldecoder('utf8')()
    prefix = ''
    while len(prefix) < len('yonder:hpke:') and (raw := body.read(originals.BLOCK)):
        prefix = (prefix + decoder.decode(raw)).lstrip()
    body.seek(0)
    return prefix

def require_plaintext(body):
    if leading_text(body).startswith('yonder:hpke:'):
        raise Problem('invalid_text', 'arbitration requires plaintext evidence and reasons')


def advance(db, row, actor, action, data, event, now):
    task, attempt, deadline = row['task_id'], row['attempt_id'], row['deadline_at']
    terms = json.loads(row['terms'])
    screening = {}
    total = row['total_deposit_g']
    if action == 'submit':
        require_plaintext(data['body'])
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
        attempt = uid(db)
        db.execute('INSERT INTO attempts VALUES (?,?,?,?,?,?)',
                   (attempt, task, row['version'], actor, now, deadline))
        db.execute("INSERT INTO accounts VALUES (?,2,?)", (attempt, actor))
        transfer(db, event, 'lock', attempt, actor, attempt, row['deposit_g'])
        db.execute("UPDATE tasks SET state=1,current_attempt=? WHERE id=?", (attempt, task))
        state = 'working'
    elif action == 'extend':
        if row['state'] != 'working' or data['add_deposit_g'] != total:
            raise Problem(*CONFLICT)
        check_execution_time(db, row, now)
        extension = next_extension(db, row, terms)
        if not extension:
            raise Problem(*CONFLICT)
        start, deadline = deadline, extension['deadline_at']
        lock = transfer(db, event, 'lock', event, actor, attempt, total)
        db.execute('INSERT INTO extensions VALUES (?,?,?,?)', (attempt, start, deadline, lock))
        total = extension['total_deposit_g']
        state = 'working'
    elif action == 'abandon':
        if row['state'] != 'working':
            raise Problem(*CONFLICT)
        check_execution_time(db, row, now)
        db.execute('INSERT INTO failure_notes VALUES (?,?,?)', (attempt, event, originals.save(db, event, data['body'])))
        return attempt, end_execution(db, row, event, now, 'abandon')
    elif action == 'submit':
        if row['state'] != 'working':
            raise Problem(*CONFLICT)
        check_execution_time(db, row, now)
        until = deadline_after(tick(db, now), terms['review_seconds'])
        size = originals.save(db, event, data['body'])
        db.execute('INSERT INTO submissions VALUES (?,?,?,?,?)', (attempt, event, size, now, until))
        db.execute("UPDATE tasks SET state=2 WHERE id=?", (task,))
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
