"""Message history and atomic delivery to an authorized conversation."""
import json

from . import correspondence, mailbox, originals, post, references, spaces
from .parameters import page_size
from .rooms import (MESSAGES, create_room, dm_peer, find_dm, find_message, membership,
                    message, message_room, roster)
from .store import PUBLIC_ROOM, Problem
from .transaction import Source

# Sequence numbers are local to a room (or a member's inbox), not guild activity counters.
HEADERS = '''SELECT m.seq,m.message_id,m.sender,m.sent_at
             FROM letters m WHERE m.room_id=?'''


def round_state(db, room, peer):
    result = correspondence.current(db, room)
    row = db.execute('SELECT response FROM profiles WHERE member_id=?', (peer,)).fetchone()
    if row and row[0]:
        result['response'] = json.loads(row[0])
    return result


def query(call):
    db, actor, action, data, now, page = call.db, call.actor, call.action, call.data, call.now, call.page
    if data.get('mailbox') or (action == 'messages' and data.get('member_id') == actor):
        return post.page(call)
    if data.get('unread_only'):
        raise Problem('invalid_fields', 'choose mailbox')
    if action == 'records':
        return correspondence.directory(db, actor, data, page)
    return history(db, actor, action, data, now, page)


def history(db, actor, action, data, now, page):
    """Apply the same audience and anchor checks to individual and paged reads."""
    room_id = data.get('room_id', PUBLIC_ROOM)
    if target := data.get('replies_to'):
        if data.keys() & {'member_id', 'room_id', 'keyword', 'after_message_id', 'mailbox'}:
            raise Problem('invalid_fields', 'a reply follows the original room')
        room_id = message_room(db, actor, target)
        if room_id == PUBLIC_ROOM:
            raise Problem('invalid_fields', 'choose a private conversation')
        node, guild = db.execute('SELECT node_id,guild_id FROM genesis').fetchone()
        data = dict(data, room_id=room_id, keyword=f'\0{{M:{node:016x}:{guild:016x}:{target:016x}}}')
    scope = {key: data[key] for key in ('after_message_id', 'headers_only') if key in data}
    after = data.get('after_message_id')
    if 'keyword' in data or 'sender_id' in data:
        scope['filtered'] = True
    if action == 'messages' and after:
        scope['headers_only'] = True
    # Apply the same incoming-mail boundary to headers and individual reads.
    where, args = '', ()
    if after:
        # Check both membership and direction before exposing whether the anchor exists.
        original = db.execute('''SELECT m.room_id,m.seq,m.sender FROM messages m JOIN rooms r ON r.id=m.room_id
                                 JOIN participants p ON p.room_id=m.room_id AND p.member_id=?
                                 WHERE m.message_id=? AND r.kind=1 ''', (actor, after)).fetchone()
        if not original or original['sender'] == actor:
            raise Problem('not_found', 'check the ID of a DM you received', 404)
        room_id = original['room_id']
        where, args = ' AND m.seq>? AND m.sender!=?', (original['seq'], actor)
    elif 'member_id' in data:
        _, room_id = find_dm(db, actor, data['member_id'])
        if room_id is None:
            # No public fallback, membership probe or room creation on a history lookup.
            if action == 'message':
                raise Problem('not_found', 'check the message ID in this conversation', 404)
            return scope | {'room': None, 'items': [], 'next_before': None}
    elif 'room_id' not in data and (mid := data.get('message_id')):
        if item := post.lookup(db, actor, mid):
            return item
        if item := spaces.message(db, actor, data):
            return item
        room_id = message_room(db, actor, mid)
    if action == 'message':
        if room_id != PUBLIC_ROOM:
            membership(db, actor, room_id)
        item = find_message(db, room_id, data['message_id'], now, where=where, args=args, details=True)
        return scope | {'room_id': room_id, 'public': room_id == PUBLIC_ROOM} | originals.message_detail(db, item, data)
    room = history_room(db, actor, room_id, now)
    headers = scope.get('headers_only')
    preview = data.get('preview') and not headers
    sql, params = (HEADERS, [room_id]) if headers else (MESSAGES, [now, room_id])
    if where:
        sql += where
        params.extend(args)
    if 'sender_id' in data:
        sql += ' AND m.sender=?'
        params.append(data['sender_id'])
    if before := data.get('before'):
        sql += ' AND m.seq<?'
        params.append(before)
    sql += ' ORDER BY m.seq DESC'
    if keyword := data.get('keyword'):
        result = search(db, db.execute(sql, params), keyword, page_size(data), headers, preview)
    else:
        result = page(db, sql + ' LIMIT ?', params)
        result['items'] = [message(db, item) for item in result['items']]
    if not headers and not (keyword and preview):
        originals.fill(db, result['items'], preview=preview)
    return scope | {'room': room} | result


def history_room(db, actor, room_id, now):
    room = {'kind': 'public'}
    if room_id != PUBLIC_ROOM:
        room = membership(db, actor, room_id, count_unread=True)
        room['members'] = roster(db, room_id, now)
    return room


def search(db, rows, keyword, limit, headers, preview):
    def match(row):
        mid = row['message_id']
        if preview:
            hit = originals.find(db, mid, keyword, excerpt='body', with_offset=True)
            if hit:
                item = message(db, row)
                del item['body_bytes']
                return item | hit
        elif (position := originals.find(db, mid, keyword)) >= 0:
            item = message(db, row)
            if not headers:
                item['match_offset'] = position
            return item

    return originals.matching_page(rows, match, limit=limit)


def receipt_view(call, result):
    if 'record_id' in result or call.action in ('resolve-chat', 'read-chat', 'withdraw-message'):
        result.update(mailbox.lifetime(call.db, result['event_id']))
    if 'resolution_id' in result:
        room = result['room_id']
        membership(call.db, call.actor, room)
        correspondence.round_view(call.db, room, result)


def audience(db, actor, data):
    """Resolve the conversation once, before marking, storing or notifying."""
    if 'member_id' in data:
        peer = data['member_id']
        return membership(db, actor, create_room(db, actor, [peer])), peer
    if data.get('public'):
        return dict(room_id=PUBLIC_ROOM, kind='public'), None
    room_id = data['room_id']
    room = membership(db, actor, room_id)
    if room['kind'] != 'dm':
        return room, None
    return room, dm_peer(db, room_id, actor)


def check_pending(call):
    """Validate a queued letter against today's audience without opening a conversation."""
    db, actor, data = call.db, call.actor, call.data
    if (peer := data.get('member_id')) == actor:
        post.frame(data['body'])
        return
    if peer is not None:
        _, room_id = find_dm(db, actor, peer)
    else:
        room, peer = audience(db, actor, data)
        room_id = room['room_id']
    check_letter(call, room_id, peer)


def check_letter(call, room_id, peer):
    if peer is not None:
        correspondence.require_open(call.db, call.actor, peer)
    temporary = references.check(call, call.data['body'], room_id)
    if call.data.get('temporary'):
        if peer is None or not call.db.mailbox:
            raise Problem('invalid_fields', 'temporary delivery requires a live private mailbox')
        return True
    return temporary


def mutate(call, event):
    db, actor, action, data, now = call.db, call.actor, call.action, call.data, call.now
    if action == 'read-chat' and 'room_id' not in data:
        ids = data['message_ids']
        if len(ids) == 1 and (marked := post.mark(call, ids[0])):
            return marked
        data = dict(data, room_id=message_room(db, actor, ids[0]))
    if action == 'send' and data.get('member_id') == actor:
        return post.deliver(call, event, data.get('notify', False))
    if action in ('resolve-chat', 'propose-record', 'approve-record', 'withdraw-record'):
        return correspondence.mutate(db, actor, action, data, event)
    if action == 'withdraw-message':
        mid = data['message_id']
        message = db.execute('SELECT room_id FROM messages WHERE message_id=? AND sender=?', (mid, actor)).fetchone()
        if not message:
            return post.mark(call, mid, remove=True)
        mailbox.withdraw(db, message['room_id'], mid)
        return mid, dict(message_id=mid, withdrawn=True)
    if action in ('block', 'unblock'):
        peer = data['member_id']
        from .rooms import reachable
        if peer == actor or not reachable(db, actor, peer):
            raise Problem('invalid_members', 'choose another member of this guild')
        if action == 'block':
            changed = db.execute('INSERT OR IGNORE INTO chat_blocks VALUES (?,?)', (actor, peer))
        else:
            changed = db.execute('DELETE FROM chat_blocks WHERE member_id=? AND sender=?', (actor, peer))
        if changed.rowcount:
            db.changed(Source.BLOCKS, actor)
        return peer, dict(member_id=peer, blocked=action == 'block')
    if action == 'group':
        room_id = create_room(db, actor, data['member_ids'], data['title'])
        return room_id, {'room_id': room_id}
    room, peer = audience(db, actor, data)
    room_id = room['room_id']
    temporary = action == 'send' and check_letter(call, room_id, peer)
    if peer is not None:
        mailbox.address(db, room_id, data, temporary=temporary)
    if 'message_ids' in data:
        if room_id == PUBLIC_ROOM:
            raise Problem('invalid_fields', 'public chat has no unread queue')
        read_seq = mailbox.acknowledge(db, actor, room, data['message_ids'])
        if action == 'read-chat':
            return room_id, {'room_id': room_id, 'read_seq': read_seq}
    through = data.get('resolve_through_id')
    if through and peer is None:
        raise Problem('invalid_fields', 'resolve_through_id requires a DM')
    if through:
        boundary = db.execute('SELECT seq FROM letters WHERE room_id=? AND message_id=?', (room_id, through)).fetchone()
        if not boundary:
            raise Problem('not_found', 'check the message ID in this conversation', 404, recovery='refresh')
    # A read cursor may outlive the last temporary envelope after a restart.
    seq, = db.execute('''SELECT max(coalesce((SELECT seq FROM messages WHERE room_id=?1 ORDER BY seq DESC LIMIT 1),0),
                                    coalesce((SELECT max(read_seq) FROM participants WHERE room_id=?1),0))+1''',
                      (room_id,)).fetchone()
    size = originals.save(db, event, data['body'])
    mailbox.store(db, room_id, seq, event, actor, size, now)
    if peer is not None:
        db.changed(Source.UNREAD, peer)
        if db.mailbox:
            db.execute('''UPDATE live.outbox SET due=0,sender=NULL,article=NULL
                          WHERE actor=? AND sender=? AND (due IS NULL OR due>?)''', (peer, actor, now))
    receipt = {'room_id': room_id, 'message_id': event, 'seq': seq}
    receipt.update(mailbox.delivery(db, now))
    if through:
        # Serialize the last letter and boundary together. Never close over intervening mail.
        if db.execute('SELECT 1 FROM letters WHERE room_id=? AND seq>? AND sender<>? LIMIT 1',
                      (room_id, boundary[0], actor)).fetchone():
            receipt['newer_mail'] = True
        else:
            _, state = correspondence.mutate(db, actor, 'resolve-chat', dict(room_id=room_id, message_id=event), event)
            receipt.update(state)
    if peer is not None:
        receipt.update(round_state(db, room_id, peer))
    if 'message_ids' in data:
        receipt['read_seq'] = read_seq
    return room_id, receipt
