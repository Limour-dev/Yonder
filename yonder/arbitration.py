"""Fixed, jointly agreed panel for a single disputed attempt."""

from .store import Problem


CONFLICT = ('state_changed', 'refresh the dispute and check its arbitration status', 409)


def configure(db, publisher, data, terms):
    panel = data['juror_ids']
    if (len(panel) != 3 or publisher in panel or data.get('target_member_id') in panel or
            db.execute('SELECT count(*) FROM members WHERE id IN (?,?,?)', panel).fetchone()[0] != 3):
        raise Problem('invalid_fields', 'choose three other guild members, distinct from the target')
    barred = {publisher, *panel, *data.get('excluded_member_ids', ())}
    if db.execute('SELECT count(*) FROM members').fetchone()[0] <= len(barred):
        raise Problem('invalid_fields', 'leave at least one non-juror eligible to take the task')
    visibility = 'parties_and_pending_jurors_on_escalation'
    terms.update(template='m2-arbitration-test-v1', delivery_visibility=visibility,
                 arbitration={'juror_ids': panel, 'when': 'either_party_after_dispute',
                              'evidence': 'plaintext_submission_and_objection_only',
                              'vote': 'one_final_refund_amount_and_reason_per_juror',
                              'release': 'immediate_on_two_identical_refunds',
                              'appeal': False, 'replacement': False,
                              'disclosure': 'ballots_to_parties_after_award_or_split',
                              'no_majority': 'hold_until_mutual_settlement'})
    terms['dispute'].update(visibility=visibility, no_agreement='hold_unless_arbitration_award')


def open_case(db, data, event, terms):
    attempt = data['attempt_id']
    dispute = db.execute('SELECT event_id FROM disputes WHERE attempt_id=?', (attempt,)).fetchone()
    if ('arbitration' not in terms or dispute['event_id'] != data['dispute_id'] or
            db.execute('SELECT 1 FROM arbitration_seats WHERE attempt_id=?', (attempt,)).fetchone()):
        raise Problem(*CONFLICT)
    db.executemany('INSERT INTO arbitration_seats(attempt_id,juror,case_id) VALUES (?,?,?)',
                   ((attempt, juror, event) for juror in terms['arbitration']['juror_ids']))


PENDING = '''FROM arbitration_seats s JOIN attempts a ON a.id=s.attempt_id
             JOIN tasks t ON t.current_attempt=s.attempt_id AND t.id=a.task_id
             WHERE s.juror=? AND t.state='submitted' AND NOT EXISTS (
                 SELECT 1 FROM ballots b WHERE b.attempt_id=s.attempt_id AND b.juror=s.juror)'''


def pending_count(db, actor):
    return db.execute('SELECT count(*) ' + PENDING, (actor,)).fetchone()[0]


def jury(db, actor, before, page):
    sql = f'''WITH batch AS (
                  SELECT s.seq,s.attempt_id,s.case_id,a.task_id,a.version {PENDING}
                  AND (?=0 OR s.seq<?) ORDER BY s.seq DESC LIMIT ?)
              SELECT b.*,c.title FROM batch b JOIN contracts c USING(task_id,version) ORDER BY b.seq DESC'''
    return page(db, sql, (actor, before, before))


def pending_case(db, actor, attempt):
    row = db.execute('SELECT s.case_id ' + PENDING + ' AND s.attempt_id=?', (actor, attempt)).fetchone()
    return row[0] if row else None


def details(db, row, actor):
    """No access for outsiders. A juror loses evidence access on voting or closure."""
    attempt = row['attempt_id']
    if actor not in (row['publisher'], row['worker']):
        case = pending_case(db, actor, attempt)
        if not case:
            return {}
        submission = db.execute('SELECT body,submitted_at FROM submissions WHERE attempt_id=?', (attempt,))
        objection = db.execute('''SELECT d.event_id,d.body,e.actor,e.created_at FROM disputes d
                                  JOIN events e ON e.id=d.event_id WHERE d.attempt_id=?''', (attempt,))
        return {'arbitration': {'case_id': case, 'can_vote': True},
                'submission': dict(submission.fetchone()), 'dispute': dict(objection.fetchone())}

    case = db.execute('''SELECT s.case_id,e.actor,e.created_at FROM arbitration_seats s
                         JOIN events e ON e.id=s.case_id WHERE s.attempt_id=? LIMIT 1''', (attempt,)).fetchone()
    if not case:
        return {}
    ballots = [dict(b) for b in db.execute('''SELECT b.juror,b.event_id,b.publisher_refund_g,b.body,e.created_at
                   FROM ballots b JOIN events e ON e.id=b.event_id WHERE b.attempt_id=? ORDER BY b.rowid''', (attempt,))]
    status = 'split' if len(ballots) == 3 else 'pending'
    if row['state'] == 'completed':
        status = 'awarded' if row['closing']['state'] == 'arbitrated' else 'settled'
    info = dict(case) | {'status': status, 'vote_count': len(ballots)}
    if status == 'awarded' or len(ballots) == 3:
        info['ballots'] = ballots
    return {'arbitration': info}


def vote(db, actor, data, event):
    """Return whether this immutable ballot makes a strict majority."""
    attempt, refund = data['attempt_id'], data['publisher_refund_g']
    if pending_case(db, actor, attempt) != data['case_id']:
        raise Problem(*CONFLICT)
    db.execute('INSERT INTO ballots VALUES (?,?,?,?,?)', (attempt, actor, event, refund, data['body']))
    return db.execute('SELECT count(*) FROM ballots WHERE attempt_id=? AND publisher_refund_g=?',
                      (attempt, refund)).fetchone()[0] == 2
