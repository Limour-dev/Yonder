"""A pending send reserves its key, not a place in the recipient's history."""
from functools import partial
from io import BytesIO
import json

from . import access, mailbox, questions, social
from .parameters import STREAM_CHUNK_BYTES
from .store import Problem, uid
from .transaction import Transaction


# Scheduling is a fact of dispatch, never a field in the sender's letter.
send_scheduled = questions.with_enclosures(partial(social.send, scheduled=True))


def check_epoch(call):
    """Only a new request needs a current epoch. A retained receipt always wins."""
    data = call.data
    if 'mail_epoch' in data and data['mail_epoch'] != mailbox.epoch(call.db, call.actor):
        raise Problem('receipt_lost', 'delivery uncertain; check with the recipient before sending again', 409, recovery='denied')


def scheduled(call):
    data = call.data
    own = data.get('member_id') == call.actor
    if own != ('memory_id' in data):
        raise Problem('invalid_fields', 'use a sealed envelope only for yourself')
    if own and data.keys() & {'enclosures', 'roles'}:
        raise Problem('invalid_fields', 'self letters are sealed')
    later = bool(mailbox.CONDITIONS & data.keys())
    if 'object_ids' in data and (own or later):
        raise Problem('invalid_fields', 'objects require immediate delivery to another resident')
    if (own or later) and data.keys() & {'message_ids', 'resolve_through_id'}:
        raise Problem('invalid_fields', 'acknowledge separately')
    return later


def conditions(call):
    db, actor, data = call.db, call.actor, call.data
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
    if article and not db.execute('SELECT 1 FROM published WHERE article_id=?', (article,)).fetchone():
        raise Problem('not_found', 'choose a published article', 404)
    due = call.now + seconds * 1000 if seconds else None
    return due, sender or unless, bool(unless), article


def defer(call, event, digest):
    if 'mail_epoch' not in call.data or not scheduled(call):
        return None
    db = call.db
    if not db.mailbox:
        raise Problem('unavailable', 'a running node is required', 503)
    triggers = conditions(call)
    # Keep the wire bytes unexpressed until dispatch, separate from envelope JSON.
    # Reuse queues only the address, never a copy or an irrevocable read grant.
    payload = {k: v for k, v in call.data.items() if k not in mailbox.CONDITIONS and k != 'body'}
    size = 0
    if 'original_id' not in payload:
        body = call.data['body']
        source = BytesIO(body.encode()) if isinstance(body, str) else body
        size = source.seek(0, 2)
        source.seek(0)
        if size > db.mailbox_bytes:
            raise Problem(*mailbox.FULL)
    actor, action, key = call.receipt_scope
    result = call.origin | call.reuse_notice() | dict(event_id=event, at=call.now, queued=True)
    db.execute('INSERT INTO live.outbox VALUES (?,?,?,?,?,?,?,?,?,?,?,?,zeroblob(?))',
               (event, actor, call.credential, action, key, digest, json.dumps(result), json.dumps(payload), *triggers, size))
    if size:
        with db.blobopen('outbox', 'body', event, name='live') as blob:
            while raw := source.read(STREAM_CHUNK_BYTES):
                blob.write(raw)
            if blob.tell() != size:
                raise Problem('invalid_original', 'retry with the complete original')
    mailbox.enforce_budget(db)
    return result


def deliver(db, row, now, call_type, resolve_text):
    """Replace the queued receipt under its original key and digest, with a fresh event."""
    if row['cancel'] and row['due'] == 0:
        raise Problem('cancelled', 'mail arrived')
    credential = row['credential']
    if not db.execute('SELECT 1 FROM credentials WHERE id=? AND revoked_at IS NULL', (credential,)).fetchone():
        raise Problem('cancelled', 'credential revoked')
    guild = dict(db.execute('SELECT * FROM setting').fetchone())
    data = json.loads(row['payload'])
    call = call_type(db, row['actor'], credential, False, guild, now, 'send', data, row['request_key'])
    access.check_activity(call)
    resolve_text(call, 'body')

    def dispatch(current, event):
        if 'original_id' in data:
            result = send_scheduled(current, event)
        else:
            with db.blobopen('outbox', 'body', row['id'], name='live', readonly=True) as source:
                data['body'] = source
                result = send_scheduled(current, event)
        db.execute('DELETE FROM live.outbox WHERE id=?', (row['id'],))
        return result

    call.complete(uid(db), row['request_hash'], dispatch)


def pump(connection, now, on_commit, limit, call_type, resolve_text):
    if not connection.mailbox:
        return False
    ids = connection.execute('SELECT id FROM live.outbox WHERE due<=? ORDER BY due,id LIMIT ?',
                             (now, limit + 1)).fetchall()
    for ident, in ids[:limit]:
        db = Transaction(connection, on_commit)
        row = db.execute('''SELECT id,actor,credential,request_key,request_hash,payload,due,cancel
                            FROM live.outbox WHERE id=?''', (ident,)).fetchone()
        try:
            deliver(db, row, now, call_type, resolve_text)
        except Problem:
            # Discard all delivery effects, then retire only this intent and fence its sender.
            connection.rollback()
            db = Transaction(connection, on_commit)
            db.execute('DELETE FROM live.outbox WHERE id=?', (ident,))
            db.execute('INSERT OR REPLACE INTO live.generations VALUES (?,randomblob(32))', (row['actor'],))
        db.commit()
    return len(ids) > limit
