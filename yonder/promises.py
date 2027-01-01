"""Signatures outlive stays and originals. A submission is not an acceptance."""
import json

from . import originals, spaces
from .codes import ACTION
from .outages import tick
from .store import FORBIDDEN, Problem

MISSING = ('not_found', 'check the reference and its audience', 404)
CHANGED = ('state_changed', 'read the current declaration again', 409)
SIGNATURES = '''FROM promises p JOIN events e ON e.id=p.promise_id
                LEFT JOIN events c ON c.id=p.completion_id '''
STATUS = 'p.promise_id,p.issuer,p.space_id,p.completion_id,e.action,c.action closing'
PUBLICATION = STATUS + ''',p.subject_promise_id,p.statement_bytes,
                 e.created_at issued_at,e.result,c.created_at completed_at'''
OUTCOME = {None: None, ACTION['fulfil-promise']: 'fulfilled', ACTION['withdraw-promise']: 'withdrawn',
           ACTION['confirm-delivery']: 'paid', ACTION['expire-promise']: 'refunded'}
PARTY = 'EXISTS (SELECT 1 FROM parties WHERE promise_id=p.promise_id AND member_id=?)'


def outstanding(db, actor):
    return db.execute('SELECT count(*) FROM promises WHERE issuer=? AND completion_id IS NULL', (actor,)).fetchone()[0]


def visible(call, ref, *, columns=STATUS):
    row = call.db.execute(f'SELECT {columns} {SIGNATURES} WHERE p.promise_id=?', (ref,)).fetchone()
    if not row:
        raise Problem(*MISSING)
    if row['space_id'] and not call.db.execute('SELECT 1 FROM parties WHERE promise_id=? AND member_id=?',
                                               (ref, call.actor)).fetchone():
        spaces.board(call, row['space_id'])
    return dict(row)


def describe(db, row, *, detail=False, delivery=None):
    ref = row['promise_id']
    row['statement'] = originals.Span(ref, 0, row.pop('statement_bytes'), position=None if detail else ref)
    row['outcome'] = OUTCOME[row.pop('closing')]
    receipt = row.pop('result')
    if row.pop('action') == ACTION['back-promise']:
        if row['outcome'] == 'withdrawn':
            row['outcome'] = 'refunded'
        row['guarantee'] = guarantee(db, ref, receipt)
    if detail:
        version = db.execute('''SELECT delivery_id,delivery_bytes FROM submissions WHERE promise_id=?
            AND (? IS NULL OR delivery_id=?) ORDER BY delivery_id DESC LIMIT 1''', (ref, delivery, delivery)).fetchone()
        if version:
            row['delivery_id'] = version[0]
            row['delivery'] = originals.Span(version[0], 0, version[1])
        elif delivery:
            raise Problem(*MISSING)
    if (pending := row.pop('review_delivery', None)) is not None:
        row['delivery_id'] = pending
    return row


def guarantee(db, ref, receipt):
    terms = json.loads(receipt)
    confirmed = db.execute('''SELECT r.member_id,r.delivery_id,e.id event_id,e.created_at at FROM approvals r
                              JOIN events e ON e.id=r.confirmation_id
                              WHERE r.promise_id=? ORDER BY e.id''', (ref,))
    result = {k: terms[k] for k in ('amount_g', 'reviewer_ids', 'recipient_id', 'duration_seconds', 'deadline_at')}
    result['required'] = terms.get('required', len(terms['reviewer_ids']))
    if 'source_id' in terms:
        result['source_id'] = terms['source_id']
    result['confirmations'] = [dict(r) for r in confirmed]
    return result


def audience(call, subject):
    # A right to read one signature does not authorize publishing to its board.
    if not subject:
        return spaces.board(call, call.data.get('space_id'))
    space = visible(call, subject)['space_id']
    if 'space_id' in call.data and call.data['space_id'] != space:
        raise Problem(*MISSING)
    return spaces.board(call, space)


def query(call):
    db, actor, data = call.db, call.actor, call.data
    before = data['before'] or (1 << 63) - 1
    if call.action == 'promise':
        row = visible(call, data['promise_id'], columns=PUBLICATION)
        return describe(db, row, detail=True, delivery=data.get('delivery_id'))
    if call.action == 'promise-deliveries':
        ref = data['promise_id']
        visible(call, ref)
        return call.page(db, '''SELECT delivery_id,created_at at,delivery_bytes FROM submissions
            JOIN events ON id=delivery_id WHERE promise_id=? AND delivery_id<? ORDER BY delivery_id DESC LIMIT ?''',
                         (ref, before), cursor='delivery_id')
    personal = data.get('personal')
    sql, args = 'p.promise_id<? ', (before,)
    if 'subject_promise_id' in data:
        subject = data['subject_promise_id']
        space = visible(call, subject)['space_id']
        if data.get('space_id', space) != space:
            raise Problem(*MISSING)
        sql += f'AND p.subject_promise_id=? AND (p.space_id IS NULL OR p.space_id IN (SELECT space_id FROM space_members WHERE member_id=?) OR {PARTY}) '
        args += (subject, actor, actor)
    elif 'space_id' in data or not personal:
        space = data.get('space_id')
        if not personal:
            spaces.board(call, space)
        sql += 'AND p.space_id IS ? '
        args += (space,)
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
    select = f'''SELECT {PUBLICATION}, (SELECT max(d.delivery_id) FROM submissions d WHERE d.promise_id=h.work_id
                AND NOT EXISTS (SELECT 1 FROM approvals a WHERE a.promise_id=p.promise_id AND
                    a.delivery_id=d.delivery_id AND a.member_id=r.member_id)) review_delivery
                {SIGNATURES} JOIN consents r ON r.promise_id=p.promise_id
                JOIN commitments h ON h.promise_id=p.promise_id'''
    where += '''AND r.member_id=? AND h.deadline_at>? AND (review_delivery IS NOT NULL OR
                NOT EXISTS (SELECT 1 FROM submissions WHERE promise_id=h.work_id))'''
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
    inherited = space is not None and 'space_id' not in data
    db.execute('INSERT INTO promises VALUES (?,?,?,?,?,?,?,NULL)',
               (event, call.actor, space, subject, originals.save(db, event, data['statement']), digest, inherited))


def mutate(call, event):
    db, data = call.db, call.data
    if call.action == 'make-promise':
        subject = data.get('subject_promise_id')
        sign(call, event, subject=subject, space=audience(call, subject))
        return event, dict(promise_id=event)
    ref = data['promise_id']
    row = visible(call, ref)
    if row['issuer'] != call.actor:
        raise Problem(*FORBIDDEN)
    if row['action'] != ACTION['make-promise'] or row['closing'] == ACTION['withdraw-promise']:
        raise Problem(*CHANGED)
    receipt = dict(promise_id=ref)
    if call.action == 'fulfil-promise':
        db.execute('INSERT INTO submissions VALUES (?,?,?)', (event, ref, originals.save(db, event, data['body'])))
        if 'original_id' in data:
            receipt['text_digest'] = evidence(db, data['original_id'])
        if data.get('partial'):
            receipt['partial'] = data['partial']
        if data.get('partial') or row['completion_id']:
            return ref, receipt
    else:
        if row['completion_id']:
            raise Problem(*CHANGED)
    db.execute('UPDATE promises SET completion_id=? WHERE promise_id=?', (event, ref))
    return ref, receipt
