"""Task authorization, execution and expiry under the service transaction."""

from dataclasses import dataclass
from itertools import islice
import json

from . import bounties, jury_pool, mailbox, names, originals, parameters
from .cases import expire_review, release_due, review_window
from .common import DISPUTE_ACTIONS, deadline_after, encode, epoch_ms
from .opportunities import eligible
from .outages import record, tick
from .settlement import cancel_task, complete, reopen
from .store import FORBIDDEN, Problem, connect, transfer, uid, utc_now
from .task_state import (CONFLICT, MISSING, check_execution_time, check_open_time,
                         next_extension, task_by_id)
from .transaction import Source, Transaction

EXPIRED = ('expired', 'attempt timed out; refresh the task before taking a new version', 409)

EXECUTING = ''' FROM tasks t JOIN effective_attempts a ON a.id=t.current_attempt
                JOIN contracts c ON c.task_id=a.task_id AND c.version=a.version
                WHERE t.state=1 '''
ATTEMPT = 'SELECT a.task_id,a.version,a.id attempt_id,a.deadline_at,c.deposit_g'
ACTIVE = ATTEMPT + EXECUTING
DUE = ATTEMPT + ',c.reward_g,c.terms,a.worker' + EXECUTING + 'AND a.deadline_at<=? ORDER BY a.deadline_at LIMIT ?'


def timeout(db, row, now):
    event = uid(db)
    result = reopen(db, row, event, now, row['deadline_at'])
    db.execute('''INSERT INTO events(id,action,object_id,created_at,result)
                  VALUES (?,1,?,?,?)''', (event, row['attempt_id'], now, encode(result).decode()))


def expire_open(db, row, now):
    event = uid(db)
    result = cancel_task(db, row, event, now) | dict(open_until=row['open_until'])
    db.execute('''INSERT INTO events(id,action,object_id,created_at,result)
                  VALUES (?,2,?,?,?)''', (event, row['task_id'], now, encode(result).decode()))


def open_dispute(db, row, now):
    expire_review(db, task_by_id(db, row['id']), row['review_until'], now)


def release(db, timer, now):
    release_due(db, task_by_id(db, timer['task_id']), timer, now)


@dataclass(frozen=True)
class ExpiryBatch:
    processed: int
    more: bool


def due_work(db, now, limit):
    at = tick(db, now)
    waiting = db.execute('''SELECT id task_id,version,open_until FROM tasks
                            WHERE state=0 AND open_until<=? ORDER BY open_until,seq LIMIT ?''',
                         (at, limit)).fetchall()
    reviews = db.execute('''SELECT t.id,s.review_until FROM effective_tasks t
                            JOIN submissions s ON s.attempt_id=t.current_attempt
                            WHERE t.base_state=2 AND t.state='submitted' AND s.review_until<=?
                            ORDER BY s.review_until,t.seq LIMIT ?''', (at, limit)).fetchall()

    def releases():
        return db.execute('''SELECT * FROM pending_releases WHERE release_at<=?
                             ORDER BY release_at,attempt_id LIMIT ?''', (at, limit)).fetchall()

    # Materialize before mutating. Give each nonempty queue a turn, sharing one
    # transaction budget. Leases run on UTC, not the paused contract timeline.
    queues = ((timeout, db.execute(DUE, (at, limit)).fetchall()),
              (expire_open, waiting), (names.expire, names.due(db, now, limit)),
              (bounties.expire, bounties.due(db, at, limit)),
              (open_dispute, reviews), (release, releases()))
    for i in range(max(len(rows) for _, rows in queues)):
        for apply, rows in queues:
            if i < len(rows):
                yield apply, rows[i]

    # A late review may have created an already-due release, even in the last slot.
    if reviews:
        for timer in releases():
            yield release, timer


def expire_due(directory, *, clock=utc_now, connection=None, on_commit=None, outage_start=None):
    with (connection if connection is not None else connect(directory)) as db:
        db = Transaction(db, on_commit)
        now = epoch_ms(clock())
        mailbox.sweep(db, now)
        if outage_start is not None:
            record(db, outage_start, now)
        budget = parameters.EXPIRY_BATCH_SIZE
        work = due_work(db, now, budget + 1)
        processed = 0
        for apply, row in islice(work, budget):
            apply(db, row, now)
            processed += 1
        more = next(work, None) is not None
        db.commit()
        return ExpiryBatch(processed, more)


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
    elif action in DISPUTE_ACTIONS or action == 'extend':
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
    while len(prefix) < len('yonder:hpke:') and (raw := body.read(parameters.STREAM_CHUNK_BYTES)):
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
    if action == 'submit':
        require_plaintext(data['body'])
    if action == 'take':
        if row['state'] != 'open' or data['version'] != row['version']:
            raise Problem(*CONFLICT)
        check_open_time(db, row, terms, now)
        screening['jury_ready'] = jury_pool.sufficient(db, task, row['publisher'], terms, actor)
        deadline = deadline_after(tick(db, now), terms['duration_seconds'])
        attempt = uid(db)
        db.execute('INSERT INTO attempts VALUES (?,?,?,?,?,?)',
                   (attempt, task, row['version'], actor, now, deadline))
        if row['deposit_g']:
            db.execute('INSERT INTO accounts VALUES (?,2,?)', (attempt, actor))
            transfer(db, event, 'lock', attempt, actor, attempt, row['deposit_g'])
        db.execute("UPDATE tasks SET state=1,current_attempt=? WHERE id=?", (attempt, task))
        db.changed(Source.TASK, task)
        state = 'working'
    elif action == 'extend':
        if row['state'] != 'working':
            raise Problem(*CONFLICT)
        check_execution_time(db, row, now)
        extension = next_extension(db, row, terms)
        seconds = data['extension_seconds']
        if not extension or seconds > extension['max_seconds']:
            raise Problem(*CONFLICT)
        end = deadline_after(deadline, seconds)
        screening['extension_seconds'] = seconds
        if 'offer_id' in data:
            if (data['offer_id'] != extension.get('offer_id') or actor == extension['proposer_id']
                    or seconds != extension['extension_seconds']):
                raise Problem(*CONFLICT)
            db.execute('INSERT INTO extensions VALUES (?,?,?,?)', (attempt, deadline, end, event))
            deadline = end
            screening['offer_id'] = data['offer_id']
        else:
            if 'delegation_id' not in data and extension['after_id'] != data['after_id']:
                raise Problem(*CONFLICT)
            screening.update(after_id=extension['after_id'], proposer_id=actor, proposed_deadline_at=end)
        state = 'working'
    elif action == 'abandon':
        if row['state'] != 'working':
            raise Problem(*CONFLICT)
        check_execution_time(db, row, now)
        db.execute('INSERT INTO failure_notes VALUES (?,?,?)', (attempt, event, originals.save(db, event, data['body'])))
        return attempt, reopen(db, row, event, now, tick(db, now))
    elif action == 'submit':
        if row['state'] != 'working':
            raise Problem(*CONFLICT)
        check_execution_time(db, row, now)
        until = deadline_after(tick(db, now), terms['review_seconds'])
        size = originals.save(db, event, data['body'])
        db.execute('INSERT INTO submissions VALUES (?,?,?,?,?)', (attempt, event, size, now, until))
        db.execute("UPDATE tasks SET state=2 WHERE id=?", (task,))
        db.changed(Source.TASK, task)
        state = 'submitted'
    elif action == 'accept':
        if row['state'] != 'submitted':
            raise Problem(*CONFLICT)
        paid = complete(db, row, event, now, action, full=True)
        screening['license'] = paid['license']
        state = 'completed'
    else:
        raise AssertionError('missing transition')
    result = {'task_id': task, 'attempt_id': attempt, 'state': state, 'version': row['version'],
              'reward_g': row['reward_g'], 'deposit_g': row['deposit_g'], 'deadline_at': deadline,
              'review_seconds': terms['review_seconds'], **screening}
    if action == 'submit':
        result['review_until'] = until
    return attempt, result
