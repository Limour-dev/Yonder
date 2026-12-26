"""A signature survives removal from the board. Only the signer can report delivery."""
import json

from . import clauses, notices, originals, references
from .codes import ACTION
from .notices import CHANGED, MISSING
from .store import FORBIDDEN, Problem

PUBLICATION = '''SELECT p.*,e.created_at issued_at,e.action,e.result,c.action closing
                 FROM promises p JOIN events e ON e.id=p.promise_id
                 LEFT JOIN events c ON c.id=p.completion_id '''
OUTCOME = {None: None, ACTION['fulfil-promise']: 'fulfilled', ACTION['withdraw-promise']: 'withdrawn',
           ACTION['confirm-delivery']: 'paid', ACTION['expire-promise']: 'refunded'}


def visible(call, ref):
    row = call.db.execute(PUBLICATION + 'WHERE p.promise_id=?', (ref,)).fetchone()
    if not row:
        raise Problem(*MISSING)
    notices.audience(call, row['space_id'])
    return dict(row)


def describe(db, row, detail=False):
    row['statement'] = references.render(db, row['promise_id'], 0, row['statement'])
    del row['form_input']
    row['outcome'] = OUTCOME[row.pop('closing')]
    size = row.pop('delivery_bytes')
    if detail and size is not None:
        row['delivery'] = originals.Source(row['completion_id'], 0, size)
    receipt = row.pop('result')
    if row.pop('action') == ACTION['back-promise']:
        terms = json.loads(receipt)
        confirmed = db.execute('SELECT member_id FROM reviewers WHERE promise_id=? AND confirmation_id IS NOT NULL',
                               (row['promise_id'],))
        row['guarantee'] = {k: terms[k] for k in ('amount_g', 'reviewer_ids', 'recipient_id', 'duration_seconds', 'deadline_at')}
        row['guarantee']['confirmed_by'] = [r[0] for r in confirmed]
    return row


def query(call):
    db, actor, data = call.db, call.actor, call.data
    if call.action == 'promise':
        return describe(db, visible(call, data['promise_id']), True)
    space = notices.audience(call, data.get('space_id'))
    sql = PUBLICATION + 'WHERE p.space_id IS ? AND p.promise_id<? '
    args = (space, data['before'] or (1 << 63) - 1)
    if 'issue_id' in data:
        issue = notices.visible(call, data['issue_id'])
        if issue['space_id'] != space:
            raise Problem(*MISSING)
        sql += 'AND p.promise_id IN (SELECT promise_id FROM promise_links WHERE issue_id=?) '
        args += (data['issue_id'],)
    if 'subject_promise_id' in data:
        if visible(call, data['subject_promise_id'])['space_id'] != space:
            raise Problem(*MISSING)
        sql += 'AND p.subject_promise_id=? '
        args += (data['subject_promise_id'],)
    if 'personal' in data:
        sql += {'issued': 'AND p.issuer=? ',
                'review': '''AND p.promise_id IN (SELECT promise_id FROM reviewers
                             WHERE member_id=? AND confirmation_id IS NULL) AND p.completion_id IS NULL ''',
                'beneficiary': '''AND p.subject_promise_id IN (SELECT promise_id FROM promises WHERE issuer=?)
                                  AND e.action=? '''}[data['personal']]
        args += (actor,)
        if data['personal'] == 'beneficiary':
            args += (ACTION['back-promise'],)
    if data.get('outstanding'):
        sql += 'AND p.completion_id IS NULL '
    page = call.page(db, sql + 'ORDER BY p.promise_id DESC LIMIT ?', args, cursor='promise_id')
    for row in page['items']:
        describe(db, row)
    return page


def sign(call, event, subject=None):
    data, db = call.data, call.db
    revision = clauses.signed_revision(db, data)
    space = notices.audience(call, data.get('space_id'))
    issue = data.get('issue_id')
    if issue and subject:
        raise Problem('invalid_fields', 'choose one subject')
    if issue and notices.visible(call, issue)['space_id'] != space:
        raise Problem(*MISSING)
    if subject and visible(call, subject)['space_id'] != space:
        raise Problem(*MISSING)
    form = json.dumps({k: data[k] for k in ('clause', 'fields') if k in data}, ensure_ascii=False)
    db.execute('INSERT INTO promises VALUES (?,?,?,?,?,?,?,?,NULL,NULL)',
               (event, call.actor, space, issue, subject, revision, originals.compact(db, event, data['statement']), form))
    if issue:
        db.execute('INSERT INTO promise_links VALUES (?,?)', (issue, event))
    return event, dict(promise_id=event)


def mutate(call, event):
    db, actor, action, data = call.db, call.actor, call.action, call.data
    if action == 'make-promise':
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
