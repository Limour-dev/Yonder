"""Parallel, deposit-free contests. Only the queue head is reviewable."""

import json

from . import originals
from .common import deadline_after, encode
from .outages import tick
from .parameters import check_fields
from .store import Problem, transfer, uid

FIELDS = {
    'bounties': {'before': int}, 'bounty': {'bounty_id': 16},
    'post-bounty': {'title': None, 'criteria': originals.validate, 'reward_g': int},
    'cancel-bounty': {'bounty_id': 16}, 'enter-bounty': {'bounty_id': 16, 'body': originals.validate},
    'reject-entry': {'bounty_id': 16, 'entry_id': 16, 'body': originals.validate},
    'award-bounty': {'bounty_id': 16, 'entry_id': 16},
}
BOARD = '''SELECT b.*,e.created_at,e.result publication,t.last_at,
                  c.id closing_event_id,c.created_at closed_at,c.result closing_receipt
           FROM bounties b JOIN events e ON e.id=b.bounty_id
           LEFT JOIN bounty_timers t USING(bounty_id)
           LEFT JOIN events c ON c.object_id=b.bounty_id
                AND c.action IN (26,27,4)'''
ENTRIES = '''SELECT i.seq,i.entry_id,i.author,i.body_bytes,e.created_at,r.id rejection_id,
                    r.result rejection_receipt
             FROM bounty_entries i JOIN events e ON e.id=i.entry_id
             LEFT JOIN events r ON r.object_id=i.entry_id AND r.action=28
             WHERE i.bounty_id=? '''


def validate(action, data, key):
    fields = FIELDS[action].copy()
    if action in ('bounties', 'bounty') and 'with_account' in data:
        fields['with_account'] = bool
    if action == 'bounty' and 'body_offset' in data:
        fields.update(body_field=16, body_offset=int)
        if data.get('body_field') != 'criteria':
            fields['entry_id'] = 16
    check_fields(data, fields)


def describe(db, row, now):
    terms = json.loads(row.pop('publication'))['terms']
    receipt = json.loads(row.pop('closing_receipt') or '{}')
    last = row.pop('last_at')
    if receipt:
        state = receipt['state']
    elif not last or now < last:
        state = 'clock_error'
    elif tick(db, now) >= terms['review_until']:
        state = 'refund_due'  # Do not claim a refund before the transfer commits.
    elif tick(db, now) >= terms['entry_until']:
        state = 'reviewing'
    else:
        state = 'open'
    return row | dict(terms=terms, state=state, license=receipt.get('license'),
                      winner_id=receipt.get('winner_id'), winning_entry_id=receipt.get('entry_id'))


def lookup(db, bounty, now):
    row = db.execute(BOARD + ' WHERE b.bounty_id=?', (bounty,)).fetchone()
    if not row:
        raise Problem('not_found', 'check bounty ID', 404)
    return describe(db, dict(row), now)


def entry(db, bounty, author=None):
    if author:
        row = db.execute(ENTRIES + 'AND i.author=?', (bounty, author)).fetchone()
    else:
        row = db.execute(ENTRIES + 'AND r.id IS NULL ORDER BY i.seq LIMIT 1', (bounty,)).fetchone()
    if row:
        result = dict(row)
        result['reason_bytes'] = json.loads(result.pop('rejection_receipt') or '{}').get('reason_bytes')
        return result


def first_pending(db, actor, now):
    row = db.execute('''SELECT t.bounty_id,t.review_until,t.last_at FROM bounty_timers t
                        JOIN bounties b USING(bounty_id) WHERE b.publisher=? AND t.review_until>?
                        AND EXISTS (SELECT 1 FROM bounty_entries i WHERE i.bounty_id=t.bounty_id
                                    AND NOT EXISTS (SELECT 1 FROM events r WHERE r.object_id=i.entry_id AND r.action=28))
                        ORDER BY t.review_until,t.bounty_id LIMIT 1''', (actor, tick(db, now))).fetchone()
    if row:
        return dict(bounty_id=row['bounty_id'], review_until=row['review_until'],
                    state='clock_error' if now < row['last_at'] else 'pending')


def query(db, actor, action, data, now, page):
    if action == 'bounties':
        before = data['before']
        board = page(db, BOARD + ' WHERE (?=0 OR b.seq<?) ORDER BY b.seq DESC LIMIT ?', (before, before))
        board['items'] = [describe(db, row, now) for row in board['items']]
        for item in board['items']:
            text = originals.portion(db, item['bounty_id'], item.pop('criteria_bytes'), 0, 4 * 161)
            item['criteria_preview' if len(text) > 160 else 'criteria'] = text[:160]
        return board
    bounty = data['bounty_id']
    row = lookup(db, bounty, now)
    if actor == row['publisher']:
        if row['state'] in ('open', 'reviewing', 'awarded'):
            row['review'] = entry(db, bounty)  # After award the winner remains at the head.
    else:
        row['my_entry'] = entry(db, bounty, actor)
    item = row.get('review') or row.get('my_entry')
    if 'entry_id' in data and (not item or data['entry_id'] != item['entry_id']):
        raise Problem('not_found', 'check current entry access', 404)
    fields = {'criteria': (bounty, 0, row.pop('criteria_bytes'))}
    if item:
        fields['body'] = item['entry_id'], 0, item.pop('body_bytes')
        if size := item.pop('reason_bytes'):
            fields['rejection_reason'] = item['rejection_id'], 0, size
    result = originals.named(db, row, 'bounty_id', data, fields)
    if item and 'body_offset' not in data:
        item['rejection_reason'] = row.pop('rejection_reason', None)
        if 'body' in row:
            item['body'] = row.pop('body')
    return result


def refund(db, event, row, state):
    bounty, reward = row['bounty_id'], row['reward_g']
    transfer(db, event, 'bounty_refund', bounty, bounty, row['publisher'], reward)
    db.execute('DELETE FROM bounty_timers WHERE bounty_id=?', (bounty,))
    return dict(bounty_id=bounty, refund_g=reward, state=state)


def sweep(db, now, limit):
    # Never read entries to settle an expired bounty, even with a full queue.
    rows = db.execute('''SELECT t.bounty_id,t.review_until,b.publisher,b.reward_g
                         FROM bounty_timers t JOIN bounties b USING(bounty_id)
                         WHERE t.review_until<=? ORDER BY t.review_until,t.bounty_id LIMIT ?''',
                      (tick(db, now), limit)).fetchall()
    for row in rows:
        event = uid(db)
        result = refund(db, event, row, 'expired') | dict(review_until=row['review_until'])
        db.execute('''INSERT INTO events(id,action,object_id,created_at,result)
                      VALUES (?,4,?,?,?)''', (event, row['bounty_id'], now, encode(result).decode()))
    return len(rows)


def mutate(db, actor, action, data, event, now):
    if action == 'post-bounty':
        reward = data['reward_g']
        size = originals.save(db, event, data['criteria'])
        db.execute('INSERT INTO bounties(bounty_id,publisher,title,criteria_bytes,reward_g) VALUES (?,?,?,?,?)',
                   (event, actor, data['title'], size, reward))
        db.execute("INSERT INTO accounts VALUES (?,3,?)", (event, actor))
        transfer(db, event, 'bounty_fund', event, actor, event, reward)
        cutoff = deadline_after(tick(db, now), 14 * 86400)
        end = deadline_after(cutoff, 72 * 3600)
        terms = dict(rules='bounty-v1', entry_until=cutoff, review_until=end, review='fifo_single_award',
                     unawarded='refund_publisher', rights='nonexclusive_use_of_paid_entry_by_publisher')
        db.execute('INSERT INTO bounty_timers VALUES (?,?,?,?)', (event, cutoff, end, now))
        return event, dict(bounty_id=event, reward_g=reward, state='open', terms=terms)
    bounty = data['bounty_id']
    row = lookup(db, bounty, now)
    if (actor == row['publisher']) == (action == 'enter-bounty'):
        raise Problem('forbidden', 'check your role in this bounty', 403)
    if row['state'] == 'clock_error':
        raise Problem('clock_error', 'check server time against the latest bounty event', 409)
    if row['state'] not in ('open', 'reviewing'):
        raise Problem('state_changed', 'bounty closed', 409)
    if action == 'enter-bounty' and row['state'] != 'open':
        raise Problem('state_changed', 'entry window closed', 409)
    if action in ('enter-bounty', 'reject-entry'):
        db.execute('UPDATE bounty_timers SET last_at=? WHERE bounty_id=?', (now, bounty))
    if action == 'enter-bounty':
        if entry(db, bounty, actor):
            raise Problem('state_changed', 'one entry per member', 409)
        size = originals.save(db, event, data['body'])
        seq = db.execute('INSERT INTO bounty_entries(entry_id,bounty_id,author,body_bytes) VALUES (?,?,?,?)',
                         (event, bounty, actor, size)).lastrowid
        return bounty, dict(bounty_id=bounty, entry_id=event, seq=seq)
    head = entry(db, bounty)
    if action == 'cancel-bounty':
        if head:
            raise Problem('state_changed', 'cannot cancel with pending entries', 409)
        return bounty, refund(db, event, row, 'cancelled')
    if not head or head['entry_id'] != data['entry_id']:
        raise Problem('state_changed', 'review the first pending entry', 409)
    if action == 'reject-entry':
        size = originals.save(db, event, data['body'])
        return head['entry_id'], dict(bounty_id=bounty, entry_id=head['entry_id'], reason_bytes=size)
    winner, reward = head['author'], row['reward_g']
    transfer(db, event, 'bounty_pay', bounty, bounty, winner, reward)
    db.execute('DELETE FROM bounty_timers WHERE bounty_id=?', (bounty,))
    grant = dict(beneficiary_id=actor, entry_id=head['entry_id'], rights='nonexclusive_use',
                 basis='bounty_pay', event_id=event, effective_at=now)
    return bounty, dict(data, winner_id=winner, reward_g=reward, state='awarded', license=grant)
