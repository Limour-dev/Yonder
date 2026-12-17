"""Independent volunteer draws. Seat changes, ballots and decisions are append-only."""

import json

from .common import deadline_after
from . import jury_pool
from .store import Problem


CONFLICT = ('state_changed', 'refresh the dispute and check its arbitration status', 409)


def volunteering(db, actor):
    # Commit order, not wall time. Withdrawing affects future draws and signatures only.
    choice = db.execute('''SELECT action FROM events WHERE actor=?
                           AND action IN ('volunteer-jury','withdraw-jury') ORDER BY rowid DESC LIMIT 1''',
                        (actor,)).fetchone()
    return bool(choice and choice[0] == 'volunteer-jury')


def describe(terms):
    terms['arbitration'].update(
        when='automatic_on_dispute_or_review_expiry', consent='volunteers_at_draw',
        evidence='plaintext_submission_objection_and_on_appeal_appeal_reason', recusal='any_pending_seat',
        vote='one_final_refund_amount_and_reason_per_juror', zero_refund_vote='full_performance_including_extras',
        appeal='either_party_once_after_first_majority_split_or_expiry_before_deadline',
        disclosure='ballots_to_parties_after_each_decision_or_split',
        release='auto_unappealed_majority_at_appeal_until_or_immediate_new_panel_majority',
        initial='fallback_seconds_from_dispute_or_review_until',
        no_majority='refund_at_appeal_until_unless_appealed_or_settled',
        on_appeal='fallback_seconds_from_appeal_uphold_initial_unless_new_majority',
        replacement='redraw_on_recusal', shortage='no_partial_panel', conflicts='entire_task_tree',
        signing=('requires_three_volunteers' if 'official' in terms or terms.get('sponsorship_count')
                 else 'shortage_allowed_completed_work_may_go_unpaid'))
    terms['delivery_visibility'] = terms['dispute']['visibility'] = 'parties_and_pending_jurors_on_escalation'


def seat(db, attempt, case, members):
    db.executemany('INSERT INTO arbitration_seats(attempt_id,juror,case_id) VALUES (?,?,?)',
                   ((attempt, juror, case) for juror in members))


# A replacement joins at the departure that appointed them, not at case opening.
# Check the same half-open window for evidence, lists and counts, even before a scan.
PENDING = '''juror=?1 AND release_at>?2 AND (SELECT created_at FROM events WHERE id=coalesce(
    (SELECT event_id FROM seat_departures d WHERE d.attempt_id=pending_seats.attempt_id
     AND d.successor=pending_seats.juror), pending_seats.case_id))<=?2'''


def pending_count(db, actor, now):
    return db.execute('SELECT count(*) FROM pending_seats WHERE ' + PENDING, (actor, now)).fetchone()[0]


def jury(db, actor, now, before, page):
    sql = f'''WITH batch AS (
                 SELECT seq,attempt_id,case_id,task_id,version,publisher,worker,release_at FROM pending_seats
                 WHERE {PENDING} AND (?=0 OR seq<?) ORDER BY seq DESC LIMIT ?)
             SELECT b.*,c.title FROM batch b JOIN contracts c USING(task_id,version) ORDER BY b.seq DESC'''
    return page(db, sql, (actor, now, before, before)) | {'volunteering': volunteering(db, actor)}


def pending_seat(db, actor, attempt, now):
    return db.execute(f'SELECT * FROM pending_seats WHERE {PENDING} AND attempt_id=?',
                      (actor, now, attempt)).fetchone()


def recuse(db, actor, data, event, now):
    attempt, case = data['attempt_id'], data['case_id']
    current = pending_seat(db, actor, attempt, now)
    if not current or current['case_id'] != case:
        raise Problem(*CONFLICT)
    successor = next(iter(jury_pool.draw(db, attempt, event, 1)), None)
    if successor:
        seat(db, attempt, case, [successor])
    db.execute('INSERT INTO seat_departures VALUES (?,?,?,?)', (attempt, actor, event, successor))
    return {'case_id': case, 'juror_id': actor, 'reserve_id': successor}


def vote(db, actor, data, event, rules, now):
    """Count only this case's votes. Only a final majority can release escrow."""
    attempt, case, refund = data['attempt_id'], data['case_id'], data['publisher_refund_g']
    current = pending_seat(db, actor, attempt, now)
    if not current or current['case_id'] != case:
        raise Problem(*CONFLICT)
    db.execute('INSERT INTO ballots VALUES (?,?,?,?,?)', (attempt, actor, event, refund, data['body']))
    count, matches = db.execute('''SELECT count(*),sum(b.publisher_refund_g=?) FROM arbitration_seats s
        JOIN ballots b USING(attempt_id,juror) WHERE s.attempt_id=? AND s.case_id=?''',
        (refund, attempt, case)).fetchone()
    if matches < 2 and count < 3:
        return False
    if not db.execute('SELECT 1 FROM appeals WHERE attempt_id=?', (attempt,)).fetchone():
        db.execute('INSERT INTO initial_decisions VALUES (?,?,?,?,?)',
                   (attempt, case, event, refund if matches == 2 else None, deadline_after(now, rules['appeal_seconds'])))
        return False
    return matches == 2


def initial_result(db, attempt, at):
    # No scan or synthetic ballot required. Bind a timed-out decision to the
    # opening receipt, which fixes both deadlines even if the panel is empty.
    return db.execute('''SELECT d.event_id case_id,coalesce(i.decision_id,d.event_id) decision_id,
                         i.publisher_refund_g,coalesce(i.appeal_until,d.unresolved_until) appeal_until,
                         i.decision_id IS NULL expired
                         FROM disputes d LEFT JOIN initial_decisions i USING(attempt_id)
                         WHERE d.attempt_id=? AND (i.decision_id IS NOT NULL OR d.initial_until<=?)''',
                      (attempt, at)).fetchone()


def appeal(db, data, event, now, deadline):
    attempt = data['attempt_id']
    first = initial_result(db, attempt, now)
    if (not first or data['decision_id'] != first['decision_id'] or now >= first['appeal_until'] or
            db.execute('SELECT 1 FROM appeals WHERE attempt_id=?', (attempt,)).fetchone()):
        raise Problem(*CONFLICT)
    db.execute('INSERT INTO appeals VALUES (?,?,?,?)', (attempt, event, deadline, data['body']))
    reviewers = jury_pool.draw(db, attempt, event)
    seat(db, attempt, event, reviewers)


def ballots(db, attempt, case):
    return [dict(b) for b in db.execute('''SELECT b.juror,b.event_id,b.publisher_refund_g,b.body,e.created_at
        FROM arbitration_seats s JOIN ballots b USING(attempt_id,juror) JOIN events e ON e.id=b.event_id
        WHERE s.attempt_id=? AND s.case_id=? ORDER BY b.rowid''', (attempt, case))]


def details(db, row, actor, now):
    """Jurors lose evidence access on voting, departure, decision or closure."""
    attempt = row['attempt_id']
    if actor not in (row['publisher'], row['worker']):
        current = pending_seat(db, actor, attempt, now)
        if not current:
            return {}
        info = {'case_id': current['case_id'], 'can_vote': True}
        info['release_at'] = current['release_at']
        appeal = db.execute('SELECT body FROM appeals WHERE event_id=?', (current['case_id'],)).fetchone()
        if appeal:
            info['appeal_body'] = appeal[0]
        submission = db.execute('SELECT body,submitted_at FROM submissions WHERE attempt_id=?', (attempt,))
        objection = db.execute('''SELECT d.event_id,d.body,e.actor,e.created_at FROM disputes d
                                  JOIN events e ON e.id=d.event_id WHERE d.attempt_id=?''', (attempt,))
        return {'arbitration': info, 'submission': dict(submission.fetchone()), 'dispute': dict(objection.fetchone())}

    # An empty draw is still a case, including an appeal without reviewers.
    case = db.execute('''SELECT e.id case_id,e.actor,e.created_at FROM events e WHERE e.id=coalesce(
        (SELECT event_id FROM appeals WHERE attempt_id=?1),
        (SELECT event_id FROM disputes WHERE attempt_id=?1))''', (attempt,)).fetchone()
    if not case:
        return {}
    info = dict(case)
    votes = ballots(db, attempt, case['case_id'])
    status = 'split' if len(votes) == 3 else 'pending'
    closed = row['state'] == 'completed'
    first = initial_result(db, attempt, row['completed_at'] or now)
    if first:
        info['initial'] = dict(first) | {'expired': bool(first['expired'])}
        if first['case_id'] != case['case_id']:
            if not first['expired']:
                info['initial']['ballots'] = ballots(db, attempt, first['case_id'])
            info['appeal_body'] = db.execute('SELECT body FROM appeals WHERE attempt_id=?', (attempt,)).fetchone()[0]
        elif not closed and now < first['appeal_until']:
            status = 'appealable'
    if closed:
        status = {'arbitrated': 'awarded', 'fallback': 'fallback', 'settled': 'settled'}[row['closing']['state']]
    elif row['auto_release']['due']:
        status = 'pending_release'
    info.update(status=status, vote_count=len(votes))
    if status == 'awarded' and first and case['case_id'] != first['case_id']:
        winner = db.execute('SELECT result FROM events WHERE id=?', (row['closing']['closing_event_id'],)).fetchone()
        info['upheld_initial'] = json.loads(winner[0])['case_id'] == first['case_id']
    current_award = status == 'awarded' and not info.get('upheld_initial')
    if current_award or len(votes) == 3 or (first and not first['expired'] and first['case_id'] == case['case_id']):
        info['ballots'] = votes
    info['panel_formed'] = bool(db.execute('SELECT 1 FROM arbitration_seats WHERE attempt_id=? AND case_id=?',
                                           (attempt, case['case_id'])).fetchone())
    info['departures'] = [dict(r) for r in db.execute('''SELECT d.*,e.action,e.actor,e.created_at,s.case_id
        FROM seat_departures d JOIN events e ON e.id=d.event_id JOIN arbitration_seats s USING(attempt_id,juror)
        WHERE d.attempt_id=? ORDER BY d.rowid''', (attempt,))]
    return {'arbitration': info}
