"""Independent declarations. Only the signer can report delivery."""
import json

from . import originals, spaces
from .codes import ACTION
from .outages import tick
from .store import FORBIDDEN, Problem

MISSING = ('not_found', 'check the reference and its audience', 404)
CHANGED = ('state_changed', 'read the current declaration again', 409)
SIGNATURES = '''FROM promises p JOIN events e ON e.id=p.promise_id
                LEFT JOIN events c ON c.id=p.completion_id '''
# Checking authority or a subject's audience does not require loading the signed text or receipt.
STATUS = 'p.promise_id,p.issuer,p.space_id,p.completion_id,e.action,c.action closing'
PUBLICATION = '''p.promise_id,p.issuer,p.space_id,p.subject_promise_id,
                 p.statement_bytes,p.completion_id,p.delivery_bytes,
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
    confirmed = db.execute('''SELECT r.member_id,e.id event_id,e.created_at at FROM consents r
                              JOIN events e ON e.id=r.confirmation_id
                              WHERE r.promise_id=? ORDER BY e.id''', (ref,))
    result = {k: terms[k] for k in ('amount_g', 'reviewer_ids', 'recipient_id', 'duration_seconds', 'deadline_at')}
    if 'source_id' in terms:
        result['source_id'] = terms['source_id']
    result['confirmations'] = [dict(r) for r in confirmed]
    return result


def audience(call, subject):
    """A subject fixes the audience. An explicit space is always a constraint."""
    if not subject:
        return spaces.board(call, call.data.get('space_id'))
    space = visible(call, subject)['space_id']
    if 'space_id' in call.data and spaces.board(call, call.data['space_id']) != space:
        raise Problem(*MISSING)
    return space


def query(call):
    db, actor, data = call.db, call.actor, call.data
    if call.action == 'promise':
        row = visible(call, data['promise_id'], columns=PUBLICATION)
        return describe(db, row, detail=True)
    before = data['before'] or (1 << 63) - 1
    if data.get('include_spaces'):
        return page(call, MINE + ' AND p.promise_id<?', (actor, actor, before))
    space = audience(call, data.get('subject_promise_id'))
    sql = 'p.space_id IS ? AND p.promise_id<? '
    args = (space, before)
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
                 JOIN consents r ON r.promise_id=p.promise_id
                 JOIN commitments h ON h.promise_id=p.promise_id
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
    row = db.execute('''SELECT p.text_digest FROM expressions u
                        JOIN promises p ON p.promise_id=u.event_id WHERE u.root_id=?1
                        UNION ALL SELECT e.result->>'text_digest' FROM expressions u
                        JOIN events e ON e.id=u.event_id WHERE u.root_id=?1 AND e.action=?2 LIMIT 1''',
                     (originals.root(db, source), ACTION['fulfil-promise'])).fetchone()
    return row[0] if row and row[0] else originals.text_digest(db, source)


def sign(call, event, *, subject, space):
    data, db = call.data, call.db
    digest = evidence(db, data['original_id']) if 'original_id' in data else None
    # Replay the exact signed input, not just the resolved audience.
    inherited = space is not None and 'space_id' not in data
    db.execute('INSERT INTO promises VALUES (?,?,?,?,?,?,?,NULL,NULL)',
               (event, call.actor, space, subject, originals.save(db, event, data['statement']), digest, inherited))


def declare(call, event):
    subject = call.data.get('subject_promise_id')
    sign(call, event, subject=subject, space=audience(call, subject))
    return event, dict(promise_id=event)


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
    complete(call, event, row)
    receipt = dict(promise_id=ref)
    if 'original_id' in call.data:
        receipt['text_digest'] = evidence(call.db, call.data['original_id'])
    return ref, receipt
