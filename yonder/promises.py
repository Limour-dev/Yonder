"""A signature survives removal from the board. Only the signer can report delivery."""
import json

from . import clauses, notices, originals, spaces
from .codes import ACTION
from .notices import CHANGED, MISSING
from .outages import tick
from .store import FORBIDDEN, Problem

SIGNATURES = '''FROM promises p JOIN events e ON e.id=p.promise_id
                LEFT JOIN events c ON c.id=p.completion_id '''
# Checking authority or a subject's audience does not require loading the signed text or receipt.
STATUS = 'p.promise_id,p.issuer,p.space_id,p.completion_id,e.action,c.action closing'
PUBLICATION = '''p.promise_id,p.issuer,p.space_id,p.subject_issue_id,p.subject_promise_id,
                 p.clause_revision_id,p.statement_bytes,p.completion_id,p.delivery_bytes,
                 e.created_at issued_at,e.action,e.result,c.action closing,c.created_at completed_at'''
OUTCOME = {None: None, ACTION['fulfil-promise']: 'fulfilled', ACTION['withdraw-promise']: 'withdrawn',
           ACTION['confirm-delivery']: 'paid', ACTION['expire-promise']: 'refunded'}
# The personal count and its drill-down must use exactly the same audience.
MINE = '''p.issuer=? AND (p.space_id IS NULL OR p.space_id IN
          (SELECT space_id FROM space_members WHERE member_id=?))'''


def outstanding(db, actor):
    return db.execute(f'SELECT count(*) FROM promises p WHERE {MINE} AND p.completion_id IS NULL',
                      (actor, actor)).fetchone()[0]


def visible(call, ref, *, columns=STATUS):
    row = call.db.execute(f'SELECT {columns} {SIGNATURES} WHERE p.promise_id=?', (ref,)).fetchone()
    if not row:
        raise Problem(*MISSING)
    spaces.board(call, row['space_id'])
    return dict(row)


def describe(db, row, *, detail=False):
    ref = row['promise_id']
    row['statement'] = originals.Span(ref, 0, row.pop('statement_bytes'), position=None if detail else ref)
    row['outcome'] = OUTCOME[row.pop('closing')]
    size = row.pop('delivery_bytes')
    if detail and size is not None:
        row['delivery'] = originals.Span(row['completion_id'], 0, size)
    receipt = row.pop('result')
    if row.pop('action') == ACTION['back-promise']:
        row['guarantee'] = guarantee(db, row['promise_id'], receipt)
    if (delivery := row.pop('review_delivery', None)) is not None:
        row['delivery_id'] = delivery
    return row


def guarantee(db, ref, receipt):
    """Terms survive settlement in the signed receipt; approvals accumulate separately."""
    terms = json.loads(receipt)
    confirmed = db.execute('''SELECT r.member_id,e.id event_id,e.created_at at FROM reviewers r
                              JOIN events e ON e.id=r.confirmation_id
                              WHERE r.promise_id=? ORDER BY e.id''', (ref,))
    result = {k: terms[k] for k in ('amount_g', 'reviewer_ids', 'recipient_id', 'duration_seconds', 'deadline_at')}
    if 'seal_id' in terms:
        result['seal_id'] = terms['seal_id']
    result['confirmations'] = [dict(r) for r in confirmed]
    return result


def board(call, subject):
    """Subjects fix the audience. An explicit space is always a constraint."""
    data = call.data
    boards = set()
    if 'issue_id' in data:
        boards.add(notices.visible(call, data['issue_id'])['space_id'])
    if subject:
        boards.add(visible(call, subject)['space_id'])
    if 'space_id' in data:
        boards.add(spaces.board(call, data['space_id']))
    if len(boards) > 1:
        raise Problem(*MISSING)
    return next(iter(boards), None)


def query(call):
    db, actor, data = call.db, call.actor, call.data
    if call.action == 'promise':
        row = visible(call, data['promise_id'], columns=PUBLICATION)
        return describe(db, row, detail=True)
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
        return invitations(call, sql, args)
    return page(call, sql, args)


def invitations(call, where, args):
    # Withdrawal ends the invitation, not the hold. Invitations can precede delivery.
    select = f'''SELECT {PUBLICATION}, CASE WHEN w.space_id IS NULL THEN w.completion_id END review_delivery
                 {SIGNATURES}
                 JOIN reviewers r ON r.promise_id=p.promise_id
                 JOIN reservations h ON h.promise_id=p.promise_id
                 JOIN promises w ON w.promise_id=h.work_id'''
    where += '''AND r.member_id=? AND r.confirmation_id IS NULL AND h.deadline_at>?
                AND (w.completion_id IS NULL OR w.delivery_bytes IS NOT NULL)'''
    return page(call, where, (*args, call.actor, tick(call.db, call.now)), select=select)


def page(call, where, args, *, select=f'SELECT {PUBLICATION} {SIGNATURES}'):
    if call.data.get('outstanding'):
        where += ' AND p.completion_id IS NULL'
    sql = f'{select} WHERE {where} ORDER BY p.promise_id DESC LIMIT ?'
    result = call.page(call.db, sql, args, cursor='promise_id')
    for row in result['items']:
        describe(call.db, row)
    return result


def evidence(db, source):
    """The same wire bytes need hashing only once. Audit independently re-reads them."""
    row = db.execute('''SELECT p.form_input->>'text_digest' FROM original_uses u
                        JOIN promises p ON p.promise_id=u.event_id WHERE u.root_id=?1
                        UNION ALL SELECT e.result->>'text_digest' FROM original_uses u
                        JOIN events e ON e.id=u.event_id WHERE u.root_id=?1 AND e.action=?2 LIMIT 1''',
                     (originals.root(db, source), ACTION['fulfil-promise'])).fetchone()
    return row[0] if row else originals.text_digest(db, source)


def sign(call, event, *, subject, space, revision):
    """Keep the signed words and form inputs, independent of later edits and display links."""
    data, db = call.data, call.db
    form = {k: data[k] for k in ('clause', 'fields') if k in data}
    if 'original_id' in data:
        form['original_id'] = data['original_id']
        form['text_digest'] = evidence(db, data['original_id'])
    if space is not None and 'space_id' not in data:
        form['inherited_space'] = True  # Replay the exact signed input, not the resolved scope.
    db.execute('INSERT INTO promises VALUES (?,?,?,?,?,?,?,?,NULL,NULL)',
               (event, call.actor, space, data.get('issue_id'), subject, revision,
                originals.save(db, event, data['statement']), json.dumps(form, ensure_ascii=False)))


def declare(call, event):
    data = call.data
    revision = clauses.signed_revision(call.db, data)
    issue, subject = data.get('issue_id'), data.get('subject_promise_id')
    if issue and subject:
        raise Problem('invalid_fields', 'choose one subject')
    sign(call, event, subject=subject, space=board(call, subject), revision=revision)
    if issue:
        call.db.execute('INSERT INTO promise_links VALUES (?,?)', (issue, event))
    return event, dict(promise_id=event)


LINKS = {
    'attach-promise': 'INSERT OR IGNORE INTO promise_links VALUES (?,?)',
    'detach-promise': 'DELETE FROM promise_links WHERE issue_id=? AND promise_id=?',
}


def change_link(call, row):
    """The signer can change where a signature is displayed even after it closes."""
    issue = call.data['issue_id']
    if notices.visible(call, issue)['space_id'] != row['space_id']:
        raise Problem(*MISSING)
    if not call.db.execute(LINKS[call.action], (issue, row['promise_id'])).rowcount:
        raise Problem(*CHANGED)


def complete(call, event, row):
    """Only settlement can close a guarantee. A personal declaration ends once, with or without delivery."""
    if row['completion_id'] is not None or row['action'] == ACTION['back-promise']:
        raise Problem(*CHANGED)
    size = originals.save(call.db, event, call.data['body']) if call.action == 'fulfil-promise' else None
    call.db.execute('UPDATE promises SET completion_id=?,delivery_bytes=? WHERE promise_id=?',
                    (event, size, row['promise_id']))


def mutate(call, event):
    if call.action == 'make-promise':
        return declare(call, event)
    ref = call.data['promise_id']
    row = visible(call, ref)
    if row['issuer'] != call.actor:
        raise Problem(*FORBIDDEN)
    if call.action in LINKS:
        change_link(call, row)
    else:
        complete(call, event, row)
    receipt = dict(promise_id=ref)
    if 'original_id' in call.data:
        receipt['text_digest'] = evidence(call.db, call.data['original_id'])
    return ref, receipt
