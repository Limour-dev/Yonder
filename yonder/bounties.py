"""Parallel, deposit-free contests. Only the queue head is reviewable."""

import json

from .store import Problem, transfer

FIELDS = {
    'bounties': {'before': int}, 'bounty': {'bounty_id': 32},
    'post-bounty': {'title': 120, 'criteria': 4096, 'reward_g': int},
    'cancel-bounty': {'bounty_id': 32}, 'enter-bounty': {'bounty_id': 32, 'body': 8192},
    'reject-entry': {'bounty_id': 32, 'entry_id': 32, 'body': 1024},
    'award-bounty': {'bounty_id': 32, 'entry_id': 32},
}
BOARD = '''SELECT b.*,e.created_at,c.id closing_event_id,c.created_at closed_at,
                  CASE c.action WHEN 'award-bounty' THEN 'awarded' WHEN 'cancel-bounty' THEN 'cancelled'
                       ELSE 'open' END state,c.result closing_receipt
           FROM bounties b JOIN events e ON e.id=b.bounty_id
           LEFT JOIN events c ON c.object_id=b.bounty_id AND c.action IN ('award-bounty','cancel-bounty')'''
ENTRIES = '''SELECT i.seq,i.entry_id,i.author,i.body,e.created_at,r.id rejection_id,
                    r.result rejection_receipt
             FROM bounty_entries i JOIN events e ON e.id=i.entry_id
             LEFT JOIN events r ON r.object_id=i.entry_id AND r.action='reject-entry'
             WHERE i.bounty_id=? '''


def describe(row):
    receipt = json.loads(row.pop('closing_receipt') or '{}')
    return row | dict(winner_id=receipt.get('winner_id'), winning_entry_id=receipt.get('entry_id'))


def lookup(db, bounty):
    row = db.execute(BOARD + ' WHERE b.bounty_id=?', (bounty,)).fetchone()
    if not row:
        raise Problem('not_found', 'check bounty ID', 404)
    return describe(dict(row))


def entry(db, bounty, author=None):
    if author:
        row = db.execute(ENTRIES + 'AND i.author=?', (bounty, author)).fetchone()
    else:
        row = db.execute(ENTRIES + 'AND r.id IS NULL ORDER BY i.seq LIMIT 1', (bounty,)).fetchone()
    if row:
        result = dict(row)
        result['rejection_reason'] = json.loads(result.pop('rejection_receipt') or '{}').get('body')
        return result


def query(db, actor, action, data, page):
    if action == 'bounties':
        before = data['before']
        board = page(db, BOARD + ' WHERE (?=0 OR b.seq<?) ORDER BY b.seq DESC LIMIT ?', (before, before))
        board['items'] = [describe(row) for row in board['items']]
        return board
    bounty = data['bounty_id']
    row = lookup(db, bounty)
    if actor == row['publisher']:
        if row['state'] != 'cancelled':
            row['review'] = entry(db, bounty)  # After award the winner remains at the head.
    else:
        row['my_entry'] = entry(db, bounty, actor)
    return row


def mutate(db, actor, action, data, event):
    if action == 'post-bounty':
        reward = data['reward_g']
        db.execute('INSERT INTO bounties(bounty_id,publisher,title,criteria,reward_g) VALUES (?,?,?,?,?)',
                   (event, actor, data['title'], data['criteria'], reward))
        db.execute("INSERT INTO accounts VALUES (?,'reward',?)", ('bounty:' + event, actor))
        transfer(db, event, 'bounty_fund', event, 'wallet:' + actor, 'bounty:' + event, reward)
        return event, dict(bounty_id=event, reward_g=reward, state='open')
    bounty = data['bounty_id']
    row = lookup(db, bounty)
    if (actor == row['publisher']) == (action == 'enter-bounty'):
        raise Problem('forbidden', 'check your role in this bounty', 403)
    if row['state'] != 'open':
        raise Problem('state_changed', 'bounty closed', 409)
    if action == 'enter-bounty':
        if entry(db, bounty, actor):
            raise Problem('state_changed', 'one entry per member', 409)
        seq = db.execute('INSERT INTO bounty_entries(entry_id,bounty_id,author,body) VALUES (?,?,?,?)',
                         (event, bounty, actor, data['body'])).lastrowid
        return bounty, dict(bounty_id=bounty, entry_id=event, seq=seq)
    head = entry(db, bounty)
    reward = row['reward_g']
    if action == 'cancel-bounty':
        if head:
            raise Problem('state_changed', 'cannot cancel with pending entries', 409)
        transfer(db, event, 'bounty_refund', bounty, 'bounty:' + bounty, 'wallet:' + actor, reward)
        return bounty, dict(bounty_id=bounty, refund_g=reward, state='cancelled')
    if not head or head['entry_id'] != data['entry_id']:
        raise Problem('state_changed', 'review the first pending entry', 409)
    if action == 'reject-entry':
        return head['entry_id'], data
    winner = head['author']
    transfer(db, event, 'bounty_pay', bounty, 'bounty:' + bounty, 'wallet:' + winner, reward)
    return bounty, dict(data, winner_id=winner, reward_g=reward, state='awarded')
