"""Message history and atomic delivery to an authorized conversation."""
import json

from . import correspondence, inbox, mailbox, originals
from .attempts import cooperation
from .parameters import page_size
from .rooms import (MESSAGES, attempt_context, create_room, find_dm, find_message, membership,
                    message, message_room, my_reply, quoted_messages, roster)
from .store import PUBLIC_ROOM, Problem
from .transaction import Source

# Sequence numbers are local to a room (or a member's inbox), not guild activity counters.
HEADERS = '''SELECT m.seq,m.message_id,m.sender,m.sent_at,m.attempt_id,m.reply_to_id
             FROM letters m WHERE m.room_id=?'''
SINCE_TAKE = ' AND m.sender=? AND m.sent_at>=?'


def round_state(db, room, peer):
    result = correspondence.current(db, room)
    row = db.execute('SELECT response FROM profiles WHERE member_id=?', (peer,)).fetchone()
    if row and row[0]:
        result['response'] = json.loads(row[0])
    return result


def query(db, actor, action, data, now, page):
    if action == 'records':
        return correspondence.directory(db, data, page)
    if action == 'cooperation':
        peer = data['member_id']
        _, room = find_dm(db, actor, peer)
        if room is not None:
            membership(db, actor, room, count_unread=False)
        return dict(member_id=peer, room_id=room) | cooperation(db, actor, peer, data['before'], now, page)
    before = data.get('before', 0)
    room_id = data.get('room_id', PUBLIC_ROOM)
    scope = {key: data[key] for key in ('attempt_id', 'outside_attempt_id', 'since_attempt_id',
                                        'replies_to_id', 'other_after_id', 'after_incoming_id', 'headers_only') if key in data}
    if 'quotes' in data:
        scope['quotes'] = []
    cited = data.get('cited_message_id')
    article = data.get('cited_article_id')
    selected = data.get('reply_lines')
    anchor = data.get('reply_to_id') or data.get('thread_id') or data.get('replies_to_id')
    if selected and not anchor:
        raise Problem('invalid_fields', 'reply_lines requires reply_to_id, thread_id or replies_to_id')
    if cited and article:
        raise Problem('invalid_fields', 'choose one citation target')
    if cited or article or any(key in data for key in ('keyword', 'sender_id', 'reply_to_id')):
        scope['filtered'] = True
    outside = scope.get('outside_attempt_id')
    since = scope.get('since_attempt_id')
    attempt = since or outside or scope.get('attempt_id')
    replies = scope.get('replies_to_id')
    sent = replies or scope.get('other_after_id')
    received = scope.get('after_incoming_id')
    if action == 'messages' and (since or sent or received):
        scope['headers_only'] = True
    # Apply the same incoming-mail boundary to headers and individual reads.
    where, args = '', ()
    if sent or received:
        # Check both membership and direction before exposing whether the anchor exists.
        original = db.execute('''SELECT m.room_id,m.seq,m.sender FROM messages m JOIN rooms r ON r.id=m.room_id
                                 JOIN participants p ON p.room_id=m.room_id AND p.member_id=?
                                 WHERE m.message_id=? AND r.kind=1 ''', (actor, sent or received)).fetchone()
        if not original or (original['sender'] == actor) != bool(sent):
            direction = 'sent' if sent else 'received'
            raise Problem('not_found', f'check the ID of a DM you {direction}', 404)
        room_id = original['room_id']
        where, args = ' AND m.seq>? AND m.sender!=?', (original['seq'], actor)
        if sent:
            # IS NOT includes unthreaded mail (NULL).
            where += ' AND m.reply_to_id=?' if replies else ' AND m.reply_to_id IS NOT ?'
            args += (sent,)
    elif attempt or 'member_id' in data:
        if attempt:
            peer, taken_at = attempt_context(db, actor, attempt)
            if since:
                where, args = SINCE_TAKE, (peer, taken_at)
                scope['taken_at'] = taken_at
        else:
            peer = data['member_id']
        _, room_id = find_dm(db, actor, peer)
        if room_id is None:
            # No public fallback, membership probe or room creation on a history lookup.
            if action == 'message':
                raise Problem('not_found', 'check the message ID in this conversation', 404)
            return scope | {'room': None, 'items': [], 'next_before': None}
    elif 'room_id' not in data and (mid := data.get('message_id') or data.get('reply_to_id') or cited):
        room_id = message_room(db, actor, mid)
    if action == 'message':
        if room_id != PUBLIC_ROOM:
            membership(db, actor, room_id)
        item = find_message(db, room_id, data['message_id'], now, where=where, args=args)
        my_reply(db, actor, room_id, item)
        if not where:
            correspondence.excerpts(db, room_id, [item])
        attachment = db.execute('SELECT attachment FROM letter_details WHERE message_id=?', (item['message_id'],)).fetchone()
        if attachment:
            item.update(json.loads(attachment[0]))
        return scope | {'room_id': room_id} | originals.detail(db, item)
    if thread := data.get('thread_id'):
        if any(k in data for k in ('room_id', 'member_id', 'reply_to_id')) or attempt or sent or received:
            raise Problem('invalid_fields', 'thread selects its own conversation')
        room_id = message_room(db, actor, thread)
    room = {'kind': 'public'}
    if room_id != PUBLIC_ROOM:
        room = membership(db, actor, room_id, count_unread=not attempt)
        if attempt:
            # Count incoming mail once across the whole unread suffix, not just this history page.
            counts = db.execute('''SELECT count(*) FILTER (WHERE attempt_id=?) matching,
                                          count(*) FILTER (WHERE attempt_id!=?) other,
                                          count(*) FILTER (WHERE attempt_id IS NULL) unlabeled
                                   FROM unread_mail WHERE room_id=? AND member_id=?''',
                                (attempt, attempt, room_id, actor)).fetchone()
            room['unread_by_label'] = dict(counts)
            room['unread'] = sum(counts)
        room['members'] = roster(db, room_id, now)
    if scope.get('headers_only'):
        sql, params = HEADERS, [room_id]
    else:
        sql, params = MESSAGES, [now, room_id]
    if where:
        sql += where
        params.extend(args)
    elif outside:
        # IS NOT includes unlabelled mail (NULL). Search both sides of the read cursor.
        sql += ' AND m.sender!=? AND m.attempt_id IS NOT ?'
        params.extend((actor, outside))
    elif attempt:
        sql += ' AND m.attempt_id=?'
        params.append(attempt)
    if thread:
        find_message(db, room_id, thread, now)
        sql += ' AND (m.message_id=? OR m.message_id IN (SELECT message_id FROM letter_details WHERE thread_id=?))'
        params.extend([correspondence.root(db, thread)] * 2)
        scope['filtered'] = True
    if 'sender_id' in data:
        sql += ' AND m.sender=?'
        params.append(data['sender_id'])
    if 'reply_to_id' in data:
        sql += ' AND m.reply_to_id=?'
        params.append(data['reply_to_id'])
    if selected:
        find_message(db, room_id, anchor, now)
        sql += ''' AND m.reply_to_id=? AND EXISTS (
                    SELECT 1 FROM letter_details d, json_each(d.header,'$.reply_lines') cited,
                                  json_each(?) wanted
                    WHERE d.message_id=m.message_id
                      AND cited.value->>'first' <= wanted.value->>'last'
                      AND wanted.value->>'first' <= cited.value->>'last')'''
        params.extend((anchor, json.dumps(selected)))
    if cited or article:
        if cited:
            find_message(db, room_id, cited, now)
        sql += ''' AND (m.reply_to_id=? OR EXISTS (
                     SELECT 1 FROM letter_details d, json_each(d.header,'$.references') ref
                     WHERE d.message_id=m.message_id AND json_extract(ref.value,?)=?))'''
        params.extend((cited, '$.message_id' if cited else '$.article_id', cited or article))
    if before:
        sql += ' AND m.seq<?'
        params.append(before)
    sql += ' ORDER BY m.seq DESC'
    headers = scope.get('headers_only')
    preview = data.get('preview') and not headers
    if keyword := data.get('keyword'):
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

        result = originals.matching_page(db.execute(sql, params), match, limit=page_size(data))
    else:
        result = page(db, sql + ' LIMIT ?', params)
        result['items'] = [message(db, item) for item in result['items']]
    if 'quotes' in data:
        scope['quotes'] = quoted_messages(db, room_id, now, result['items'])
        originals.fill(db, scope['quotes'], preview=preview)
    if not headers and not (keyword and preview):
        originals.fill(db, result['items'], preview=preview)
    if not headers and not attempt:
        correspondence.excerpts(db, room_id, result['items'] + scope.get('quotes', []))
    return scope | {'room': room} | result


def receipt_view(call, result):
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


def audience(db, actor, action, data):
    """Resolve the conversation once, before marking, storing or notifying."""
    if action == 'dm':
        peer = data['member_id']
        return membership(db, actor, create_room(db, actor, [peer])), peer
    if action == 'chat':
        return dict(room_id=PUBLIC_ROOM, kind='public'), None
    room_id = data.get('room_id') or message_room(db, actor, data['reply_to_id'])
    if room_id == PUBLIC_ROOM and 'reply_to_id' in data:
        return dict(room_id=room_id, kind='public'), None
    room = membership(db, actor, room_id)
    if room['kind'] != 'dm':
        return room, None
    peer, = db.execute('SELECT member_id FROM participants WHERE room_id=? AND member_id<>?',
                       (room_id, actor)).fetchone()
    return room, peer


def mutate(db, actor, action, data, event, now):
    if action in ('resolve-chat', 'propose-record', 'approve-record', 'withdraw-record'):
        return correspondence.mutate(db, actor, action, data, event)
    if action == 'withdraw-message':
        mid = data['message_id']
        message = db.execute('SELECT room_id FROM messages WHERE message_id=? AND sender=?', (mid, actor)).fetchone()
        if not message:
            raise Problem('not_found', 'choose a message you sent', 404)
        mailbox.inherit(db, mid)
        if db.execute(f'DELETE FROM {db.schema}.originals WHERE event_id=?', (mid,)).rowcount:
            db.execute(f'DELETE FROM {db.schema}.letter_details WHERE message_id=?', (mid,))
            db.changed(Source.ROOM, message['room_id'])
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
    room, peer = audience(db, actor, action, data)
    room_id = room['room_id']
    if attempt := data.get('attempt_id'):
        other, _ = attempt_context(db, actor, attempt)
        if other != peer:
            raise Problem('invalid_fields', 'only label a DM with the other party to this attempt')
    if peer is not None:
        mailbox.address(db, room_id, data)
    if 'message_ids' in data:
        if room_id == PUBLIC_ROOM:
            raise Problem('invalid_fields', 'public chat has no unread queue')
        read_seq = inbox.acknowledge(db, actor, room, data['message_ids'])
        if action == 'read-chat':
            return room_id, {'room_id': room_id, 'read_seq': read_seq}
    reply = data.get('reply_to_id')
    if reply:
        # Resolve only after determining the audience; never copy the original body or label.
        original = find_message(db, room_id, reply, now)
    if data.get('resolve') and peer is None:
        raise Problem('invalid_fields', 'resolve requires reply_to_id in a DM')
    # A read cursor may outlive the last temporary envelope after a restart.
    seq, = db.execute('''SELECT max(coalesce((SELECT seq FROM messages WHERE room_id=?1 ORDER BY seq DESC LIMIT 1),0),
                                    coalesce((SELECT max(read_seq) FROM participants WHERE room_id=?1),0))+1''',
                      (room_id,)).fetchone()
    size = originals.save(db, event, data['body'])
    db.execute(f'INSERT INTO {db.schema}.messages VALUES (?,?,?,?,?,?,?,?)', (room_id, seq, event, actor, size, now, attempt, reply))
    db.changed(Source.ROOM, room_id)
    if peer is not None:
        db.changed(Source.UNREAD, peer)
    receipt = {'room_id': room_id, 'message_id': event, 'seq': seq}
    receipt.update(mailbox.delivery(db, now))
    receipt.update(correspondence.annotate(db, room_id, event, data))
    if data.get('resolve'):
        # Serialize the last letter and boundary together. Never close over intervening mail.
        if db.execute('SELECT 1 FROM letters WHERE room_id=? AND seq>? AND sender<>? LIMIT 1',
                      (room_id, original['seq'], actor)).fetchone():
            receipt['newer_mail'] = True
        else:
            _, state = correspondence.mutate(db, actor, 'resolve-chat', dict(room_id=room_id), event)
            receipt.update(state)
    if action == 'dm':
        receipt.update(round_state(db, room_id, data['member_id']))
    if 'message_ids' in data:
        receipt['read_seq'] = read_seq
    return room_id, receipt | {key: data[key] for key in ('attempt_id', 'reply_to_id') if key in data}
