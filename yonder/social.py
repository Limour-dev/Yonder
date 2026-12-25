"""Guild chat and opt-in profiles. All calls share the authenticated service transaction."""

import hashlib
import json

from . import correspondence, originals
from .attempts import closed_counts, cooperation
from .parameters import page_size
from .store import PUBLIC_ROOM, Problem, uid
from .transaction import Source


# The same unread window backs both context and its lightweight prefetch.
DM_UNREAD_WINDOW = 20

# Sequence numbers are local to a room (or a member's inbox), not guild activity counters.
HEADERS = '''SELECT m.seq,m.message_id,m.sender,m.sent_at,m.attempt_id,m.reply_to_id
             FROM letters m WHERE m.room_id=?'''
# Select the page and its references before spending any reply space on originals.
MESSAGE_FIELDS = '''SELECT m.seq,m.message_id,m.sender,coalesce(n.name,m.sender) name,m.sent_at,m.attempt_id,m.reply_to_id,
                           EXISTS(SELECT 1 FROM profiles p WHERE p.member_id=m.sender) profile_published, m.body_bytes,
                           (SELECT header FROM letter_details WHERE message_id=m.message_id) header,
                           (SELECT thread_id FROM letter_details WHERE message_id=m.message_id) thread_id'''
MESSAGE_FROM = ''' FROM letters m LEFT JOIN name_leases n ON n.member_id=m.sender AND n.expires_at>?
                   WHERE m.room_id=?'''
MESSAGES = MESSAGE_FIELDS + MESSAGE_FROM
SINCE_TAKE = ' AND m.sender=? AND m.sent_at>=?'
ROOM_FIELDS = "p.seq,p.room_id,iif(r.kind=1,'dm','group') kind,r.title,p.read_seq"
ROOM_FROM = 'FROM participants p JOIN rooms r ON r.id=p.room_id WHERE p.member_id=?1'
ROOMS = f'''SELECT {ROOM_FIELDS},
                   (SELECT count(*) FROM unread_mail m WHERE m.room_id=p.room_id AND m.member_id=?1) unread
            {ROOM_FROM}'''
PROFILES = '''SELECT p.seq,p.member_id,coalesce(n.name,p.member_id) name,p.bio_id,p.body_bytes,p.skills,
                     p.response,p.share_record,'self' bio_source,e.created_at bio_updated_at
              FROM profiles p JOIN events e ON e.id=p.bio_id
              LEFT JOIN name_leases n ON n.member_id=p.member_id AND n.expires_at>?'''






def message(row):
    item = dict(row)
    if 'profile_published' in item:
        item['profile_published'] = bool(item['profile_published'])
    if header := item.pop('header', None):
        item.update(json.loads(header))
    if item.get('thread_id') is None:
        item.pop('thread_id', None)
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
    result = {'public': public, 'unread': counts, **library_unread(db, actor)}
    if result['discussion_unread']:
        result['first_discussion_id'], = db.execute('''SELECT discussion_id FROM discussion_notices
                                                      WHERE member_id=? ORDER BY post_id LIMIT 1''', (actor,)).fetchone()
    if result['revision_unread']:
        result['first_revision_id'], = db.execute('SELECT max(revision_id) FROM revision_notices WHERE member_id=?',
                                                  (actor,)).fetchone()
    # Keep the reminder key over ALL unread DMs, even beyond the visible shortcuts.
    digest = hashlib.sha256()
    rooms = db.execute('''WITH pending AS (
                              SELECT room_id,count(*) n,min(seq) first,max(seq) last
                              FROM unread_mail WHERE member_id=? GROUP BY room_id
                          )
                          SELECT r.kind,p.room_id,p.n,p.last,m.message_id,m.sender,m.sent_at,m.reply_to_id,
                                 (SELECT json_array_length(header,'$.reply_items') FROM letter_details
                                  WHERE message_id=m.message_id)
                          FROM pending p JOIN rooms r ON r.id=p.room_id
                          JOIN messages m ON m.room_id=p.room_id AND m.seq=p.first
                          ORDER BY p.room_id''', (actor,))
    for kind, room, count, last, message_id, sender, sent_at, reply, cited in rooms:
        if kind == 1:
            digest.update(f'{room}:{last};'.encode())
            counts['dm'] += count
            pending = result.setdefault('pending_dms', [])
        else:
            counts['group'] += count
            pending = result.setdefault('pending_groups', [])
        if len(pending) < 5:
            pending.append(dict(room_id=room, unread=count, latest_incoming_seq=last,
                                message_id=message_id, sender=sender, sent_at=sent_at))
            if reply:
                pending[-1]['reply_to_id'] = reply
            if cited:
                pending[-1]['reply_item_count'] = cited
            my_reply(db, actor, room, pending[-1])
            if kind == 1:
                pending[-1]['unanswered'], = db.execute('''SELECT count(*) FROM unread_mail u
                    WHERE u.member_id=? AND u.room_id=? AND NOT EXISTS (
                        SELECT 1 FROM letters m WHERE m.room_id=u.room_id AND m.reply_to_id=u.message_id
                        AND m.sender=u.member_id)''', (actor, room)).fetchone()
    if counts['dm']:
        result['dm_event'] = digest.hexdigest()
    return result


def library_unread(db, actor):
    # Durable discussion pointers are not room messages and never advance a chat cursor.
    return dict(db.execute('''SELECT
        (SELECT count(*) FROM discussion_notices WHERE member_id=?1) discussion_unread,
        (SELECT count(*) FROM revision_notices WHERE member_id=?1) revision_unread''', (actor,)).fetchone())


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
    items = [message(row) for row in db.execute(sql, (now, room['room_id'], actor, room['read_seq'], limit))]
    for item in items:
        my_reply(db, actor, room['room_id'], item)
    return items


def my_reply(db, actor, room, item):
    row = db.execute('''SELECT message_id FROM letters WHERE room_id=? AND sender=? AND reply_to_id=?
                        ORDER BY seq DESC LIMIT 1''', (room, actor, item['message_id'])).fetchone()
    if row:
        item['my_reply_id'] = row[0]


def dm_context(db, actor, room_id, now, *, after=None, prefetch=False):
    """One bounded set of originals. Only unread_ids (in order) form a read queue."""
    room = membership(db, actor, room_id, count_unread=True)
    if room['kind'] != 'dm':
        raise Problem('not_found', 'choose a private conversation', 404)
    if prefetch:
        items = incoming(db, actor, room, now, DM_UNREAD_WINDOW)
        originals.fill(db, items)
        return dict(room=room, items=items, unread_ids=[item['message_id'] for item in items],
                    remaining=room['unread'] - len(items))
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

    unread = include(incoming(db, actor, room | {'read_seq': cursor}, now, DM_UNREAD_WINDOW))
    remaining = room['unread'] - skipped - len(unread)
    recent = include(message(row) for row in db.execute(MESSAGES + ' ORDER BY m.seq DESC LIMIT 10', (now, room_id)))
    sent = include(message(row) for row in db.execute(MESSAGES + ' AND m.sender=? ORDER BY m.seq DESC LIMIT 5',
                                                     (now, room_id, actor)))
    include(quoted_messages(db, room_id, now, by_id.values()))
    items = sorted(by_id.values(), key=lambda item: item['seq'])
    for mid in unread:
        my_reply(db, actor, room_id, by_id[mid])
    correspondence.excerpts(db, room_id, items)
    originals.fill(db, items)
    peer, = (m['member_id'] for m in room['members'] if m['member_id'] != actor)
    return dict(room=room, items=items, as_of=now, member_id=actor, peer_id=peer,
                unread_ids=unread, skipped=skipped, remaining=remaining, next_after_id=unread[-1] if remaining else None,
                recent_ids=recent, sent_ids=sent, **correspondence.private(db, room_id))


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




def round_state(db, room, peer):
    result = correspondence.current(db, room)
    row = db.execute('SELECT response FROM profiles WHERE member_id=?', (peer,)).fetchone()
    if row and row[0]:
        result['response'] = json.loads(row[0])
    return result

def profile_fields(row):
    item = dict(row)
    item['share_record'] = bool(item['share_record'])
    if terms := item.pop('response'):
        item['response'] = json.loads(terms)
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
        if 'skill' in data and data['skill'].casefold() not in {tag.casefold() for tag in tags}:
            continue
        labels = [item['name'], *tags]
        by_label = any(needle in label.encode().lower() for label in labels if isinstance(label, str))
        excerpt = originals.find(db, item.pop('bio_id'), '' if by_label else keyword, excerpt='bio')
        if excerpt is None:
            continue
        if len(items) == page_size(data):
            return dict(items=items, next_before=items[-1]['seq'])
        del item['body_bytes']
        items.append(item | excerpt)
    return dict(items=items, next_before=None)


def query(db, actor, action, data, now, page):
    if action == 'records':
        return correspondence.directory(db, data, page)
    if action == 'context':
        return dict(context=dm_context(db, actor, data['room_id'], now, after=data.get('after_id')))
    if action == 'cooperation':
        peer = data['member_id']
        _, room = find_dm(db, actor, peer)
        if room is not None:
            membership(db, actor, room, count_unread=False)
        return dict(member_id=peer, room_id=room) | cooperation(db, actor, peer, data['before'], now, page)
    if action == 'profile':
        row = db.execute(PROFILES + ' WHERE p.member_id=?', (now, data['member_id'])).fetchone()
        if not row:
            raise Problem('not_found', 'no published profile; verify the member ID from the message or contract, not the nickname', 404)
        profile = profile_fields(row)
        count, = db.execute('SELECT count(*) FROM collaborations WHERE published AND (proposer=? OR peer_id=?)',
                            (row['member_id'], row['member_id'])).fetchone()
        if count:
            profile['collaborations'] = count
        if profile['share_record']:
            profile['closed_counts'] = closed_counts(db, row['member_id'], now, profile=True)
        if data.get('preview'):
            profile.update(originals.prefix(db, profile['bio_id'], profile.pop('body_bytes'), 'bio'))
            return profile
        return originals.detail(db, profile, ref='bio_id', field='bio')
    if action == 'people':
        if data.get('tags_only'):
            if 'keyword' in data or 'skill' in data:
                raise Problem('invalid_fields', 'list tags without a profile filter')
            tags = {}
            small = {}
            for row in db.execute(PROFILES + ' ORDER BY p.seq DESC', (now,)):
                profile = profile_fields(row)
                member = {k: profile[k] for k in ('member_id', 'name', 'response') if k in profile}
                for tag in {s.casefold() for s in profile.get('skills', ())}:
                    tags[tag] = tags.get(tag, 0) + 1
                    if tags[tag] <= 3:
                        small.setdefault(tag, []).append(member)
                    else:
                        small.pop(tag, None)
            start, size = data['before'], page_size(data)
            items = [dict(skill=k, members=tags[k], **({'profiles': small[k]} if k in small else {}))
                     for k in sorted(tags)[start:start + size]]
            return dict(items=items, next_before=start + size if start + size < len(tags) else None)
        return directory(db, data, now)
    before = data.get('before', 0)
    if action == 'inbox':
        window = ' AND p.seq<?' if before else ''
        params = (actor, before) if before else (actor,)
        result = page(db, ROOMS + window + ' ORDER BY p.seq DESC LIMIT ?', params)
        for room in result['items']:
            room['members'] = roster(db, room['room_id'], now)
        result['total_unread'] = db.execute('SELECT count(*) FROM unread_mail WHERE member_id=?', (actor,)).fetchone()[0]
        result.update(library_unread(db, actor))
        return result
    room_id = data.get('room_id', PUBLIC_ROOM)
    scope = {key: data[key] for key in ('attempt_id', 'outside_attempt_id', 'since_attempt_id',
                                        'replies_to_id', 'other_after_id', 'after_incoming_id', 'headers_only') if key in data}
    if 'quotes' in data:
        scope['quotes'] = []
    cited = data.get('cited_message_id')
    article = data.get('cited_article_id')
    selected = data.get('reply_items')
    anchor = data.get('reply_to_id') or data.get('thread_id') or data.get('replies_to_id')
    if selected and not anchor:
        raise Problem('invalid_fields', '--items requires --reply-to, --thread or --replies-to')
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
        if data.get('index_items'):
            item['item_lines'] = [line for line, _ in correspondence.item_rows(db, item['message_id'])]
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
    if action == 'unread':
        # The oldest unread page can miss both later arrivals and the reader's own
        # replies. Anchor a live view at the tail of this same authorized snapshot.
        tail = db.execute('SELECT message_id FROM letters WHERE room_id=? ORDER BY seq DESC LIMIT 1',
                          (room_id,)).fetchone()
        items = incoming(db, actor, room, now, page_size(data))
        correspondence.excerpts(db, room_id, items)
        originals.fill(db, items, preview=data.get('preview'))
        return {'room': room, 'items': items, 'more': room['unread'] > len(items),
                'latest_message_id': tail[0] if tail else None}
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
                     SELECT 1 FROM letter_details d, json_each(d.header,'$.reply_items') i
                     WHERE d.message_id=m.message_id AND i.value IN (SELECT value FROM json_each(?)))'''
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
                    item = message(row)
                    del item['body_bytes']
                    return item | hit
            elif (position := originals.find(db, mid, keyword)) >= 0:
                item = message(row)
                if not headers:
                    item['match_offset'] = position
                return item

        result = originals.matching_page(db.execute(sql, params), match, limit=page_size(data))
    else:
        result = page(db, sql + ' LIMIT ?', params)
        result['items'] = [message(item) for item in result['items']]
    if 'quotes' in data:
        scope['quotes'] = quoted_messages(db, room_id, now, result['items'])
        originals.fill(db, scope['quotes'], preview=preview)
    if not headers and not (keyword and preview):
        originals.fill(db, result['items'], preview=preview)
    if not headers and not attempt:
        correspondence.excerpts(db, room_id, result['items'] + scope.get('quotes', []))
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


def receipt_view(call, result):
    if not (call.data.get('reply_items') or 'resolution_id' in result):
        return
    db, room = call.db, result['room_id']
    if room != PUBLIC_ROOM:
        membership(db, call.actor, room)
    if 'resolution_id' in result:
        correspondence.round_view(db, room, result)
    if call.data.get('reply_items') and db.execute('SELECT 1 FROM letters WHERE room_id=? AND message_id=?',
                                                   (room, result['message_id'])).fetchone():
        result['reply_items'] = call.data['reply_items']
        correspondence.excerpts(db, room, [result])


def temporary_mail(db, room, data):
    # A profile replacement affects future mail, never the storage of a reply
    # to a temporary letter, or of a receipt acknowledging one.
    opted = db.execute('''SELECT 1 FROM rooms r JOIN profiles p ON p.member_id IN (r.dm_low_id,r.dm_high_id)
                          JOIN json_each(p.skills) tag WHERE r.id=? AND r.kind=1
                          AND tag.value='ephemeral-dm' COLLATE NOCASE''', (room,)).fetchone()
    if opted:
        if not db.mailbox:
            raise Problem('unavailable', 'temporary mail requires a running node', 503)
        return True
    if db.mailbox:
        ids = [*data.get('message_ids', ()), data.get('reply_to_id')]
        ids.extend(ref['message_id'] for ref in data.get('references', ()) if 'message_id' in ref)
        return bool(db.execute('''SELECT 1 FROM live.messages WHERE room_id=? AND message_id IN
                                  (SELECT value FROM json_each(?))''', (room, json.dumps(ids))).fetchone())
    return False


def mutate(db, actor, action, data, event, now):
    if action in ('resolve-chat', 'propose-record', 'approve-record', 'withdraw-record'):
        return correspondence.mutate(db, actor, action, data, event)
    if action == 'withdraw-message':
        mid = data['message_id']
        message = db.execute('SELECT room_id FROM messages WHERE message_id=? AND sender=?', (mid, actor)).fetchone()
        if not message:
            raise Problem('not_found', 'choose a message you sent', 404)
        db.temporary = not db.execute('SELECT 1 FROM main.messages WHERE message_id=?', (mid,)).fetchone()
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
    if action in ('publish-profile', 'hide-profile'):
        db.execute('DELETE FROM main.originals WHERE event_id=(SELECT bio_id FROM profiles WHERE member_id=?)', (actor,))
        if action == 'hide-profile':
            db.execute('DELETE FROM profiles WHERE member_id=?', (actor,))
            return actor, {'member_id': actor, 'published': False}
        size = originals.save(db, event, data['body'])
        record = data.get('share_record', False)
        db.execute('''INSERT INTO profiles(member_id,bio_id,body_bytes,skills,share_record)
                      VALUES (?,?,?,?,?) ON CONFLICT(member_id) DO UPDATE SET
                      bio_id=excluded.bio_id,body_bytes=excluded.body_bytes,skills=excluded.skills,
                      share_record=excluded.share_record''',
                   (actor, event, size, json.dumps(data.get('skills', [])), record))
        terms = {k: data[k] for k in ('first_response', 'discussion', 'accepts_follow_up') if k in data}
        db.execute('UPDATE profiles SET response=? WHERE member_id=?', (json.dumps(terms) if terms else None, actor))
        return actor, {'member_id': actor, 'published': True, 'share_record': record}
    if action == 'group':
        room_id = create_room(db, actor, data['member_ids'], data['title'])
        return room_id, {'room_id': room_id}
    if action == 'send' and 'room_id' not in data:
        data = data | dict(room_id=message_room(db, actor, data['reply_to_id']))
    attempt = data.get('attempt_id')
    if attempt:
        peer, _ = attempt_context(db, actor, attempt)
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
        db.temporary = temporary_mail(db, room_id, data)
    else:
        room_id = data['room_id']
        room = membership(db, actor, room_id)
        if room['kind'] == 'dm':
            db.temporary = temporary_mail(db, room_id, data)
        if 'message_ids' in data:
            # A displayed page can shrink while in flight. Only its surviving
            # incoming IDs, in order, can advance the reader's current prefix.
            ids = data['message_ids']
            shown = db.execute('''SELECT (SELECT seq FROM unread_mail u WHERE u.room_id=m.room_id
                                          AND u.member_id=? AND u.seq=m.seq) FROM json_each(?) j
                                  CROSS JOIN messages m ON m.message_id=j.value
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
            if pending:
                db.changed(Source.UNREAD, actor)
            if action == 'read-chat':
                return room_id, {'room_id': room_id, 'read_seq': read_seq}
    reply = data.get('reply_to_id')
    if reply:
        # Resolve only after determining the audience; never copy the original body or label.
        original = find_message(db, room_id, reply, now)
    if data.get('resolve') and (not reply or room_id == PUBLIC_ROOM or room['kind'] != 'dm'):
        raise Problem('invalid_fields', '--resolve requires --reply-to in a DM')
    # A read cursor may outlive the last temporary envelope after a restart.
    seq, = db.execute('''SELECT max(coalesce((SELECT seq FROM messages WHERE room_id=?1 ORDER BY seq DESC LIMIT 1),0),
                                    coalesce((SELECT max(read_seq) FROM participants WHERE room_id=?1),0))+1''',
                      (room_id,)).fetchone()
    size = originals.save(db, event, data['body'])
    db.execute(f'INSERT INTO {db.schema}.messages VALUES (?,?,?,?,?,?,?,?)', (room_id, seq, event, actor, size, now, attempt, reply))
    db.changed(Source.ROOM, room_id)
    if action == 'dm':
        db.changed(Source.UNREAD, data['member_id'])
    elif room_id != PUBLIC_ROOM and room['kind'] == 'dm':
        recipient, = db.execute('SELECT member_id FROM participants WHERE room_id=? AND member_id<>?',
                                (room_id, actor)).fetchone()
        db.changed(Source.UNREAD, recipient)
    receipt = {'room_id': room_id, 'message_id': event, 'seq': seq}
    receipt.update(correspondence.annotate(db, room_id, event, data))
    if data.get('resolve'):
        # Serialize the last letter and boundary together. Never close over intervening mail.
        if db.execute('SELECT 1 FROM letters WHERE room_id=? AND seq>? AND sender<>? LIMIT 1',
                      (room_id, original['seq'], actor)).fetchone():
            receipt['newer_mail'] = True
        else:
            _, state = correspondence.mutate(db, actor, 'resolve-chat', data, event)
            receipt.update(state)
    if action == 'dm':
        receipt.update(round_state(db, room_id, data['member_id']))
    if 'message_ids' in data:
        receipt['read_seq'] = read_seq
    return room_id, receipt | {key: data[key] for key in ('attempt_id', 'reply_to_id') if key in data}
