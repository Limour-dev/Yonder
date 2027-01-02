"""Message history and atomic delivery to an authorized conversation."""

from dataclasses import replace

from . import correspondence, inlets, mailbox, originals, post, profiles, references, spaces, statements
from .common import deadline_after
from .parameters import page_size
from .rooms import (MESSAGES, PAIR, bilateral, circle, pair_address, dm_peer, find_dm, find_message, membership,
                    message, message_room, reachable, roster)
from .store import public_stream, Problem
from .transaction import Source

# Sequence numbers are local to a room (or a member's inbox), not guild activity counters.
HEADERS = '''SELECT m.seq,m.message_id,m.sender,m.sent_at
             FROM letters m WHERE m.room_id=?'''


def round_state(db, room, after):
    ref = correspondence.current(db, room).get('resolution_id')
    if ref and ref != after:
        return dict(kind='resolution', room_id=room, resolution_id=ref, position=dict(after=ref))


def query(call):
    data = call.data
    if call.action == 'messages' and 'to_right' in data:
        if data.keys() & {'room_id', 'object_id', 'member_id', 'mailbox', 'unread_only'}:
            raise Problem('invalid_fields', 'choose one audience')
        return spaces.history(call, data.get('space_id'), data)
    if (ref := data.get('room_id')) and spatial(call.db, ref):
        if data.keys() & {'member_id', 'object_id', 'space_id', 'mailbox'}:
            raise Problem('invalid_fields', 'choose one correspondence')
        call = destination(call, 'space_id', ref)
    if call.action == 'message':
        return read_message(call)
    if call.action == 'message-context':
        return message_context(call)
    if call.data.get('mailbox') or call.data.get('member_id') == call.actor:
        return post.page(call)
    if call.data.get('unread_only') and not call.data.keys() & {'room_id', 'member_id', 'space_id'}:
        return post.page(call)
    return history(call)


def incoming_after(db, actor, anchor):
    """Either side of the exchange can anchor a search for new incoming mail."""
    original = db.execute('''SELECT m.room_id,m.seq,m.sender FROM letters m JOIN streams r ON r.id=m.room_id
                             JOIN readers p ON p.room_id=m.room_id AND p.member_id=?
                             WHERE m.message_id=? AND r.kind=1''', (actor, anchor)).fetchone()
    if not original:
        raise Problem('not_found', 'check the ID of a visible DM', 404)
    return original['room_id'], ' AND m.seq>? AND m.sender!=?', (original['seq'], actor)


def read_message(call):
    db, actor, data = call.db, call.actor, call.data
    mid = data['message_id']
    if 'space_id' in data:
        if data.keys() & {'room_id', 'after_message_id'}:
            raise Problem('invalid_fields', 'choose one message scope')
        space = data['space_id']
        if actor != space:
            spaces.enter(call, 'S', space)
        if not db.execute('SELECT 1 FROM readable_space_letters WHERE reader=? AND space_id=? AND message_id=?',
                          (actor, space, mid)).fetchone():
            raise Problem('not_found', 'choose a visible space message', 404)
    scope, where, args = {}, '', ()
    if after := data.get('after_message_id'):
        room_id, where, args = incoming_after(db, actor, after)
        scope['after_message_id'] = after
        if data.get('room_id', room_id) != room_id:
            raise Problem('not_found', 'different conversation', 404)
    elif 'room_id' in data:
        room_id = data['room_id']
    else:
        # Only an unscoped lookup may follow a letter outside a conversation.
        if row := db.execute('''SELECT space_id,to_right,message_id,sender,sent_at,body_bytes
                FROM readable_right_letters WHERE reader=? AND message_id=?''', (actor, mid)).fetchone():
            return originals.message_detail(db, dict(row), data)
        if item := post.lookup(db, actor, mid):
            return item
        if row := db.execute('SELECT message_id,sender,sent_at,body_bytes FROM object_letters WHERE message_id=?', (mid,)).fetchone():
            return originals.message_detail(db, dict(row), data)
        if item := spaces.message(db, actor, data):
            return item
        if not db.execute('''SELECT 1 FROM letters JOIN readers USING(room_id)
                           WHERE message_id=? AND member_id=?''', (mid, actor)).fetchone():
            # The writer's copy and a departed reader's archive are not room passes.
            row = db.execute('''SELECT message_id,sender,sent_at,body_bytes,stream FROM deliveries WHERE message_id=?1
                AND (sender=?2 AND stream IN (SELECT id FROM audiences) OR EXISTS(SELECT 1 FROM readable_letters WHERE message_id=?1 AND reader=?2))''',
                             (mid, actor)).fetchone()
            if row:
                item = dict(row)
                ref = item.pop('stream')
                if db.execute("SELECT 1 FROM reading WHERE reader_u=? AND stream=? AND state='left' AND position>?",
                              (actor, ref, mid)).fetchone():
                    item['room_id'] = ref
                return originals.message_detail(db, item, data)
        room_id = message_room(db, actor, mid)
    place = conversation(db, actor, room_id)
    item = find_message(db, room_id, mid, where=where, args=args)
    return scope | place | {'public': False} | originals.message_detail(db, item, data)


def conversation(db, actor, room_id):
    kind = membership(db, actor, room_id)['kind']
    return dict(room_id=room_id, room_kind=kind)


def message_context(call):
    """Only a readable original can anchor a window."""
    db, actor, mid = call.db, call.actor, call.data['message_id']
    direction = call.data.get('direction', 'around')
    if window := spaces.message_context(db, actor, mid, direction):
        return window
    room_id = message_room(db, actor, mid)
    place = conversation(db, actor, room_id)
    anchor = find_message(db, room_id, mid)

    def adjacent(earlier, limit):
        seek = ' AND m.seq<? ORDER BY m.seq DESC' if earlier else ' AND m.seq>? ORDER BY m.seq'
        rows = db.execute(MESSAGES + seek + ' LIMIT ?', (room_id, anchor['seq'], limit))
        return [message(db, row) for row in rows]

    return place | originals.message_window(db, anchor, direction, adjacent)


def history(call):
    db, actor, data = call.db, call.actor, call.data
    scope = {key: data[key] for key in ('after_message_id', 'headers_only') if key in data}
    if data.keys() & {'keyword', 'sender_id', 'replies_to', 'since_ms', 'until_ms', 'unread_only'}:
        scope['filtered'] = True
    empty = scope | {'room': None, 'items': [], 'next_before': None}
    space, room_id = data.get('space_id'), data.get('room_id')
    if obj := data.get('object_id'):
        if data.keys() & {'member_id','space_id','room_id','mailbox','unread_only'}:
            raise Problem('invalid_fields', 'choose one mailbox')
        return scope | spaces.history(call, obj, data)
    if 'member_id' in data:
        peer = data['member_id']
        if not reachable(db, actor, peer):
            return empty
        dm = pair_address(db, actor, peer)
        if room_id and room_id != dm:
            return empty
        room_id = dm
    if not space and not room_id:
        if target := data.get('after_message_id') or data.get('replies_to'):
            if row := spaces.message_row(db, actor, target):
                space = row['space_id']
            else:
                room_id = message_room(db, actor, target)
        else:
            space = public_stream(db)
    if space:
        if room_id:
            raise Problem('invalid_fields', 'choose one correspondence')
        return scope | spaces.history(call, space, data)
    left = db.execute("SELECT position FROM reading WHERE reader_u=? AND stream=? AND state='left'",
                      (actor, room_id)).fetchone()
    where, args = mailbox.filters(call, 'm')
    if left:
        where += ' AND m.message_id<?'
        args.append(left[0])
    if data.get('unread_only'):
        where += ' AND EXISTS(SELECT 1 FROM unread_mail u WHERE u.member_id=? AND u.message_id=m.message_id)'
        args.append(actor)
    if 'after_message_id' in data:
        where += ' AND m.sender<>?'
        args.append(actor)

    room = dict(room_id=room_id, kind='group', left=True, can_send=False) if left else history_room(call, room_id)
    headers = scope.get('headers_only')
    preview = data.get('preview') and not headers
    sql, params = (HEADERS if headers else MESSAGES), [room_id]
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


def history_room(call, room_id):
    db, actor = call.db, call.actor
    room = membership(db, actor, room_id, count_unread=True)
    room['members'] = roster(db, room_id)
    if room['kind'] == 'dm':
        room['can_send'] = not correspondence.blocked(db, actor, dm_peer(db, room_id, actor))
    elif room.get('inlet_id'):
        room['requires_review'] = not direct_inlet(room)
        room['can_send'] = (room['current'] and not inlets.paused(call, room_id) and
                            (room['sender_policy'] != 'owner' or room['owner_id'] == actor))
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
    if 'message_id' in result and 'space_id' in result and 'to_right' not in result:
        result['room_id'] = result['space_id']
    if 'resolution_id' in result:
        room = result['room_id']
        membership(call.db, call.actor, room)
        correspondence.round_view(call.db, room, result)


def spatial(db, ref):
    return db.execute('SELECT 1 FROM spaces WHERE space_id=?', (ref,)).fetchone() is not None


def destination(call, field, value):
    data = call.data.copy()
    del data['room_id']
    data[field] = value
    return replace(call, data=data)


def addressed(call):
    """Resolve aliases before any delivery decisions, including bare custody moves."""
    ref = call.data.get('room_id')
    if ref is None:
        return call
    if ref >= PAIR:
        return destination(call, 'member_id', dm_peer(call.db, ref, call.actor))
    if spatial(call.db, ref):
        if call.data.keys() & {'resolve_through_id', 'message_ids'}:
            raise Problem('invalid_fields', 'space history has no mail acknowledgements')
        return destination(call, 'space_id', ref)
    return call


def direct_inlet(room):
    return (room['current'] and room['history_policy'] == 'fixed' and
            room['sender_policy'] == 'reader' and room['notification_policy'] == 'readers')


def audience(db, actor, data, event):
    if 'member_id' in data:
        peer = data['member_id']
        return membership(db, actor, bilateral(db, actor, peer, event)), peer
    if 'member_ids' in data:
        ref = circle(db, actor, data['member_ids'], event)
    else:
        ref = data['room_id']
    room = membership(db, actor, ref)
    if room.get('inlet_id') and not direct_inlet(room):
        raise Problem(*inlets.CHANGED)
    return room, None


def check_pending(call):
    """Validate a queued letter against today's audience without opening a conversation."""
    db, actor, data = call.db, call.actor, call.data
    if (peer := data.get('member_id')) == actor:
        post.frame(data['body'])
        return
    if 'object_id' in data:
        return references.check(call, data['body'])
    if data.get('public'):
        return references.check(call, data['body'], space=spaces.enter(call, 'S', public_stream(db)))
    if 'space_id' in data:
        if 'to_right' in data:
            return check_right_letter(call)
        place = spaces.enter(call, 'S', data['space_id'])
        return references.check(call, data['body'], space=place)
    if 'inlet_id' in data:
        room = inlets.accept(call)
        return references.check(call, data['body'], room['room_id'] if room['can_read'] else None)
    if peer is not None:
        _, room_id = find_dm(db, actor, peer)
    elif 'member_ids' in data:
        room_id = circle(db, actor, data['member_ids'])
    else:
        room, peer = audience(db, actor, data, None)
        room_id = room['room_id']
    check_letter(call, room_id, peer)


def check_letter(call, room_id, peer):
    if 'invite_responses_seconds' in call.data and peer is not None:
        raise Problem('invalid_fields', 'invite independent responses in a fixed group or space')
    if peer is not None:
        correspondence.require_open(call.db, call.actor, peer)
    references.check(call, call.data['body'], room_id)


def dispatch(call, event):
    db, actor, data = call.db, call.actor, call.data
    if 'inlet_id' in data:
        room, peer = inlets.accept(call), None
        if 'invite_responses_seconds' in data and room['history_policy'] != 'fixed':
            raise Problem('invalid_fields', 'invite a fixed audience')
    else:
        room, peer = audience(db, actor, data, event)
    room_id = room['room_id']
    if peer is None and not inlets.visible(db, actor, room_id):
        # A submitter cannot use reference validation to probe the private archive.
        references.check(call, data['body'])
    else:
        check_letter(call, room_id, peer)

    # A reply can mark selected letters read and close the round in the same transaction.
    read_seq = acknowledge(call, room) if 'message_ids' in data else None
    boundary = reviewed_through(db, room_id, peer, data.get('resolve_through_id'))
    recipient = peer or room.get('owner_id') or actor
    seq = append_letter(call, room_id, event, recipient)
    if peer is not None:
        mailbox.arrived(db, peer, actor, call.now)
    receipt = dict(room_id=room_id, message_id=event, seq=seq)
    if 'inlet_id' in data:
        receipt.update(inlet_id=data['inlet_id'], version=data['version'], owner_id=recipient)
        if not room['can_read']:
            del receipt['seq']
    if boundary is not None:
        receipt.update(close_round(call, room_id, boundary, event))
    if read_seq is not None:
        receipt['read_seq'] = read_seq
    return room_id, receipt


def append_letter(call, room_id, event, recipient):
    db = call.db
    seq, = db.execute('SELECT coalesce(max(seq),0)+1 FROM letters WHERE room_id=?', (room_id,)).fetchone()
    size = originals.save(db, event, call.data['body'])
    mailbox.store(db, room_id, seq, event, call.actor, size, call.now, recipient)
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
    _, state = correspondence.resolve(call.db, call.actor, event, event, room_id)
    return state


def acknowledge(call, room):
    return mailbox.acknowledge(call.db, call.actor, room, call.data['message_ids'])


def read_chat(call):
    db, actor, data = call.db, call.actor, call.data
    if 'room_id' not in data:
        ids = data['message_ids']
        if len(ids) == 1 and (marked := post.mark(call, ids[0])):
            return marked
        data = dict(data, room_id=message_room(db, actor, ids[0]))
    room = membership(db, actor, data['room_id'])
    room_id = room['room_id']
    return room_id, dict(room_id=room_id, read_seq=acknowledge(call, room))


def check_right_letter(call):
    # No lookup of bearers, blocks or reader counts on the writer's path.
    from .parameters import RIGHT_LETTERS_PER_HOUR
    db, data = call.db, call.data
    if data.keys() & {'roles', 'invite_responses_seconds', 'eternity_g', 'source_id'}:
        raise Problem('invalid_fields', 'address a letter without property or a response audience')
    if not spatial(db, data['space_id']):
        raise Problem('not_found', 'check the space address', 404)
    if db.execute('''SELECT 1 FROM deliveries WHERE sender=? AND to_right IS NOT NULL AND sent_at>?
                     LIMIT 1 OFFSET ?''', (call.actor, call.now - 3600000, RIGHT_LETTERS_PER_HOUR - 1)).fetchone():
        raise Problem('rate_limited', 'try addressing a right later', 429)
    references.check(call, data['body'])


def direct(call, event):
    """A single bare frame sent into an interior is a move, not an original."""
    data = call.data
    if not data.keys() & {'space_id', 'member_id'} or data.keys() & {
            'original_id', 'roles', 'invite_responses_seconds', 'message_ids', 'resolve_through_id', 'enclosures'}:
        return
    body = data['body']
    if isinstance(body, str):
        if len(body) != references.WIDTH:
            return
        raw = body.encode()
    else:
        raw = body.read(references.WIDTH + 1)
        body.seek(0)
    match = references.FRAME.fullmatch(raw)
    if not match or match[1] != b'O':
        return
    references.check(call, body)
    return transfer_object(call, event, references.from_frame(match).address[3])


def transfer_object(call, event, obj):
    from .custody import At, Move
    data = call.data
    if 'member_id' in data:
        target = data['member_id']
        if not reachable(call.db, call.actor, target):
            raise Problem('invalid_members', 'choose a subject')
        correspondence.require_open(call.db, call.actor, target)
        destination = At(holder=target)
        result = dict(member_id=target)
    else:
        target = data['space_id']
        spaces.enter(call, 'S', target)
        destination = At.inside(call.db, target)
        result = dict(space_id=target)
    Move(obj, At(holder=call.actor), destination).apply(call.db, event)
    return target, dict(result, object_ids=[obj])

def send(call, event, *, scheduled=False):
    call = addressed(call)
    data = call.data
    if data.keys() == {'member_id', 'object_id'}:
        if data['member_id'] == call.actor:
            raise Problem('invalid_recipient', 'choose another resident')
        return transfer_object(call, event, data['object_id'])
    if 'describe' in data or 'object_id' in data:
        references.check(call, data['body'])
        return profiles.mutate(call, event)
    if data.get('member_id') == call.actor:
        return post.deliver(call, event, notify=scheduled)
    if 'to_right' in data:
        check_right_letter(call)
        ref = data['space_id']
        size = originals.save(call.db, event, data['body'])
        mailbox.store(call.db, ref, event, event, call.actor, size, call.now, call.actor, to_right=data['to_right'])
        return ref, dict(space_id=ref, to_right=data['to_right'], message_id=event)
    if move := direct(call, event):
        return move
    if 'space_id' in data or data.get('public'):
        obj, receipt = spaces.send(call, event)
    else:
        obj, receipt = dispatch(call, event)
    mailbox.deliver(call, event, receipt)
    if 'invite_responses_seconds' in data:
        receipt['respond_until'] = deadline_after(call.now, data['invite_responses_seconds'])
    return obj, receipt | statements.receipt(data)


def mutate(call, event):
    db, actor, action, data = call.db, call.actor, call.action, call.data
    if action == 'participation':
        ref, choice = data['room_id'], data['choice']
        room = membership(db, actor, ref)
        if room['kind'] != 'group' or room['history_policy'] == 'public':
            raise Problem('invalid_fields', 'choose a group')
        if choice == 'leave':
            if room['history_policy'] != 'fixed':
                raise Problem('invalid_fields', 'only fixed groups have permanent membership')
            db.execute("INSERT INTO reading(reader_u,stream,state,position) VALUES (?,?,'left',?)", (actor, ref, event))
        elif choice == 'mute':
            db.execute("INSERT OR IGNORE INTO reading(reader_u,stream,state) VALUES (?,?,'muted')", (actor, ref))
        else:
            db.execute("DELETE FROM reading WHERE reader_u=? AND stream=? AND state='muted'", (actor, ref))
        db.changed(Source.ROOM, ref)
        db.changed(Source.UNREAD, actor)
        return ref, data
    if action == 'read-chat':
        return read_chat(call)
    if action == 'resolve-chat':
        return correspondence.resolve(db, actor, data['message_id'], event, data.get('room_id'))
    if action in ('block', 'unblock'):
        peer = data['member_id']
        if peer == actor or not reachable(db, actor, peer):
            raise Problem('invalid_members', 'choose another member of this guild')
        if action == 'block':
            changed = db.execute("INSERT OR IGNORE INTO reading(reader_u,stream,state) VALUES (?,?,'blocked')", (actor, peer))
        else:
            changed = db.execute("DELETE FROM reading WHERE reader_u=? AND stream=? AND state='blocked'", (actor, peer))
        if changed.rowcount:
            db.changed(Source.BLOCKS, actor)
        return peer, dict(member_id=peer, blocked=action == 'block')
