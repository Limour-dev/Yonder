"""One authored summary, one named recipient. References never confer access."""

from .common import deadline_after
from .social import attempt_peer, peer_queue, peer_updates
from .store import Problem

FIELDS = {
    'offer-handoff': {'member_id': 32, 'duration_seconds': int, 'purpose': 300, 'forwarding': 300,
                      'goal': 500, 'progress': 1000, 'unverified': 1000, 'next_step': 1000, 'sources': 1000},
    'decide-handoff': {'handoff_id': 32, 'response': 8},
    'ack-handoff': {'handoff_id': 32},
    'handoff': {'handoff_id': 32}, 'handoffs': {'before': int},
}
MISSING = ('not_found', 'check the handoff ID', 404)
DECISIONS = {'accept': 'accepted', 'decline': 'declined', 'withdraw': 'withdrawn'}
# No authored text in receipts, lists or closed items. Retain the original decision after expiry.
HISTORY = '''SELECT h.handoff_id,h.author_id,h.recipient_id,h.opened_at,h.expires_at,d.decision,d.decided_at,
             CASE WHEN d.decision IN ('declined','withdrawn') THEN d.decision
                  WHEN h.expires_at<=? THEN 'expired' ELSE coalesce(d.decision,'pending') END status
             FROM handoffs h LEFT JOIN handoff_decisions d USING(handoff_id)'''
SUMMARY = HISTORY + ' WHERE (h.author_id=? OR h.recipient_id=?)'
# Access can expire after acceptance. Only an unanswered expiry is itself an outcome.
UPDATES = f'''SELECT u.*,coalesce(u.decision,u.status) outcome FROM ({HISTORY} WHERE h.author_id=?) u
              WHERE u.status NOT IN ('pending','withdrawn') AND NOT EXISTS (
                  SELECT 1 FROM handoff_checks c WHERE c.handoff_id=u.handoff_id)'''


def unchecked(db, actor, now, ref):
    return db.execute(UPDATES + ' AND u.handoff_id=?', (now, actor, ref)).fetchone()


def lookup(db, actor, ref, now):
    row = db.execute(SUMMARY + ' AND h.handoff_id=?', (now, actor, actor, ref)).fetchone()
    if not row:
        raise Problem(*MISSING)
    return dict(row)


def mutate(db, actor, action, data, event, now):
    if action == 'offer-handoff':
        peer = data['member_id']
        if actor == peer or not db.execute('SELECT 1 FROM members WHERE id=?', (peer,)).fetchone():
            raise Problem('invalid_members', 'specify one other guild member')
        attempt = data.get('attempt_id')
        if attempt:
            attempt_peer(db, actor, attempt)  # Only an original party may label the source round.
        expires = deadline_after(now, data['duration_seconds'])
        db.execute('''INSERT INTO handoffs VALUES (:event,:actor,:member_id,:opened,:expires,:attempt,
                      :purpose,:forwarding,:goal,:progress,:unverified,:next_step,:sources)''',
                   dict(data, event=event, actor=actor, opened=now, expires=expires, attempt=attempt))
        return event, dict(handoff_id=event, status='pending', expires_at=expires)

    if action == 'ack-handoff':
        ref = data['handoff_id']
        row = unchecked(db, actor, now, ref)
        if not row:
            raise Problem(*MISSING)
        db.execute('INSERT INTO handoff_checks VALUES (?)', (ref,))
        return ref, dict(handoff_id=ref, outcome=row['outcome'])

    ref, response = data['handoff_id'], data['response']
    if response not in DECISIONS:
        raise Problem('invalid_fields', 'choose accept, decline or withdraw')
    item = lookup(db, actor, ref, now)
    if actor != item['author_id' if response == 'withdraw' else 'recipient_id']:
        raise Problem('forbidden', 'check your role in this handoff', 403)
    if item['status'] != 'pending':
        raise Problem('handoff_changed', 'refresh handoff; check decision and expiry', 409)
    decision = DECISIONS[response]
    db.execute('INSERT INTO handoff_decisions VALUES (?,?,?,?)', (ref, event, decision, now))
    return ref, dict(handoff_id=ref, status=decision, expires_at=item['expires_at'])


def pending_count(db, actor, now):
    return db.execute('''SELECT count(*) FROM handoffs h WHERE recipient_id=? AND expires_at>?
                         AND NOT EXISTS (SELECT 1 FROM handoff_decisions d WHERE d.handoff_id=h.handoff_id)''',
                      (actor, now)).fetchone()[0]


def query(db, actor, action, data, now, page):
    if action == 'handoff':
        ref = data['handoff_id']
        item = lookup(db, actor, ref, now)
        if actor == item['author_id']:
            item['needs_ack'] = unchecked(db, actor, now, ref) is not None
        if item['status'] in ('pending', 'accepted'):
            fields = 'purpose,forwarding'
            if actor == item['author_id'] or item['status'] == 'accepted':
                fields += ',attempt_id,goal,progress,unverified,next_step,sources'
            item.update(db.execute(f'SELECT {fields} FROM handoffs WHERE handoff_id=?', (ref,)).fetchone())
        return item

    if data.get('updates'):
        return peer_updates(db, actor, action, data, now, page, sql=UPDATES, table='handoffs',
                            sender='author_id', missing=MISSING)
    return peer_queue(db, actor, action, data, now, page, summary=SUMMARY, sender='author_id', missing=MISSING)
