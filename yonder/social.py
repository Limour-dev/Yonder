"""Guild chat and opt-in profiles. All calls share the authenticated service transaction."""

import hashlib
import json
import re
from statistics import median

from . import originals
from .attempts import closed_counts, worker_credit
from .common import ID_CURSORS
from .parameters import PAGE_SIZE, check_fields
from .store import PUBLIC_ROOM, Problem, uid

FIELDS = {
    'chat': {'body': originals.validate}, 'dm': {'member_id': 16, 'body': originals.validate},
    'group': {'title': None, 'member_ids': list}, 'send': {'room_id': 16, 'body': originals.validate},
    'inbox': {'before': int}, 'messages': {'before': int}, 'unread': {'room_id': 16},
    'message': {'message_id': 16},
    'withdraw-message': {'message_id': 16}, 'block': {'member_id': 16}, 'unblock': {'member_id': 16},
    'read-chat': {'room_id': 16, 'message_ids': list},
    'publish-profile': {'body': originals.validate}, 'hide-profile': {},
    'people': {'before': int}, 'profile': {'member_id': 16},
}

# Sequence numbers are local to a room (or a member's inbox), not guild activity counters.
HEADERS = '''SELECT m.seq,m.message_id,m.sender,m.sent_at,m.attempt_id,m.reply_to_id
             FROM letters m WHERE m.room_id=?'''
# Select the page and its references before spending any reply space on originals.
MESSAGE_FIELDS = '''SELECT m.seq,m.message_id,m.sender,coalesce(n.name,m.sender) name,m.sent_at,m.attempt_id,m.reply_to_id,
                           EXISTS(SELECT 1 FROM profiles p WHERE p.member_id=m.sender) profile_published, m.body_bytes'''
MESSAGE_FROM = ''' FROM letters m LEFT JOIN name_leases n ON n.member_id=m.sender AND n.expires_at>?
                   WHERE m.room_id=?'''
MESSAGES = MESSAGE_FIELDS + MESSAGE_FROM
SINCE_TAKE = ' AND m.sender=? AND m.sent_at>=?'
ROOM_FIELDS = "p.seq,p.room_id,iif(r.kind=1,'dm','group') kind,r.title,p.read_seq"
ROOM_FROM = 'FROM participants p JOIN rooms r ON r.id=p.room_id WHERE p.member_id=?'
ROOMS = f'''SELECT {ROOM_FIELDS},
                   (SELECT count(*) FROM unread_mail m WHERE m.room_id=p.room_id AND m.member_id=p.member_id) unread
            {ROOM_FROM}'''
PROFILES = '''SELECT p.seq,p.member_id,coalesce(n.name,p.member_id) name,p.bio_id,p.body_bytes,p.skills,
                     p.share_record,p.share_credit,'self' bio_source,e.created_at bio_updated_at
              FROM profiles p JOIN events e ON e.id=p.bio_id
              LEFT JOIN name_leases n ON n.member_id=p.member_id AND n.expires_at>?'''


def validate(action, data, key):
    fields = FIELDS[action].copy()
    if action in ('messages', 'message'):
        if action == 'message' and 'body_offset' in data:
            fields['body_offset'] = int
        scopes = ('room_id', 'since_attempt_id', 'replies_to_id', 'other_after_id', 'after_incoming_id')
        if action == 'messages':
            scopes += ('member_id', 'attempt_id', 'outside_attempt_id')
        # Accept at most one scope. Any additional one fails the exact field check.
        for field in scopes:
            if field in data:
                fields[field] = 16
                break
        if action == 'messages':
            for field, limit in (('headers_only', bool), ('keyword', None), ('sender_id', 16), ('reply_to_id', 16)):
                if field in data:
                    fields[field] = limit
            # Quote expansion reads outside the match set. Never widen a directory or a scoped DM lookup.
            if 'quotes' in data and 'headers_only' not in data and not any(
                    field in data for field in scopes if field not in ('room_id', 'member_id')):
                fields['quotes'] = bool
    elif action in ('chat', 'dm', 'send'):
        if action != 'chat' and 'attempt_id' in data:
            fields['attempt_id'] = 16
        if action == 'send' and 'message_ids' in data:
            fields['message_ids'] = list
        if 'reply_to_id' in data:
            fields['reply_to_id'] = 16
            if action == 'send' and 'room_id' not in data:
                del fields['room_id']
    elif action == 'profile' and 'body_offset' in data:
        fields.update(bio_id=16, body_offset=int)
    elif action == 'people':
        if 'skill' in data:
            fields['skill'] = None
        if 'keyword' in data:
            fields['keyword'] = None
    elif action == 'publish-profile':
        if 'skills' in data:
            fields['skills'] = validate_skills
        for flag in ('share_record', 'share_credit'):
            if flag in data:
                fields[flag] = bool
    check_fields(data, fields)


def peer_activity(db, actor, action, data, page, *, queue, sql, params, table, owner, missing):
    """Page one side's reminders by original send order even after clearing the anchor."""
    cursor = ID_CURSORS[action]
    if before := data['before']:
        anchor = db.execute(f'SELECT opened_at FROM {table} WHERE {owner}=? AND {cursor}=?',
                            (actor, before)).fetchone()
        if not anchor:
            raise Problem(*missing)
        sql += f' AND (opened_at,{cursor})<(?,?)'
        params += (anchor[0], before)
    sql += f' ORDER BY opened_at DESC,{cursor} DESC LIMIT ?'
    return page(db, sql, params, cursor=cursor) | {'queue': queue}


def peer_queue(db, actor, action, data, now, page, *, summary, sender, missing):
    """Page visible review or handoff summaries. Each supplies its own expiry rules."""
    cursor = ID_CURSORS[action]
    params = (now, actor, actor)
    source = f'FROM ({summary})'
    if data.get('closed'):
        queue = 'closed'
        where = "status NOT IN ('pending','accepted')"
    else:
        queue = 'sent' if data.get('sent') else 'incoming'
        role = sender if queue == 'sent' else 'recipient_id'
        where = f"status IN ('pending','accepted') AND {role}=?"
        params += (actor,)
    if before := data['before']:
        # Check visibility, not queue membership: a decision can move the anchor between pages.
        anchor = db.execute(f'SELECT opened_at {source} WHERE {cursor}=?', (now, actor, actor, before)).fetchone()
        if not anchor:
            raise Problem(*missing)
        where += f' AND (opened_at,{cursor})<(?,?)'
        params += (anchor[0], before)
    sql = f'SELECT * {source} WHERE {where} ORDER BY opened_at DESC,{cursor} DESC LIMIT ?'
    return page(db, sql, params, cursor=cursor) | {'queue': queue}


def message(row):
    item = dict(row)
    if 'profile_published' in item:
        item['profile_published'] = bool(item['profile_published'])
    for field in ('attempt_id', 'reply_to_id'):
        if item[field] is None:
            del item[field]
    return item


def message_room(db, actor, mid):
    row = db.execute('''SELECT room_id FROM messages WHERE message_id=? AND
                        (room_id=? OR room_id IN (SELECT room_id FROM participants WHERE member_id=?))''',
                     (mid, PUBLIC_ROOM, actor)).fetchone()
    if not row:
        raise Problem('not_found', 'check the message ID', 404)
    return row[0]


def find_message(db, room_id, message_id, now, *, where='', args=()):
    sql = MESSAGES + ' AND m.message_id=?' + where
    row = db.execute(sql, (now, room_id, message_id, *args)).fetchone()
    if not row:
        raise Problem('not_found', 'check the message ID in this conversation', 404)
    return message(row)


def quoted_messages(db, room_id, now, items):
    """Resolve one hop in the authorized room snapshot, once per missing original."""
    targets = {item['reply_to_id'] for item in items if 'reply_to_id' in item}
    targets.difference_update(item['message_id'] for item in items)
    if not targets:
        return []
    sql = MESSAGES + ' AND m.message_id IN (' + ','.join('?' * len(targets)) + ') ORDER BY m.seq'
    return [message(row) for row in db.execute(sql, (now, room_id, *targets))]


def preview(db, actor, now, limit):
    public = []
    for row in db.execute(MESSAGES + ''' AND m.sender NOT IN (SELECT sender FROM chat_blocks WHERE member_id=?)
                           ORDER BY m.seq DESC LIMIT ?''', (now, PUBLIC_ROOM, actor, limit)):
        item = message(row)
        originals.preview(db, item, 100)
        public.append(item)
    counts = {'dm': 0, 'group': 0}
    counts.update(db.execute(f'SELECT kind,sum(unread) FROM ({ROOMS}) GROUP BY kind', (actor,)))
    result = {'public': public, 'unread': counts}
    if counts['dm']:
        # One bounded opaque reminder key. A new arrival in ANY unread DM changes
        # it even if the total is unchanged, clocks tie or another room is busier.
        tails = db.execute('''SELECT m.room_id,max(m.seq),
                              (SELECT message_id FROM unread_mail u WHERE u.room_id=m.room_id
                               AND u.member_id=m.member_id ORDER BY seq LIMIT 1)
                              FROM unread_mail m JOIN rooms r ON r.id=m.room_id
                              WHERE m.member_id=? AND r.kind=1 GROUP BY m.room_id ORDER BY m.room_id''', (actor,))
        digest = hashlib.sha256()
        result['pending_dms'] = []
        for room, seq, first in tails:
            digest.update(f'{room}:{seq};'.encode())
            if len(result['pending_dms']) < 5:
                result['pending_dms'].append(dict(room_id=room, latest_incoming_seq=seq, message_id=first))
        result['dm_event'] = digest.hexdigest()
    return result


def roster(db, room, now):
    return [dict(row) for row in db.execute('''SELECT p.member_id,coalesce(n.name,p.member_id) name
             FROM participants p LEFT JOIN name_leases n ON n.member_id=p.member_id AND n.expires_at>?
             WHERE p.room_id=? ORDER BY p.member_id''', (now, room))]


def membership(db, actor, room, *, count_unread=False):
    sql = ROOMS if count_unread else f'SELECT {ROOM_FIELDS} {ROOM_FROM}'
    row = db.execute(sql + ' AND p.room_id=?', (actor, room)).fetchone()
    if not row:
        raise Problem('not_found', 'check room ID in your inbox', 404)
    return dict(row)


def incoming(db, actor, room, now, limit):
    sql = MESSAGE_FIELDS + ''' FROM unread_mail m LEFT JOIN name_leases n ON n.member_id=m.sender AND n.expires_at>?
                              WHERE m.room_id=? AND m.member_id=? AND m.seq>? ORDER BY m.seq LIMIT ?'''
    return [message(row) for row in db.execute(sql, (now, room['room_id'], actor, room['read_seq'], limit))]


def dm_context(db, actor, room_id, now, *, after=None, event=None, prefetch=False):
    """One bounded set of originals. Only unread_ids (in order) form a read queue."""
    room = membership(db, actor, room_id, count_unread=True)
    if room['kind'] != 'dm':
        raise Problem('not_found', 'choose a private conversation', 404)
    if prefetch:
        items = incoming(db, actor, room, now, PAGE_SIZE)
        count = originals.fill(db, items, 12 * 1024)
        return dict(room=room, items=items[:count], unread_ids=[item['message_id'] for item in items[:count]],
                    remaining=room['unread'] - count)
    room['members'] = roster(db, room_id, now)
    cursor = room['read_seq']
    skipped = 0
    if after is not None:
        anchor = find_message(db, room_id, after, now, where=' AND m.sender!=? AND m.seq>?', args=(actor, cursor))
        skipped = db.execute('SELECT count(*) FROM unread_mail WHERE room_id=? AND member_id=? AND seq<=?',
                             (room_id, actor, anchor['seq'])).fetchone()[0]
        cursor = anchor['seq']
    by_id = {}

    def include(items):
        ids = []
        for item in items:
            mid = item['message_id']
            by_id[mid] = item
            ids.append(mid)
        return ids

    unread = include(incoming(db, actor, room | {'read_seq': cursor}, now, PAGE_SIZE))
    remaining = room['unread'] - skipped - len(unread)
    recent = include(message(row) for row in db.execute(MESSAGES + ' ORDER BY m.seq DESC LIMIT 10', (now, room_id)))
    sent = include(message(row) for row in db.execute(MESSAGES + ' AND m.sender=? ORDER BY m.seq DESC LIMIT 5',
                                                     (now, room_id, actor)))
    # A filtered wait may match an older reply outside both the prefix and the tail.
    if event and event not in by_id:
        include([find_message(db, room_id, event, now)])
    include(quoted_messages(db, room_id, now, by_id.values()))
    items = sorted(by_id.values(), key=lambda item: item['seq'])
    originals.fill(db, items)
    return dict(room=room, items=items,
                unread_ids=unread, skipped=skipped, remaining=remaining, next_after_id=unread[-1] if remaining else None,
                recent_ids=recent, sent_ids=sent)


def find_dm(db, actor, peer):
    pair = sorted((actor, peer))
    row = db.execute('SELECT id FROM rooms WHERE dm_low_id=? AND dm_high_id=?', pair).fetchone()
    return pair, row[0] if row else None


def attempt_context(db, actor, attempt_id):
    # Use the original pair even after a retake; neither a delegate nor a juror is a party.
    row = db.execute('''SELECT t.publisher,a.worker,a.taken_at FROM attempts a JOIN tasks t ON t.id=a.task_id
                        WHERE a.id=? AND ? IN (t.publisher,a.worker)''', (attempt_id, actor)).fetchone()
    if not row:
        raise Problem('not_found', 'check your commission attempt ID', 404)
    peer = row['worker'] if actor == row['publisher'] else row['publisher']
    return peer, row['taken_at']


def attempt_peer(db, actor, attempt_id):
    return attempt_context(db, actor, attempt_id)[0]


# Public tags are also readable by older v89 clients. Reserve a single, exact
# first-line convention rather than interpreting arbitrary hashtags in prose.
SKILL = re.compile(r'[\w+.-]+')


def validate_skills(tags):
    if (type(tags) is not list or not tags or
            not all(isinstance(tag, str) and SKILL.fullmatch(tag) for tag in tags) or len(set(tags)) != len(tags)):
        raise Problem('invalid_fields', 'use distinct skills: letters, digits or _+.-')


def profile_fields(row):
    item = dict(row)
    for flag in ('share_record', 'share_credit'):
        item[flag] = bool(item[flag])
    if tags := json.loads(item.pop('skills')):
        item['skills'] = tags
    return item


def directory(db, data, now):
    sql, params = PROFILES, [now]
    if before := data['before']:
        sql += ' WHERE p.seq<?'
        params.append(before)
    keyword = data.get('keyword', '')
    needle = keyword.encode().lower()
    items = []
    for row in db.execute(sql + ' ORDER BY p.seq DESC', params):
        item = profile_fields(row)
        tags = item.get('skills', [])
        if 'skill' in data and data['skill'] not in tags:
            continue
        labels = [item['name'], *tags]
        by_label = any(needle in label.encode().lower() for label in labels if isinstance(label, str))
        excerpt = originals.find(db, item.pop('bio_id'), '' if by_label else keyword, excerpt='bio')
        if excerpt is None:
            continue
        if len(items) == PAGE_SIZE:
            return dict(items=items, next_before=items[-1]['seq'])
        del item['body_bytes']
        items.append(item | excerpt)
    return dict(items=items, next_before=None)


def dm_progress(db, actor, room, read_seq):
    """Bound both sides of each explicit reply to the same recent DM window."""
    recent = db.execute('''SELECT seq,message_id,sent_at,reply_to_id FROM letters
                           WHERE room_id=? AND sender=? ORDER BY seq DESC LIMIT 5''', (room, actor))
    sent = [{k: v for k, v in row.items() if v is not None} for row in map(dict, recent)]
    rows = db.execute(HEADERS + ' ORDER BY m.seq DESC LIMIT 100', (room,)).fetchall()
    originals = {row['message_id']: row for row in rows}
    replies = {}
    for row in reversed(rows):
        target = row['reply_to_id']
        original = originals.get(target)
        if original and original['sender'] != row['sender']:
            replies.setdefault(target, []).append(row['sent_at'] - original['sent_at'])

    def metrics(outbound):
        # Each original contributes only its first reply, even for a split answer.
        sample = [mid for mid, item in originals.items() if (item['sender'] == actor) == outbound]
        answered = [mid for mid in sample if mid in replies]
        times = [replies[mid][0] for mid in answered]
        result = dict(sampled=len(sample), replied=len(times),
                      mean_reply_ms=int(sum(times) / len(times) + 0.5) if times else None,
                      median_reply_ms=median(times) if times else None)
        if not outbound:  # My read position only; never expose the peer's.
            result.update(multiple_replies=sum(len(replies[mid]) > 1 for mid in answered),
                          replied_unread=sum(originals[mid]['seq'] > read_seq for mid in answered))
        return result

    return dict(recent_sent=sent, reply_metrics=metrics(False), peer_reply_metrics=metrics(True))

def query(db, actor, action, data, now, page):
    if action == 'profile':
        row = db.execute(PROFILES + ' WHERE p.member_id=?', (now, data['member_id'])).fetchone()
        if not row:
            raise Problem('not_found', 'no published profile; verify the member ID from the message or contract, not the nickname', 404)
        if 'body_offset' in data:
            if row['bio_id'] != data['bio_id']:
                raise Problem('state_changed', 'profile replaced; read the current profile', 409)
            return {'member_id': row['member_id']} | originals.detail(db, row, data['body_offset'], ref='bio_id')
        profile = profile_fields(row)
        if profile['share_record'] or profile['share_credit']:
            # One snapshot, two independent grants. Never expose private score or sample size.
            counts = closed_counts(db, row['member_id'], now, profile=True)
            if profile['share_record']:
                profile['closed_counts'] = counts
            if profile['share_credit']:
                rating = worker_credit(db, row['member_id'], counts)
                profile['credit'] = {key: rating[key] for key in ('version', 'level')}
        return originals.detail(db, profile, None, ref='bio_id', field='bio')
    if action == 'people':
        return directory(db, data, now)
    before = data.get('before', 0)
    if action == 'inbox':
        result = page(db, ROOMS + ' AND (?=0 OR p.seq<?) ORDER BY p.seq DESC LIMIT ?',
                      (actor, before, before))
        for room in result['items']:
            room['members'] = roster(db, room['room_id'], now)
        result['total_unread'] = db.execute(f'SELECT coalesce(sum(unread),0) FROM ({ROOMS})', (actor,)).fetchone()[0]
        # Separate from chat totals: these are durable discussion pointers, not room messages.
        result['discussion_unread'] = db.execute('SELECT count(*) FROM discussion_notices WHERE member_id=?', (actor,)).fetchone()[0]
        result['revision_unread'] = db.execute('SELECT count(*) FROM revision_notices WHERE member_id=?', (actor,)).fetchone()[0]
        return result
    room_id = data.get('room_id', PUBLIC_ROOM)
    scope = {key: data[key] for key in ('attempt_id', 'outside_attempt_id', 'since_attempt_id',
                                        'replies_to_id', 'other_after_id', 'after_incoming_id', 'headers_only') if key in data}
    if 'quotes' in data:
        scope['quotes'] = []
    if any(key in data for key in ('keyword', 'sender_id', 'reply_to_id')):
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
    elif 'room_id' not in data and (mid := data.get('message_id') or data.get('reply_to_id')):
        room_id = message_room(db, actor, mid)
    if action == 'message':
        if room_id != PUBLIC_ROOM:
            membership(db, actor, room_id)
        item = find_message(db, room_id, data['message_id'], now, where=where, args=args)
        return scope | {'room_id': room_id} | originals.detail(db, item, data.get('body_offset'))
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
    if action == 'unread':
        # The oldest unread page can miss both later arrivals and the reader's own
        # replies. Anchor a live view at the tail of this same authorized snapshot.
        tail = db.execute('SELECT message_id FROM letters WHERE room_id=? ORDER BY seq DESC LIMIT 1',
                          (room_id,)).fetchone()
        items = incoming(db, actor, room, now, PAGE_SIZE)
        originals.fill(db, items)
        return {'room': room, 'items': items, 'latest_message_id': tail[0] if tail else None}
    if scope.get('headers_only'):
        sql, params = HEADERS, [room_id]
    else:
        # Match positions belong to the original, even if it travels separately.
        fields, params = MESSAGE_FIELDS, [now, room_id]
        if 'keyword' in data:
            fields += ',match_offset(m.message_id) match_offset'
        sql = fields + MESSAGE_FROM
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
    if 'sender_id' in data:
        sql += ' AND m.sender=?'
        params.append(data['sender_id'])
    if 'reply_to_id' in data:
        sql += ' AND m.reply_to_id=?'
        params.append(data['reply_to_id'])
    if 'keyword' in data:
        db.create_function('match_offset', 1, lambda mid: originals.find(db, mid, data['keyword']))
        sql += ' AND match_offset(m.message_id)>=0'
    if before:
        sql += ' AND m.seq<?'
        params.append(before)
    result = page(db, sql + ' ORDER BY m.seq DESC LIMIT ?', params)
    result['items'] = [message(item) for item in result['items']]
    if 'quotes' in data:
        scope['quotes'] = quoted_messages(db, room_id, now, result['items'])
    if not scope.get('headers_only'):
        originals.fill(db, result['items'] + scope.get('quotes', []))
    return scope | {'room': room} | result


def create_room(db, actor, others, title=None):
    if actor in others or any(
            not db.execute('SELECT 1 FROM members WHERE id=?', (other,)).fetchone() for other in others):
        raise Problem('invalid_members', 'choose other members of this guild')
    members = [actor, *others]
    pair = None
    if title is None:
        pair, existing = find_dm(db, actor, others[0])
        if existing:
            return existing
    room = uid(db)
    db.execute('INSERT INTO rooms VALUES (?,?,?,?,?)',
               (room, 1 if pair else 2, *(pair or (None, None)), title))
    db.executemany('''INSERT INTO participants(room_id,member_id,seq)
                      SELECT ?,?,coalesce(max(seq),0)+1 FROM participants WHERE member_id=?''',
                   ((room, member, member) for member in members))
    return room


def mutate(db, actor, action, data, event, now):
    if action == 'withdraw-message':
        mid = data['message_id']
        if not db.execute('SELECT 1 FROM messages WHERE message_id=? AND sender=?', (mid, actor)).fetchone():
            raise Problem('not_found', 'choose a message you sent', 404)
        db.execute('DELETE FROM originals WHERE event_id=?', (mid,))
        return mid, dict(message_id=mid, withdrawn=True)
    if action in ('block', 'unblock'):
        peer = data['member_id']
        if peer == actor or not db.execute('SELECT 1 FROM members WHERE id=?', (peer,)).fetchone():
            raise Problem('invalid_members', 'choose another member of this guild')
        if action == 'block':
            db.execute('INSERT OR IGNORE INTO chat_blocks VALUES (?,?)', (actor, peer))
        else:
            db.execute('DELETE FROM chat_blocks WHERE member_id=? AND sender=?', (actor, peer))
        return peer, dict(member_id=peer, blocked=action == 'block')
    if action in ('publish-profile', 'hide-profile'):
        db.execute('DELETE FROM originals WHERE event_id=(SELECT bio_id FROM profiles WHERE member_id=?)', (actor,))
        if action == 'hide-profile':
            db.execute('DELETE FROM profiles WHERE member_id=?', (actor,))
            return actor, {'member_id': actor, 'published': False}
        size = originals.save(db, event, data['body'])
        record = data.get('share_record', False)
        rating = data.get('share_credit', False)
        db.execute('''INSERT INTO profiles(member_id,bio_id,body_bytes,skills,share_record,share_credit)
                      VALUES (?,?,?,?,?,?) ON CONFLICT(member_id) DO UPDATE SET
                      bio_id=excluded.bio_id,body_bytes=excluded.body_bytes,skills=excluded.skills,
                      share_record=excluded.share_record,share_credit=excluded.share_credit''',
                   (actor, event, size, json.dumps(data.get('skills', [])), record, rating))
        return actor, {'member_id': actor, 'published': True, 'share_record': record, 'share_credit': rating}
    if action == 'group':
        room_id = create_room(db, actor, data['member_ids'], data['title'])
        return room_id, {'room_id': room_id}
    if action == 'send' and 'room_id' not in data:
        data = data | dict(room_id=message_room(db, actor, data['reply_to_id']))
    attempt = data.get('attempt_id')
    if attempt:
        peer = attempt_peer(db, actor, attempt)
        if action == 'dm':
            matches = data['member_id'] == peer
        else:
            _, expected_room = find_dm(db, actor, peer)
            matches = data['room_id'] == expected_room
        if not matches:
            raise Problem('invalid_fields', 'only label a DM with the other party to this attempt')
    if action == 'chat' or (action == 'send' and 'reply_to_id' in data and data['room_id'] == PUBLIC_ROOM):
        if 'message_ids' in data:
            raise Problem('invalid_fields', 'public chat has no unread queue')
        room_id = PUBLIC_ROOM
    elif action == 'dm':
        room_id = create_room(db, actor, [data['member_id']])
    else:
        room_id = data['room_id']
        room = membership(db, actor, room_id)
        if 'message_ids' in data:
            # A displayed page can shrink while in flight. Only its surviving
            # incoming IDs, in order, can advance the reader's current prefix.
            ids = data['message_ids']
            shown = db.execute('''SELECT (SELECT seq FROM unread_mail u WHERE u.room_id=m.room_id
                                          AND u.member_id=? AND u.seq=m.seq) FROM json_each(?) j
                                  JOIN messages m ON m.message_id=j.value
                                  WHERE m.room_id=? AND m.sender<>? ORDER BY j.key''',
                               (actor, json.dumps(ids), room_id, actor)).fetchall()
            pending = [seq for seq, in shown if seq is not None]
            prefix = db.execute('''SELECT seq FROM unread_mail WHERE member_id=? AND room_id=?
                                   ORDER BY seq LIMIT ?''', (actor, room_id, len(pending)))
            if len(shown) != len(ids) or pending != [row[0] for row in prefix]:
                raise Problem('unread_changed', 'refresh unread and confirm in order', 409)
            read_seq = pending[-1] if pending else room['read_seq']
            db.execute('UPDATE participants SET read_seq=? WHERE room_id=? AND member_id=?',
                       (read_seq, room_id, actor))
            if action == 'read-chat':
                return room_id, {'room_id': room_id, 'read_seq': read_seq}
    reply = data.get('reply_to_id')
    if reply:
        # Resolve only after determining the audience; never copy the original body or label.
        find_message(db, room_id, reply, now)
    seq = db.execute('SELECT coalesce(max(seq),0)+1 FROM messages WHERE room_id=?', (room_id,)).fetchone()[0]
    size = originals.save(db, event, data['body'])
    db.execute('INSERT INTO messages VALUES (?,?,?,?,?,?,?,?)', (room_id, seq, event, actor, size, now, attempt, reply))
    receipt = {'room_id': room_id, 'message_id': event, 'seq': seq}
    if 'message_ids' in data:
        receipt['read_seq'] = read_seq
    return room_id, receipt | {key: data[key] for key in ('attempt_id', 'reply_to_id') if key in data}
