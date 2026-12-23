"""Current task projection, visibility and execution windows, without write handlers."""

from .common import deadline_after
from .opportunities import latest_extension, open_clock_ok
from .outages import tick
from .parameters import REVIEW_LIMIT
from .store import Problem

WEEK = 7 * 86400
OPEN_SECONDS = 2 * WEEK
EXECUTION_SECONDS = 30 * 86400
TASK_STATES = ('open', 'working', 'submitted', 'disputed', 'completed', 'cancelled')
CONFLICT = ('state_changed', 'refresh the task and check its version, terms and attempt', 409)
MISSING = ('not_found', 'check the task or attempt ID', 404)

TASK = '''SELECT t.id task_id,t.publisher,t.state,t.version,t.created_at,t.completed_at,
                 t.cancelled_at,t.cancellable,
                 c.title,c.publication_id,c.criteria_bytes,c.reward_g,c.deposit_g,c.terms,c.parent_attempt_id,
                 a.id attempt_id,a.worker,a.taken_at,a.deadline_at,a.initial_deadline_at
          FROM effective_tasks t JOIN contracts c ON c.task_id=t.id AND c.version=t.version
          LEFT JOIN effective_attempts a ON a.id=t.current_attempt'''


def periods(data):
    # Apply identical defaults to publication and the worker's confirmation.
    duration = data.get('duration_seconds', 86400)
    return dict(duration_seconds=duration,
                review_seconds=data.get('review_seconds', REVIEW_LIMIT), fallback_seconds=data.get('fallback_seconds', REVIEW_LIMIT))


def windows():
    return dict(attempt_limit_seconds=WEEK, execution_seconds=EXECUTION_SECONDS,
                open_seconds=OPEN_SECONDS, reopen_seconds=WEEK)


def task_by_id(db, task):
    row = db.execute(TASK + ' WHERE t.id=?', (task,)).fetchone()
    if not row:
        raise Problem(*MISSING)
    return row


def visible_task(db, actor, task):
    row = task_by_id(db, task)
    if row['state'] in ('working', 'submitted') and actor not in (row['publisher'], row['worker']):
        raise Problem(*MISSING)
    return row


def check_open_time(db, row, terms, now):
    if tick(db, now) >= terms['open_until']:
        raise Problem('expired', 'the waiting period ended; refund pending', 409)
    if not open_clock_ok(db, row, terms, now):
        raise Problem('clock_error', 'server time precedes current contract version', 409)


def waiting_terms(times, now):
    if times['duration_seconds'] > WEEK:
        raise Problem('invalid_duration', 'execution cannot exceed seven days')
    return dict(open_until=deadline_after(now, OPEN_SECONDS), execution_until=deadline_after(now, EXECUTION_SECONDS))


def next_extension(db, row, terms):
    limit = min(terms['execution_until'], deadline_after(tick(db, row['taken_at']), WEEK))
    remaining = (limit - row['deadline_at']) // 1000
    if remaining <= 0:
        return None
    # A proposal is just a receipt. Only a countersignature creates an interval.
    last = latest_extension(db, row['attempt_id'])
    result = dict(after_id=last['event_id'] if last else row['attempt_id'], max_seconds=remaining)
    if last and 'after_id' in last:
        result.update(offer_id=last['event_id'], proposer_id=last['proposer_id'],
                      extension_seconds=last['extension_seconds'], deadline_at=last['proposed_deadline_at'])
    return result


def execution_clock_ok(db, row, now):
    attempt = row['attempt_id']
    latest = db.execute('''SELECT created_at FROM events WHERE object_id=? AND action IN (13,14)
                           ORDER BY id DESC LIMIT 1''', (attempt,)).fetchone()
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
                          ORDER BY c.task_id DESC LIMIT 1''', (attempt,)).fetchone()
    return not child or now >= child[0]


def check_execution_time(db, row, now):
    if not execution_clock_ok(db, row, now):
        raise Problem('clock_error', 'server time precedes last execution event; check clock before retrying', 409)
