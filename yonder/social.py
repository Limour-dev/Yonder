"""Message history and atomic delivery to an authorized conversation."""
import json

from . import correspondence, mailbox, originals, references
from .parameters import page_size
from .rooms import (MESSAGES, create_room, dm_peer, find_dm, find_message, membership,
                    message, message_room, my_reply, quoted_messages, roster)
from .store import PUBLIC_ROOM, Problem
from .transaction import Source

# Sequence numbers are local to a room (or a member's inbox), not guild activity counters.
HEADERS = '''SELECT m.seq,m.message_id,m.sender,m.sent_at,m.reply_to_id
             FROM letters m WHERE m.room_id=?'''


def round_state(db, room, peer):
    result = correspondence.current(db, room)
    row = db.execute('SELECT response FROM profiles WHERE member_id=?', (peer,)).fetchone()
    if row and row[0]:
        result['response'] = json.loads(row[0])
    return result


def query(call):
    db, actor, action, data, now, page = call.db, call.actor, call.action, call.data, call.now, call.page
    if action == 'records':
        return correspondence.directory(db, actor, data, page)
    return history(db, actor, action, data, now, page)


def history(db, actor, action, data, now, page):
    """Apply the same audience and anchor checks to individual and paged reads."""
    room_id = data.get('room_id', PUBLIC_ROOM)
    scope = {key: data[key] for key in ('after_message_id', 'relation', 'headers_only') if key in data}
    if 'quotes' in data:
        scope['quotes'] = []
    after = data.get('after_message_id')
    relation = data.get('relation')
    thread = data.get('thread_id')
    if thread or any(k in data for k in ('cited_message_id', 'cited_article_id', 'keyword', 'sender_id', 'reply_to_id')):
        scope['filtered'] = True
    if action == 'messages' and after:
        scope['headers_only'] = True
    # Apply the same incoming-mail boundary to headers and individual reads.
    where, args = '', ()
    if thread:
        room_id = message_room(db, actor, thread)
    elif after:
        sent = relation != 'later'
        # Check both membership and direction before exposing whether the anchor exists.
        original = db.execute('''SELECT m.room_id,m.seq,m.sender FROM messages m JOIN rooms r ON r.id=m.room_id
                                 JOIN participants p ON p.room_id=m.room_id AND p.member_id=?
                                 WHERE m.message_id=? AND r.kind=1 ''', (actor, after)).fetchone()
        if not original or (original['sender'] == actor) != sent:
            direction = 'sent' if sent else 'received'
            raise Problem('not_found', f'check the ID of a DM you {direction}', 404)
        room_id = original['room_id']
        where, args = ' AND m.seq>? AND m.sender!=?', (original['seq'], actor)
        if sent:
            # IS NOT includes unthreaded mail (NULL).
            where += ' AND m.reply_to_id=?' if relation == 'direct' else ' AND m.reply_to_id IS NOT ?'
            args += (after,)
    elif 'member_id' in data:
        _, room_id = find_dm(db, actor, data['member_id'])
        if room_id is None:
            # No public fallback, membership probe or room creation on a history lookup.
            if action == 'message':
                raise Problem('not_found', 'check the message ID in this conversation', 404)
            return scope | {'room': None, 'items': [], 'next_before': None}
    elif 'room_id' not in data and (mid := data.get('message_id') or data.get('reply_to_id') or data.get('cited_message_id')):
        room_id = message_room(db, actor, mid)
    if action == 'message':
        if room_id != PUBLIC_ROOM:
            membership(db, actor, room_id)
        item = find_message(db, room_id, data['message_id'], now, where=where, args=args, details=True)
        my_reply(db, actor, room_id, item)
        if not where:
            correspondence.excerpts(db, room_id, [item])
        return scope | {'room_id': room_id} | originals.detail(db, item)
    room = history_room(db, actor, room_id, now)
    headers = scope.get('headers_only')
    preview = data.get('preview') and not headers
    sql, params = (HEADERS, [room_id]) if headers else (MESSAGES, [now, room_id])
    if where:
        sql += where
        params.extend(args)
    sql += filters(db, room_id, data, now, params)
    if before := data.get('before'):
        sql += ' AND m.seq<?'
        params.append(before)
    sql += ' ORDER BY m.seq DESC'
    if keyword := data.get('keyword'):
        result = search(db, db.execute(sql, params), keyword, page_size(data), headers, preview)
    else:
        result = page(db, sql + ' LIMIT ?', params)
        result['items'] = [message(db, item) for item in result['items']]
    if 'quotes' in data:
        scope['quotes'] = quoted_messages(db, room_id, now, result['items'])
        originals.fill(db, scope['quotes'], preview=preview)
    if not headers and not (keyword and preview):
        originals.fill(db, result['items'], preview=preview)
    if not headers:
        correspondence.excerpts(db, room_id, result['items'] + scope.get('quotes', []))
    return scope | {'room': room} | result


def history_room(db, actor, room_id, now):
    room = {'kind': 'public'}
    if room_id != PUBLIC_ROOM:
        room = membership(db, actor, room_id, count_unread=True)
        room['members'] = roster(db, room_id, now)
    return room


def filters(db, room_id, data, now, params):
    sql = ''
    thread = data.get('thread_id')
    if thread:
        find_message(db, room_id, thread, now)
        sql += ' AND (m.message_id=? OR m.message_id IN (SELECT message_id FROM letter_details WHERE thread_id=?))'
        params.extend([correspondence.root(db, thread)] * 2)
    if 'sender_id' in data:
        sql += ' AND m.sender=?'
        params.append(data['sender_id'])
    if 'reply_to_id' in data:
        sql += ' AND m.reply_to_id=?'
        params.append(data['reply_to_id'])
    if selected := data.get('reply_lines'):
        anchor = data.get('reply_to_id') or thread or (data.get('after_message_id') if data.get('relation') == 'direct' else None)
        find_message(db, room_id, anchor, now)
        sql += ''' AND m.reply_to_id=? AND EXISTS (
                    SELECT 1 FROM letter_details d, json_each(d.header,'$.reply_lines') cited,
                                  json_each(?) wanted
                    WHERE d.message_id=m.message_id
                      AND cited.value->>'first' <= wanted.value->>'last'
                      AND wanted.value->>'first' <= cited.value->>'last')'''
        params.extend((anchor, json.dumps(selected)))
    cited, article = data.get('cited_message_id'), data.get('cited_article_id')
    if paragraph := data.get('cited_paragraph'):
        # Whole-article attachments are not evidence of a specific passage.
        sql += ''' AND EXISTS (SELECT 1 FROM mentions r JOIN genesis USING(node_id,guild_id)
                  WHERE r.event_id=m.message_id AND r.kind='D' AND r.object_id=? AND r.paragraph=?)'''
        params.extend((article, paragraph))
        return sql
    if cited or article:
        if cited:
            find_message(db, room_id, cited, now)
        sql += ''' AND (m.reply_to_id=? OR EXISTS (
                     SELECT 1 FROM letter_details d, json_each(d.header,'$.references') ref
                     WHERE d.message_id=m.message_id AND json_extract(ref.value,?)=?) OR EXISTS (
                     SELECT 1 FROM mentions r JOIN genesis g USING(node_id,guild_id)
                     WHERE r.event_id=m.message_id AND r.kind=? AND r.object_id=?))'''
        params.extend((cited, '$.message_id' if cited else '$.article_id', cited or article,
                       'M' if cited else 'D', cited or article))
    return sql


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
    if not (call.data.get('reply_lines') or 'resolution_id' in result):
        return
    db, room = call.db, result['room_id']
    if room != PUBLIC_ROOM:
        membership(db, call.actor, room)
    if 'resolution_id' in result:
        correspondence.round_view(db, room, result)
    if call.data.get('reply_lines') and db.execute('SELECT 1 FROM letters WHERE room_id=? AND message_id=?',
                                                   (room, result['message_id'])).fetchone():
        result['reply_lines'] = call.data['reply_lines']
        correspondence.excerpts(db, room, [result])


def audience(db, actor, data):
    """Resolve the conversation once, before marking, storing or notifying."""
    if 'member_id' in data:
        peer = data['member_id']
        return membership(db, actor, create_room(db, actor, [peer])), peer
    if data.get('public'):
        return dict(room_id=PUBLIC_ROOM, kind='public'), None
    room_id = data.get('room_id') or message_room(db, actor, data['reply_to_id'])
    if room_id == PUBLIC_ROOM and 'reply_to_id' in data:
        return dict(room_id=room_id, kind='public'), None
    room = membership(db, actor, room_id)
    if room['kind'] != 'dm':
        return room, None
    return room, dm_peer(db, room_id, actor)


def mutate(call, event):
    db, actor, action, data, now = call.db, call.actor, call.action, call.data, call.now
    if action in ('resolve-chat', 'propose-record', 'approve-record', 'withdraw-record'):
        return correspondence.mutate(db, actor, action, data, event)
    if action == 'withdraw-message':
        mid = data['message_id']
        message = db.execute('SELECT room_id FROM messages WHERE message_id=? AND sender=?', (mid, actor)).fetchone()
        if not message:
            raise Problem('not_found', 'choose a message you sent', 404)
        mailbox.withdraw(db, message['room_id'], mid)
        return mid, dict(message_id=mid, withdrawn=True)
    if action in ('block', 'unblock'):
        peer = data['member_id']
        if peer == actor or not db.execute('SELECT 1 FROM members WHERE id=?', (peer,)).fetchone():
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
    temporary = action == 'send' and references.check(call, data['body'], room_id)
    if peer is not None:
        if action != 'read-chat':
            correspondence.require_open(db, actor, peer)
        mailbox.address(db, room_id, data, temporary=temporary)
    if 'message_ids' in data:
        if room_id == PUBLIC_ROOM:
            raise Problem('invalid_fields', 'public chat has no unread queue')
        read_seq = mailbox.acknowledge(db, actor, room, data['message_ids'])
        if action == 'read-chat':
            return room_id, {'room_id': room_id, 'read_seq': read_seq}
    reply = data.get('reply_to_id')
    through = data.get('resolve_through_id')
    if through and peer is None:
        raise Problem('invalid_fields', 'resolve_through_id requires a DM')
    # Both anchors must be visible in the chosen conversation. Neither needs a body or header.
    positions = {}
    for mid in (reply, through):
        if mid and mid not in positions:
            row = db.execute('SELECT seq FROM letters WHERE room_id=? AND message_id=?', (room_id, mid)).fetchone()
            if not row:
                raise Problem('not_found', 'check the message ID in this conversation', 404, recovery='refresh')
            positions[mid] = row[0]
    # A read cursor may outlive the last temporary envelope after a restart.
    seq, = db.execute('''SELECT max(coalesce((SELECT seq FROM messages WHERE room_id=?1 ORDER BY seq DESC LIMIT 1),0),
                                    coalesce((SELECT max(read_seq) FROM participants WHERE room_id=?1),0))+1''',
                      (room_id,)).fetchone()
    size = originals.save(db, event, data['body'])
    mailbox.store(db, room_id, seq, event, actor, size, now, reply)
    if peer is not None:
        db.changed(Source.UNREAD, peer)
    receipt = {'room_id': room_id, 'message_id': event, 'seq': seq}
    receipt.update(mailbox.delivery(db, now))
    receipt.update(correspondence.annotate(db, room_id, event, data))
    if through:
        # Serialize the last letter and boundary together. Never close over intervening mail.
        if db.execute('SELECT 1 FROM letters WHERE room_id=? AND seq>? AND sender<>? LIMIT 1',
                      (room_id, positions[through], actor)).fetchone():
            receipt['newer_mail'] = True
        else:
            _, state = correspondence.mutate(db, actor, 'resolve-chat', dict(room_id=room_id, message_id=event), event)
            receipt.update(state)
    if peer is not None:
        receipt.update(round_state(db, room_id, peer))
    if 'message_ids' in data:
        receipt['read_seq'] = read_seq
    if reply:
        receipt['reply_to_id'] = reply
    return room_id, receipt
