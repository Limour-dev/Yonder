"""A signature survives removal from the board. Only the signer can report delivery."""
import json

from . import clauses, notices, originals, references
from .codes import ACTION
from .notices import CHANGED, MISSING
from .outages import tick
from .store import FORBIDDEN, Problem

PUBLICATION = '''SELECT p.promise_id,p.issuer,p.space_id,p.subject_issue_id,p.subject_promise_id,
                        p.clause_revision_id,p.statement,p.completion_id,p.delivery_bytes,
                        e.created_at issued_at,e.action,e.result,c.action closing,c.created_at completed_at
                 FROM promises p JOIN events e ON e.id=p.promise_id
                 LEFT JOIN events c ON c.id=p.completion_id '''
OUTCOME = {None: None, ACTION['fulfil-promise']: 'fulfilled', ACTION['withdraw-promise']: 'withdrawn',
           ACTION['confirm-delivery']: 'paid', ACTION['expire-promise']: 'refunded'}
# The personal count and its drill-down must use exactly the same audience.
MINE = '''p.issuer=? AND (p.space_id IS NULL OR p.space_id IN
          (SELECT space_id FROM space_members WHERE member_id=?))'''


def outstanding(db, actor):
    return db.execute(f'SELECT count(*) FROM promises p WHERE {MINE} AND p.completion_id IS NULL',
                      (actor, actor)).fetchone()[0]


def visible(call, ref):
    row = call.db.execute(PUBLICATION + 'WHERE p.promise_id=?', (ref,)).fetchone()
    if not row:
        raise Problem(*MISSING)
    notices.audience(call, row['space_id'])
    return dict(row)


def describe(db, row, detail=False):
    row['statement'] = references.render(db, row['promise_id'], 0, row['statement'])
    row['outcome'] = OUTCOME[row.pop('closing')]
    size = row.pop('delivery_bytes')
    if detail and size is not None:
        row['delivery'] = originals.Source(row['completion_id'], 0, size)
    receipt = row.pop('result')
    if row.pop('action') == ACTION['back-promise']:
        terms = json.loads(receipt)
        confirmed = db.execute('''SELECT r.member_id,e.id event_id,e.created_at at FROM reviewers r
                                  JOIN events e ON e.id=r.confirmation_id
                                  WHERE r.promise_id=? ORDER BY e.id''', (row['promise_id'],))
        row['guarantee'] = {k: terms[k] for k in ('amount_g', 'reviewer_ids', 'recipient_id', 'duration_seconds', 'deadline_at')}
        row['guarantee']['confirmations'] = [dict(r) for r in confirmed]
    return row


def board(call, subject):
    """Subjects fix the audience. An explicit space is always a constraint."""
    data = call.data
    boards = set()
    if 'issue_id' in data:
        boards.add(notices.visible(call, data['issue_id'])['space_id'])
    if subject:
        boards.add(visible(call, subject)['space_id'])
    if 'space_id' in data:
        boards.add(notices.audience(call, data['space_id']))
    if len(boards) > 1:
        raise Problem(*MISSING)
    return next(iter(boards), None)


def query(call):
    db, actor, data = call.db, call.actor, call.data
    if call.action == 'promise':
        return describe(db, visible(call, data['promise_id']), True)
    before = data['before'] or (1 << 63) - 1
    if data.get('include_spaces'):
        return page(call, MINE + ' AND p.promise_id<?', (actor, actor, before))
    space = board(call, data.get('subject_promise_id'))
    sql = 'p.space_id IS ? AND p.promise_id<? '
    args = (space, before)
    if 'issue_id' in data:
        sql += 'AND p.promise_id IN (SELECT promise_id FROM promise_links WHERE issue_id=?) '
        args += (data['issue_id'],)
    if 'subject_promise_id' in data:
        sql += 'AND p.subject_promise_id=? '
        args += (data['subject_promise_id'],)
    personal = data.get('personal')
    if personal == 'issued':
        sql += 'AND p.issuer=?'
        args += (actor,)
    elif personal == 'beneficiary':
        sql += 'AND p.subject_promise_id IN (SELECT promise_id FROM promises WHERE issuer=?) AND e.action=?'
        args += (actor, ACTION['back-promise'])
    elif personal == 'review':
        # Withdrawal ends the invitation, not the hold. Only settlement moves funds.
        sql += '''AND p.promise_id IN (
                    SELECT r.promise_id FROM reviewers r JOIN reservations h USING(promise_id)
                    JOIN promises w ON w.promise_id=h.work_id
                    WHERE r.member_id=? AND r.confirmation_id IS NULL AND h.deadline_at>?
                    AND (w.completion_id IS NULL OR w.delivery_bytes IS NOT NULL))'''
        args += (actor, tick(db, call.now))
    return page(call, sql, args)


def page(call, where, args):
    if call.data.get('outstanding'):
        where += ' AND p.completion_id IS NULL'
    sql = PUBLICATION + 'WHERE ' + where + ' ORDER BY p.promise_id DESC LIMIT ?'
    result = call.page(call.db, sql, args, cursor='promise_id')
    for row in result['items']:
        describe(call.db, row)
        if call.data.get('personal') == 'review':
            # Expose only the receipt, not the contents of the work. Review invitations
            # can precede delivery, and a withdrawal is not a delivery.
            delivery = call.db.execute('''SELECT completion_id FROM promises
                WHERE promise_id=? AND space_id IS NULL AND delivery_bytes IS NOT NULL''',
                (row['subject_promise_id'],)).fetchone()
            if delivery:
                row['delivery_id'] = delivery[0]
    return result


def check_signature(call):
    references.check(call, call.data['statement'])
    for blank in call.data.get('fields', ()):
        references.check(call, blank['value'])


def sign(call, event, subject=None):
    data, db = call.data, call.db
    revision = clauses.signed_revision(db, data)
    issue = data.get('issue_id')
    if issue and subject:
        raise Problem('invalid_fields', 'choose one subject')
    space = board(call, subject)
    form = {k: data[k] for k in ('clause', 'fields') if k in data}
    if space is not None and 'space_id' not in data:
        form['inherited_space'] = True  # Replay the exact signed input, not the resolved scope.
    db.execute('INSERT INTO promises VALUES (?,?,?,?,?,?,?,?,NULL,NULL)',
               (event, call.actor, space, issue, subject, revision,
                originals.compact(db, event, data['statement']), json.dumps(form, ensure_ascii=False)))
    if issue:
        db.execute('INSERT INTO promise_links VALUES (?,?)', (issue, event))
    return event, dict(promise_id=event)


def mutate(call, event):
    db, actor, action, data = call.db, call.actor, call.action, call.data
    if action == 'make-promise':
        check_signature(call)
        return sign(call, event, data.get('subject_promise_id'))
    ref = data['promise_id']
    row = visible(call, ref)
    if row['issuer'] != actor:
        raise Problem(*FORBIDDEN)
    if 'issue_id' in data:
        target = data['issue_id']
        if notices.visible(call, target)['space_id'] != row['space_id']:
            raise Problem(*MISSING)
        sql = ('INSERT OR IGNORE INTO promise_links VALUES (?,?)' if action == 'attach-promise' else
               'DELETE FROM promise_links WHERE issue_id=? AND promise_id=?')
        if not db.execute(sql, (target, ref)).rowcount:
            raise Problem(*CHANGED)
    else:
        if row['completion_id'] or row['action'] == ACTION['back-promise']:
            raise Problem(*CHANGED)
        size = originals.save(db, event, data['body']) if action == 'fulfil-promise' else None
        db.execute('UPDATE promises SET completion_id=?,delivery_bytes=? WHERE promise_id=?', (event, size, ref))
    return ref, dict(promise_id=ref)
