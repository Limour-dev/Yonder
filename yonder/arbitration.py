"""Independent draws and named panels. All seat changes, ballots and decisions are append-only."""

import json

from .common import deadline_after
from . import jury_pool
from .store import Problem


CONFLICT = ('state_changed', 'refresh the dispute and check its arbitration status', 409)
PANELS = ('juror_ids', 'reserve_ids', 'appeal_juror_ids')
OPTIONS = PANELS + ('replacement_seconds', 'appeal_seconds')


def roster(options):
    return [member for key in PANELS for member in options.get(key, ())]


def volunteering(db, actor):
    # Commit order, not wall time. Withdrawing affects future draws and signatures only.
    choice = db.execute('''SELECT action FROM events WHERE actor=?
                           AND action IN ('volunteer-jury','withdraw-jury') ORDER BY rowid DESC LIMIT 1''',
                        (actor,)).fetchone()
    return bool(choice and choice[0] == 'volunteer-jury')


def available(db, rules):
    return all(volunteering(db, j) for j in roster(rules))


def options(db, publisher, data, official):
    panel = roster(data)
    authorizer = official.get('authorizer_id')
    if (len(data['juror_ids']) != 3 or len(data.get('reserve_ids', ())) > 3 or
            ('appeal_juror_ids' in data and len(data['appeal_juror_ids']) != 3) or
            len(set(panel)) != len(panel) or publisher in panel or data.get('target_member_id') in panel or
            authorizer in panel or
            any(not db.execute('SELECT 1 FROM members WHERE id=?', (j,)).fetchone() for j in panel)):
        raise Problem('invalid_fields', 'choose distinct independent guild members: three per panel, up to three reserves')
    barred = {publisher, *panel, *data.get('excluded_member_ids', ())}
    if authorizer:
        barred.add(authorizer)
    if db.execute('SELECT count(*) FROM members').fetchone()[0] <= len(barred):
        raise Problem('invalid_fields', 'leave at least one non-juror eligible to take the task')
    if not available(db, data):
        raise Problem('jury_unavailable', 'all jurors, reserves and reviewers must volunteer before signing', 409)
    return {key: data[key] for key in OPTIONS if key in data}


def describe(terms):
    visibility = 'parties_and_pending_jurors_on_escalation'
    rules = terms['arbitration']
    rules.update(when='either_party_after_dispute', evidence='plaintext_submission_and_objection_only',
                 consent='volunteers_at_post_and_take', recusal='any_pending_seat',
                 vote='one_final_refund_amount_and_reason_per_juror', release='immediate_on_two_identical_refunds',
                 zero_refund_vote='full_performance_including_extras',
                 appeal=False, replacement=False, disclosure='ballots_to_parties_after_award_or_split',
                 no_majority='fallback_at_deadline_not_before_appeal_until')
    if 'reserve_ids' in rules:
        rules.update(replacement='next_unused_reserve_on_recusal_or_party_request_after_seat_wait')
    if 'appeal_seconds' in rules:
        rules.update(appeal='either_party_once_after_first_majority_or_split_before_deadline',
                     disclosure='ballots_to_parties_after_each_decision_or_split',
                     evidence='plaintext_submission_objection_and_on_appeal_appeal_reason',
                     release='auto_unappealed_majority_at_appeal_until_or_immediate_new_panel_majority',
                     on_appeal='restart_fallback_seconds_uphold_initial_unless_new_majority')
    if 'draw' in rules:
        rules.update(when='automatic_on_dispute', consent='volunteers_at_draw',
                     replacement='redraw_on_recusal', shortage='no_partial_panel', conflicts='entire_task_tree',
                     signing=('requires_three_volunteers' if 'official' in terms or terms.get('sponsorship_count')
                              else 'shortage_allowed_completed_work_may_go_unpaid'))
    terms['delivery_visibility'] = terms['dispute']['visibility'] = visibility


def seat(db, attempt, case, members, rules, now):
    wait = rules.get('replacement_seconds')
    replaceable = deadline_after(now, wait) if wait else None
    db.executemany('INSERT INTO arbitration_seats(attempt_id,juror,case_id,replaceable_at) VALUES (?,?,?,?)',
                   ((attempt, juror, case, replaceable) for juror in members))


def open_case(db, data, event, rules, now):
    attempt = data['attempt_id']
    dispute = db.execute('SELECT event_id FROM disputes WHERE attempt_id=?', (attempt,)).fetchone()
    if (not rules or 'draw' in rules or dispute['event_id'] != data['dispute_id'] or
            db.execute('SELECT 1 FROM arbitration_seats WHERE attempt_id=?', (attempt,)).fetchone()):
        raise Problem(*CONFLICT)
    seat(db, attempt, event, rules['juror_ids'], rules, now)


# A reserve joins at the departure that appointed them, not at case opening.
# Check the same half-open window for evidence, lists and counts, even before a scan.
PENDING = '''juror=?1 AND release_at>?2 AND (SELECT created_at FROM events WHERE id=coalesce(
    (SELECT event_id FROM seat_departures d WHERE d.attempt_id=pending_seats.attempt_id
     AND d.successor=pending_seats.juror), pending_seats.case_id))<=?2'''


def pending_count(db, actor, now):
    return db.execute('SELECT count(*) FROM pending_seats WHERE ' + PENDING, (actor, now)).fetchone()[0]


def jury(db, actor, now, before, page):
    sql = f'''WITH batch AS (
                 SELECT seq,attempt_id,case_id,task_id,version,publisher,worker,replaceable_at,release_at FROM pending_seats
                 WHERE {PENDING} AND (?=0 OR seq<?) ORDER BY seq DESC LIMIT ?)
             SELECT b.*,c.title FROM batch b JOIN contracts c USING(task_id,version) ORDER BY b.seq DESC'''
    return page(db, sql, (actor, now, before, before)) | {'volunteering': volunteering(db, actor)}


def pending_seat(db, actor, attempt, now):
    return db.execute(f'SELECT * FROM pending_seats WHERE {PENDING} AND attempt_id=?',
                      (actor, now, attempt)).fetchone()


def next_reserve(db, rules, attempt):
    # The queue is shared across both rounds. A departed juror never returns.
    used = {s[0] for s in db.execute('SELECT juror FROM arbitration_seats WHERE attempt_id=?', (attempt,))}
    return next((j for j in rules.get('reserve_ids', ()) if j not in used), None)


def replace(db, actor, data, event, rules, now):
    attempt, case = data['attempt_id'], data['case_id']
    juror = data.get('juror_id', actor)
    current = pending_seat(db, juror, attempt, now)
    if not current or current['case_id'] != case:
        raise Problem(*CONFLICT)
    if 'draw' in rules:
        if 'juror_id' in data:
            raise Problem(*CONFLICT)
        successor = next(iter(jury_pool.draw(db, attempt, event, 1)), None)
    else:
        successor = next_reserve(db, rules, attempt)
    if 'juror_id' in data and (not successor or not current['replaceable_at'] or
                               now < current['replaceable_at'] or data['reserve_id'] != successor):
        raise Problem(*CONFLICT)
    if successor:
        seat(db, attempt, case, [successor], rules, now)
    db.execute('INSERT INTO seat_departures VALUES (?,?,?,?)', (attempt, juror, event, successor))
    return {'case_id': case, 'juror_id': juror, 'reserve_id': successor}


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
    if 'appeal_seconds' in rules and not db.execute('SELECT 1 FROM appeals WHERE attempt_id=?', (attempt,)).fetchone():
        db.execute('INSERT INTO initial_decisions VALUES (?,?,?,?,?)',
                   (attempt, case, event, refund if matches == 2 else None, deadline_after(now, rules['appeal_seconds'])))
        return False
    return matches == 2


def decision(db, data):
    row = db.execute('''SELECT i.* FROM initial_decisions i LEFT JOIN appeals a USING(attempt_id)
                        WHERE i.attempt_id=? AND i.decision_id=? AND a.event_id IS NULL''',
                     (data['attempt_id'], data['decision_id'])).fetchone()
    if not row:
        raise Problem(*CONFLICT)
    return row


def appeal(db, data, event, rules, now, deadline):
    first = decision(db, data)
    if now >= first['appeal_until']:
        raise Problem(*CONFLICT)
    attempt = data['attempt_id']
    db.execute('INSERT INTO appeals VALUES (?,?,?,?)', (attempt, event, deadline, data['body']))
    reviewers = jury_pool.draw(db, attempt, event) if 'draw' in rules else rules['appeal_juror_ids']
    seat(db, attempt, event, reviewers, rules, now)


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
        info = {'case_id': current['case_id'], 'can_vote': True, 'replaceable_at': current['replaceable_at']}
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
        (SELECT case_id FROM arbitration_seats WHERE attempt_id=?1 ORDER BY seq LIMIT 1),
        (SELECT event_id FROM disputes WHERE attempt_id=?1 AND ?2))''',
        (attempt, 'draw' in row['terms']['arbitration'])).fetchone()
    if not case:
        return {}
    info = dict(case)
    votes = ballots(db, attempt, case['case_id'])
    status = 'split' if len(votes) == 3 else 'pending'
    closed = row['state'] == 'completed'
    first = db.execute('''SELECT case_id,decision_id,publisher_refund_g,appeal_until FROM initial_decisions
                          WHERE attempt_id=?''', (attempt,)).fetchone()
    if first:
        info['initial'] = dict(first)
        if first['case_id'] != case['case_id']:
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
    if current_award or len(votes) == 3 or (first and first['case_id'] == case['case_id']):
        info['ballots'] = votes
    rules = row['terms']['arbitration']
    if 'draw' in rules:
        info['panel_formed'] = bool(db.execute('SELECT 1 FROM arbitration_seats WHERE attempt_id=? AND case_id=?',
                                               (attempt, case['case_id'])).fetchone())
    info['departures'] = [dict(r) for r in db.execute('''SELECT d.*,e.action,e.actor,e.created_at,s.case_id
        FROM seat_departures d JOIN events e ON e.id=d.event_id JOIN arbitration_seats s USING(attempt_id,juror)
        WHERE d.attempt_id=? ORDER BY d.rowid''', (attempt,))]
    if 'reserve_ids' in rules:
        if status == 'pending':
            reserve = next_reserve(db, rules, attempt)
            info['next_reserve_id'] = reserve
            info['pending_seats'] = [dict(s) | {'can_replace': bool(reserve and now >= s['replaceable_at'])}
                                     for s in db.execute('''SELECT juror,replaceable_at FROM pending_seats
                                         WHERE attempt_id=? ORDER BY seq''', (attempt,))]
    return {'arbitration': info}
