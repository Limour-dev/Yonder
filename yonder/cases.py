"""Case lifecycle shared by member requests and deadline scans in the writer transaction."""

import json

from . import arbitration, jury_pool
from .codes import ACTION
from .common import deadline_after, encode
from .outages import tick
from .settlement import complete, reopen
from .store import Problem, uid


def release_dispute(db, row, result, now, refund, action):
    # The system event, never an individual vote, owns the unique escrow release.
    event = uid(db)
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
               (event, ACTION[action], row['attempt_id'], now, encode(result).decode()))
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
        initial = json.loads(row['terms'])['initial_reward_g']
        release_dispute(db, row, result, now, initial, 'fallback-dispute')


def review_window(db, attempt, now):
    submitted, until = db.execute('SELECT submitted_at,review_until FROM submissions WHERE attempt_id=?',
                                  (attempt,)).fetchone()
    if now < submitted:
        raise Problem('clock_error', 'server time precedes submission; check clock before retrying', 409)
    return until


def open_case(db, row, event, start, system_note=None, *, body_bytes=None):
    terms = json.loads(row['terms'])
    attempt = row['attempt_id']
    initial = deadline_after(start, terms['fallback_seconds'])
    deadline = deadline_after(initial, arbitration.APPEAL_SECONDS)
    db.execute('INSERT INTO disputes VALUES (?,?,?,?,?,?)', (attempt, event, initial, deadline, system_note, body_bytes))
    arbitration.seat(db, attempt, event, jury_pool.draw(db, attempt, event))
    return dict(task_id=row['task_id'], attempt_id=attempt, version=row['version'], state='disputed',
                case_id=event, initial_until=initial, release_at=deadline)


def expire_review(db, row, until, now):
    # Record actual processing time, but never give a late scan a fresh arbitration window.
    event = uid(db)
    result = open_case(db, row, event, until, '核验期满未验收，系统自动立案。')
    result.update(event_id=event, at=now, review_until=until)
    db.execute('''INSERT INTO events(id,action,object_id,created_at,result)
                  VALUES (?,3,?,?,?)''', (event, row['attempt_id'], now, encode(result).decode()))
