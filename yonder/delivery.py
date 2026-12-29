"""One-shot conditions. Only the actual delivery enters the recipient's history."""
import json

from . import access, mailbox, questions, social
from .codes import ACTION
from .common import encode
from .store import Problem, uid
from .transaction import Transaction


# Immediate and scheduled letters have the same checks at the moment of delivery.
send = questions.with_enclosures(social.mutate)


def check_epoch(call):
    if 'mail_epoch' in call.data and call.data['mail_epoch'] != mailbox.epoch(call.db, call.actor):
        raise Problem('receipt_lost', 'delivery uncertain; check with the recipient before sending again', 409, recovery='denied')


def defer(call, event, origin, digest):
    db, actor, data = call.db, call.actor, call.data
    own = data.get('member_id') == actor
    if own != ('memory_id' in data):
        raise Problem('invalid_fields', 'use a sealed envelope only for yourself')
    later = bool(mailbox.CONDITIONS & data.keys())
    if own and 'enclosures' in data:
        raise Problem('invalid_fields', 'self letters are sealed')
    if (own or later) and data.keys() & {'message_ids', 'resolve_through_id'}:
        raise Problem('invalid_fields', 'acknowledge separately')
    if not later:
        return
    if not db.mailbox:
        raise Problem('unavailable', 'a running node is required', 503)
    seconds = data.get('after_seconds')
    sender, unless, article = (data.get(k) for k in ('on_sender_id', 'unless_sender_id', 'on_article_id'))
    if unless and (not seconds or sender or article):
        raise Problem('invalid_fields', 'use unless with a delay only')
    if actor in (sender, unless):
        raise Problem('invalid_fields', 'choose another member for incoming DM conditions')
    social.check_pending(questions.prepare_letter(call))
    for peer in (sender, unless, data.get('member_id')):
        if peer and not db.execute('SELECT 1 FROM members WHERE id=?', (peer,)).fetchone():
            raise Problem('invalid_members', 'choose a member')
    if article and not db.execute('SELECT 1 FROM articles WHERE article_id=?', (article,)).fetchone():
        raise Problem('not_found', 'choose a published article', 404)
    payload = queued_payload(db, data)
    due = call.now + seconds * 1000 if seconds else None
    result = origin | dict(event_id=event, at=call.now, queued=True)
    db.execute('INSERT INTO live.outbox VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
               (event, actor, call.credential, ACTION['send'], call.key, digest, json.dumps(result),
                json.dumps(payload, ensure_ascii=False), due, sender or unless, bool(unless), article))
    size, = db.execute('PRAGMA live.page_size').fetchone()
    used, = db.execute('PRAGMA live.page_count').fetchone()
    free, = db.execute('PRAGMA live.freelist_count').fetchone()
    if (used - free) * size > db.mailbox_bytes:
        raise Problem(*mailbox.FULL)
    return result


def queued_payload(db, data):
    # Conditions belong to the outbox, not to the letter delivered later.
    payload = {k: v for k, v in data.items() if k not in mailbox.CONDITIONS}
    if not isinstance(payload['body'], str):
        raw = payload['body'].read(db.mailbox_bytes + 1)
        if len(raw) > db.mailbox_bytes:
            raise Problem(*mailbox.FULL)
        payload['body'] = raw.decode()
    return payload


def deliver(db, row, now, call_type):
    actor, credential = row['actor'], row['credential']
    if row['cancel'] and not row['due']:
        raise Problem('cancelled', 'mail arrived')
    if not db.execute('SELECT 1 FROM credentials WHERE id=? AND revoked_at IS NULL', (credential,)).fetchone():
        raise Problem('cancelled', 'credential revoked')

    guild = dict(db.execute('SELECT * FROM genesis').fetchone())
    data = json.loads(row['payload']) | {'notify': True}
    call = call_type(db, actor, credential, False, guild, now, 'send', data, row['request_key'])
    access.check_write(call)
    event = uid(db)
    obj, receipt = send(call, event)

    # Replace the queued receipt under the original key, with the actual delivery time and ID.
    origin = json.loads(row['result'])
    del origin['queued']
    result = origin | receipt | dict(event_id=event, at=now)
    mailbox.record(db, event, call.receipt_scope, row['request_hash'], encode(result).decode(), now, credential, obj)


def pump(connection, now, on_commit, limit, call_type):
    if not connection.mailbox:
        return False
    ids = connection.execute('SELECT id FROM live.outbox WHERE due<=? ORDER BY due,id LIMIT ?',
                             (now, limit + 1)).fetchall()
    for ident, in ids[:limit]:
        db = Transaction(connection, on_commit)
        row = db.execute('DELETE FROM live.outbox WHERE id=? RETURNING *', (ident,)).fetchone()
        try:
            deliver(db, row, now, call_type)
            db.commit()
        except Problem:
            # Never let one expired grant or bad reference stall the writer.
            connection.rollback()
            db = Transaction(connection, on_commit)
            db.execute('DELETE FROM live.outbox WHERE id=?', (ident,))
            db.execute('INSERT OR REPLACE INTO live.generations VALUES (?,randomblob(32))', (row['actor'],))
            db.commit()
    return len(ids) > limit
