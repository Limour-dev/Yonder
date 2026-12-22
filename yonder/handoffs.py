"""One author, one named recipient. References never confer access."""

from . import originals
from .codes import DECISION, label
from .common import deadline_after
from .parameters import check_fields, cursor_field
from .social import attempt_peer, peer_activity, peer_queue
from .store import Problem

FIELDS = {
    'offer-handoff': {'member_id': 16, 'duration_seconds': int, 'body': originals.validate},
    'decide-handoff': {'handoff_id': 16, 'response': 8},
    'ack-handoff': {'handoff_id': 16},
    'snooze-handoff': {'handoff_id': 16, 'snooze_seconds': int},
    'handoff': {'handoff_id': 16}, 'handoffs': {'before': int},
}
MISSING = ('not_found', 'check the handoff ID', 404)
DECISIONS = {'accept': 'accepted', 'decline': 'declined', 'withdraw': 'withdrawn'}
# No authored text in receipts, lists or closed items. Retain the original decision after expiry.
HISTORY = f'''SELECT h.handoff_id,h.author_id,h.recipient_id,h.opened_at,h.expires_at,
             {label('d.decision', DECISION)} decision,d.decided_at,
             CASE WHEN d.decision=1 THEN 'declined' WHEN d.decision=2 THEN 'withdrawn'
                  WHEN h.expires_at<=? THEN 'expired' WHEN d.decision=0 THEN 'accepted' ELSE 'pending' END status
             FROM handoffs h LEFT JOIN handoff_decisions d USING(handoff_id)'''
SUMMARY = HISTORY + ' WHERE (h.author_id=? OR h.recipient_id=?)'
# Access can expire after acceptance. Only an unanswered expiry is itself an outcome.
UPDATES = f'''SELECT u.*,coalesce(u.decision,u.status) outcome FROM ({HISTORY} WHERE h.author_id=?) u
              WHERE u.status NOT IN ('pending','withdrawn') AND NOT EXISTS (
                  SELECT 1 FROM handoff_checks c WHERE c.handoff_id=u.handoff_id)'''
# Only the recipient's unanswered, live offers participate in reminders, not all readable material.
REMINDERS = f''' FROM ({HISTORY} WHERE h.recipient_id=?) i
                 LEFT JOIN (SELECT * FROM handoff_snoozes WHERE snoozed_until>?) s USING(handoff_id)
                 WHERE i.status='pending' '''
DUE = REMINDERS + 'AND s.snoozed_until IS NULL'
SNOOZED = REMINDERS + 'AND s.snoozed_until IS NOT NULL'


def validate(action, data, key):
    fields = FIELDS[action].copy()
    if action == 'offer-handoff':
        if 'attempt_id' in data:
            fields['attempt_id'] = 16
        if 'cover_bytes' in data:
            fields['cover_bytes'] = int
    elif action == 'handoff' and 'body_offset' in data:
        fields.update(body_offset=int, body_field=5)
    elif action == 'handoffs':
        for flag in ('sent', 'closed', 'updates', 'pending', 'snoozed'):
            if flag in data:
                fields[flag] = bool
                break
    cursor_field(action, data, fields)
    check_fields(data, fields)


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
        cover = data.get('cover_bytes', 0)
        total = originals.save(db, event, data['body'])
        if cover:
            # The first private byte must start a character, never finish the cover.
            originals.portion(db, event, total, cover, 4)
        db.execute('INSERT INTO handoffs VALUES (?,?,?,?,?,?,?,?)',
                   (event, actor, peer, now, expires, attempt, cover, total - cover))
        return event, dict(handoff_id=event, status='pending', expires_at=expires)

    if action == 'ack-handoff':
        ref = data['handoff_id']
        row = unchecked(db, actor, now, ref)
        if not row:
            raise Problem(*MISSING)
        db.execute('INSERT INTO handoff_checks VALUES (?)', (ref,))
        return ref, dict(handoff_id=ref, outcome=row['outcome'])

    if action == 'snooze-handoff':
        ref = data['handoff_id']
        row = db.execute('SELECT i.expires_at' + DUE + ' AND i.handoff_id=?', (now, actor, now, ref)).fetchone()
        if not row:
            raise Problem(*MISSING)
        until = deadline_after(now, data['snooze_seconds'])
        if until >= row['expires_at']:
            raise Problem('invalid_duration', 'resume before reading access expires')
        db.execute('''INSERT INTO handoff_snoozes VALUES (?,?)
                      ON CONFLICT(handoff_id) DO UPDATE SET snoozed_until=excluded.snoozed_until''', (ref, until))
        return ref, dict(handoff_id=ref, snoozed_until=until, expires_at=row['expires_at'])

    ref, response = data['handoff_id'], data['response']
    if response not in DECISIONS:
        raise Problem('invalid_fields', 'choose accept, decline or withdraw')
    item = lookup(db, actor, ref, now)
    if actor != item['author_id' if response == 'withdraw' else 'recipient_id']:
        raise Problem('forbidden', 'check your role in this handoff', 403)
    if item['status'] != 'pending':
        raise Problem('handoff_changed', 'refresh handoff; check decision and expiry', 409)
    decision = DECISIONS[response]
    db.execute('INSERT INTO handoff_decisions VALUES (?,?,?,?)', (ref, event, DECISION.index(decision), now))
    return ref, dict(handoff_id=ref, status=decision, expires_at=item['expires_at'])


def first_pending(db, actor, now):
    sql = 'SELECT i.handoff_id,i.expires_at' + DUE + ' ORDER BY i.expires_at,i.handoff_id LIMIT 1'
    return dict(db.execute(sql, (now, actor, now)).fetchone())


def pending_count(db, actor, now):
    return db.execute('SELECT count(*)' + DUE, (now, actor, now)).fetchone()[0]


def query(db, actor, action, data, now, page):
    if action == 'handoff':
        ref = data['handoff_id']
        item = lookup(db, actor, ref, now)
        if actor == item['author_id']:
            item['needs_ack'] = unchecked(db, actor, now, ref) is not None
        elif item['status'] == 'pending':
            delay = db.execute('SELECT s.snoozed_until' + SNOOZED + ' AND i.handoff_id=?',
                               (now, actor, now, ref)).fetchone()
            if delay:
                item.update(delay)
        fields = {}
        if item['status'] in ('pending', 'accepted'):
            cover, size, attempt = db.execute('SELECT cover_bytes,body_bytes,attempt_id FROM handoffs WHERE handoff_id=?',
                                              (ref,)).fetchone()
            if cover:
                fields['cover'] = (ref, 0, cover)
            if actor == item['author_id'] or item['status'] == 'accepted':
                fields['body'] = (ref, cover, cover + size)
                item['attempt_id'] = attempt
        return originals.named(db, item, 'handoff_id', data, fields)

    if data.get('updates'):
        return peer_activity(db, actor, action, data, page, queue='updates', sql=UPDATES, params=(now, actor),
                             table='handoffs', owner='author_id', missing=MISSING)
    if data.get('pending') or data.get('snoozed'):
        queue = 'snoozed' if data.get('snoozed') else 'pending'
        sql = 'SELECT i.*,s.snoozed_until' + SNOOZED if queue == 'snoozed' else 'SELECT i.*' + DUE
        return peer_activity(db, actor, action, data, page, queue=queue, sql=sql, params=(now, actor, now),
                             table='handoffs', owner='recipient_id', missing=MISSING)
    return peer_queue(db, actor, action, data, now, page, summary=SUMMARY, sender='author_id', missing=MISSING)
