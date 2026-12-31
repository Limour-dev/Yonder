"""Message history and atomic delivery to an authorized conversation."""
import json

from . import correspondence, mailbox, originals, post, profiles, references, spaces, statements
from .common import deadline_after
from .parameters import page_size
from .rooms import (MESSAGES, create_room, dm_peer, find_dm, find_message, membership,
                    message, message_room, reachable, roster)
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
    if call.action == 'records':
        return correspondence.directory(call.db, call.actor, call.data, call.page)
    if call.action == 'message':
        return read_message(call)
    if call.action == 'message-context':
        return message_context(call)
    if call.data.get('mailbox') or call.data.get('member_id') == call.actor:
        return post.page(call)
    if call.data.get('unread_only'):
        raise Problem('invalid_fields', 'choose mailbox')
    return history(call)


def incoming_after(db, actor, anchor):
    """Both the anchor and every result must be incoming mail in the same DM."""
    original = db.execute('''SELECT m.room_id,m.seq,m.sender FROM messages m JOIN rooms r ON r.id=m.room_id
                             JOIN participants p ON p.room_id=m.room_id AND p.member_id=?
                             WHERE m.message_id=? AND r.kind=1''', (actor, anchor)).fetchone()
    if not original or original['sender'] == actor:
        raise Problem('not_found', 'check the ID of a DM you received', 404)
    return original['room_id'], ' AND m.seq>? AND m.sender!=?', (original['seq'], actor)


def read_message(call):
    db, actor, data = call.db, call.actor, call.data
    mid = data['message_id']
    scope, where, args = {}, '', ()
    if after := data.get('after_message_id'):
        room_id, where, args = incoming_after(db, actor, after)
        scope['after_message_id'] = after
    elif 'room_id' in data:
        room_id = data['room_id']
    else:
        # Only an unscoped lookup may follow a letter outside a conversation.
        if item := post.lookup(db, actor, mid):
            return item
        if item := spaces.message(db, actor, data):
            return item
        room_id = message_room(db, actor, mid)
    place = conversation(db, actor, room_id)
    item = find_message(db, room_id, mid, call.now, where=where, args=args)
    return scope | place | {'public': room_id == PUBLIC_ROOM} | originals.message_detail(db, item, data)


def conversation(db, actor, room_id):
    kind = 'public' if room_id == PUBLIC_ROOM else membership(db, actor, room_id)['kind']
    return dict(room_id=room_id, room_kind=kind)


def message_context(call):
    """Only a readable original can anchor a window. Never pivot on a retired envelope."""
    db, actor, mid = call.db, call.actor, call.data['message_id']
    direction = call.data.get('direction', 'around')
    if window := spaces.message_context(db, actor, mid, direction):
        return window
    room_id = message_room(db, actor, mid)
    place = conversation(db, actor, room_id)
    anchor = find_message(db, room_id, mid, call.now)

    def adjacent(earlier, limit):
        seek = ' AND m.seq<? ORDER BY m.seq DESC' if earlier else ' AND m.seq>? ORDER BY m.seq'
        rows = db.execute(MESSAGES + seek + ' LIMIT ?', (call.now, room_id, anchor['seq'], limit))
        return [message(db, row) for row in rows]

    return place | originals.message_window(db, anchor, direction, adjacent)


def replies(call, target):
    if call.data.keys() & {'member_id', 'room_id', 'keyword', 'after_message_id', 'mailbox'}:
        raise Problem('invalid_fields', 'a reply follows the original room')
    room_id = message_room(call.db, call.actor, target)
    if room_id == PUBLIC_ROOM:
        raise Problem('invalid_fields', 'choose a private conversation')
    node, guild = call.guild['node_id'], call.guild['guild_id']
    return dict(call.data, room_id=room_id, keyword=f'\0{{M:{node:016x}:{guild:016x}:{target:016x}}}')


def history(call):
    db, actor, data = call.db, call.actor, call.data
    if target := data.get('replies_to'):
        data = replies(call, target)
    scope = {key: data[key] for key in ('after_message_id', 'headers_only') if key in data}
    if 'keyword' in data or 'sender_id' in data:
        scope['filtered'] = True
    where, args = '', ()
    if after := data.get('after_message_id'):
        room_id, where, args = incoming_after(db, actor, after)
        scope['headers_only'] = True
    elif 'member_id' in data:
        _, room_id = find_dm(db, actor, data['member_id'])
        if room_id is None:
            # No public fallback, membership probe or room creation on a history lookup.
            return scope | {'room': None, 'items': [], 'next_before': None}
    else:
        room_id = data.get('room_id', PUBLIC_ROOM)

    room = history_room(db, actor, room_id, call.now)
    headers = scope.get('headers_only')
    preview = data.get('preview') and not headers
    sql, params = (HEADERS, [room_id]) if headers else (MESSAGES, [call.now, room_id])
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
        result = call.page(db, sql + ' LIMIT ?', params)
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
    if 'record_id' in result or call.action in ('resolve-chat', 'read-chat'):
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
    if 'invite_responses_seconds' in call.data and peer is not None:
        raise Problem('invalid_fields', 'invite independent responses in a fixed group or space')
    if peer is not None:
        correspondence.require_open(call.db, call.actor, peer)
    temporary = references.check(call, call.data['body'], room_id)
    if call.data.get('temporary'):
        if peer is None or not call.db.mailbox:
            raise Problem('invalid_fields', 'temporary delivery requires a live private mailbox')
        return True
    return temporary


def send_to_room(call, event):
    db, actor, data = call.db, call.actor, call.data
    room, peer = audience(db, actor, data)
    room_id = room['room_id']
    temporary = check_letter(call, room_id, peer)
    if peer is not None:
        mailbox.address(db, room_id, data, temporary=temporary)
    if 'object_ids' in data:
        if peer is None or db.schema != 'main':
            raise Problem('invalid_fields', 'objects require a persistent direct message')
        if not db.execute('SELECT 1 FROM members WHERE id=?', (peer,)).fetchone():
            raise Problem('invalid_recipient', 'choose another resident')

    # A reply can mark selected letters read and close the round in the same transaction.
    read_seq = acknowledge(call, room) if 'message_ids' in data else None
    boundary = reviewed_through(db, room_id, peer, data.get('resolve_through_id'))
    seq = append_letter(call, room_id, event)
    if peer is not None:
        mailbox.arrived(db, peer, actor, call.now)

    receipt = dict(room_id=room_id, message_id=event, seq=seq)
    if 'object_ids' in data:
        mailbox.enclose(db, event, actor, data)
        receipt['object_ids'] = data['object_ids']
    receipt.update(mailbox.delivery(db, call.now))
    if boundary is not None:
        receipt.update(close_round(call, room_id, boundary, event))
    if peer is not None:
        receipt.update(round_state(db, room_id, peer))
    if read_seq is not None:
        receipt['read_seq'] = read_seq
    return room_id, receipt


def append_letter(call, room_id, event):
    db = call.db
    # A read cursor may outlive the last temporary envelope after a restart.
    seq, = db.execute('''SELECT max(coalesce((SELECT seq FROM messages WHERE room_id=?1 ORDER BY seq DESC LIMIT 1),0),
                                    coalesce((SELECT max(read_seq) FROM participants WHERE room_id=?1),0))+1''',
                      (room_id,)).fetchone()
    size = originals.save(db, event, call.data['body'])
    mailbox.store(db, room_id, seq, event, call.actor, size, call.now)
    return seq


def reviewed_through(db, room_id, peer, through):
    if not through:
        return None
    if peer is None:
        raise Problem('invalid_fields', 'resolve_through_id requires a DM')
    boundary = db.execute('SELECT seq FROM letters WHERE room_id=? AND message_id=?', (room_id, through)).fetchone()
    if not boundary:
        raise Problem('not_found', 'check the message ID in this conversation', 404, recovery='refresh')
    return boundary[0]


def close_round(call, room_id, boundary, event):
    # Never close over intervening incoming mail, even when the reply itself succeeded.
    if call.db.execute('SELECT 1 FROM letters WHERE room_id=? AND seq>? AND sender<>? LIMIT 1',
                       (room_id, boundary, call.actor)).fetchone():
        return {'newer_mail': True}
    _, state = correspondence.mutate(call.db, call.actor, 'resolve-chat', dict(room_id=room_id, message_id=event), event)
    return state


def acknowledge(call, room):
    if room['room_id'] == PUBLIC_ROOM:
        raise Problem('invalid_fields', 'public chat has no unread queue')
    return mailbox.acknowledge(call.db, call.actor, room, call.data['message_ids'])


def read_chat(call):
    db, actor, data = call.db, call.actor, call.data
    if 'room_id' not in data:
        ids = data['message_ids']
        if len(ids) == 1 and (marked := post.mark(call, ids[0])):
            return marked
        data = dict(data, room_id=message_room(db, actor, ids[0]))
    room, peer = audience(db, actor, data)
    room_id = room['room_id']
    if peer is not None:
        mailbox.address(db, room_id, data)
    return room_id, dict(room_id=room_id, read_seq=acknowledge(call, room))


def send(call, event, *, scheduled=False):
    data = call.data
    if 'describe' in data:
        references.check(call, data['body'])
        return profiles.mutate(call, event)
    if data.get('member_id') == call.actor:
        return post.deliver(call, event, notify=scheduled)
    obj, receipt = spaces.send(call, event) if 'space_id' in data else send_to_room(call, event)
    if 'invite_responses_seconds' in data:
        receipt['respond_until'] = invite_responses(call, event)
    return obj, receipt | statements.receipt(data)


def invite_responses(call, event):
    # Delivery already verified the fixed group or the exact roster version.
    if 'space_id' in call.data:
        call.db.execute('INSERT INTO response_audience SELECT ?,member_id FROM space_members WHERE space_id=?',
                        (event, call.data['space_id']))
    else:
        call.db.execute('INSERT INTO response_audience SELECT ?,member_id FROM participants WHERE room_id=?',
                        (event, call.data['room_id']))
    return deadline_after(call.now, call.data['invite_responses_seconds'])


def mutate(call, event):
    db, actor, action, data = call.db, call.actor, call.action, call.data
    if action == 'read-chat':
        return read_chat(call)
    if action in ('resolve-chat', 'propose-record', 'approve-record', 'withdraw-record'):
        return correspondence.mutate(db, actor, action, data, event)
    if action in ('block', 'unblock'):
        peer = data['member_id']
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
