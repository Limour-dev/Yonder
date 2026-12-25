"""Unread queues, their index and bounded conversation views."""
import hashlib
import json

from . import correspondence, originals
from .codes import ACTION
from .parameters import page_size
from .rooms import (MESSAGES, MESSAGE_FIELDS, ROOMS, find_message, membership, message, my_reply, quoted_messages, roster)
from .store import PUBLIC_ROOM, Problem
from .transaction import Source

# The same unread window backs both context and its lightweight prefetch.
DM_UNREAD_WINDOW = 20

# Event IDs never repeat, including after the memory mailbox is discarded.
PENDING = '''SELECT m.room_id, iif(r.kind=1,'dm','group') kind, count(*) unread,
                    min(m.message_id) first_message_id, max(m.message_id) latest_message_id
             FROM unread_mail m JOIN rooms r ON r.id=m.room_id WHERE m.member_id=?'''


def deliveries(db, actor, after, exclude, limit):
    # Unmuting makes old mail deliverable at the unblock event, not its original ID.
    # Each event belongs to exactly one DM, so LIMIT cannot split a cursor tie.
    return db.execute('''WITH restored AS (
        SELECT object_id AS sender,max(id) AS resumed FROM events
        WHERE actor=? AND action=? AND id>? GROUP BY object_id
    ) SELECT m.room_id,max(m.message_id) AS latest,
             max(max(m.message_id,coalesce(r.resumed,0))) AS position
      FROM unread_mail m JOIN rooms c ON c.id=m.room_id LEFT JOIN restored r USING(sender)
      WHERE m.member_id=? AND c.kind=1 AND (m.message_id>? OR r.resumed IS NOT NULL)
        AND m.room_id NOT IN (SELECT value FROM json_each(?))
      GROUP BY m.room_id ORDER BY position LIMIT ?''',
                      (actor, ACTION['unblock'], after, actor, after, json.dumps(exclude), limit))


class UnreadDMs:
    """One identity for the ordered set of pending DM windows, not the visible shortcuts."""
    def __init__(self):
        self.count = 0
        self.digest = hashlib.sha256()

    def add(self, room, count, first, last):
        self.count += count
        self.digest.update(f'{room}:{first}:{last}:{count};'.encode())

    @property
    def state(self):
        return self.digest.hexdigest()


def dm_summary(db, actor):
    summary = UnreadDMs()
    for room, _, count, first, last in db.execute(PENDING + ' AND r.kind=1 GROUP BY m.room_id ORDER BY m.room_id', (actor,)):
        summary.add(room, count, first, last)
    return summary


def snapshot(db, actor, now, data):
    result = dict(chat=preview(db, actor, now, 0))
    if 'context_room_id' in data:
        result['context'] = dm_context(db, actor, data['context_room_id'], now, prefetch=True)
    return result


def preview(db, actor, now, limit):
    public = []
    for row in db.execute(MESSAGES + ''' AND m.sender NOT IN (SELECT sender FROM chat_blocks WHERE member_id=?)
                           ORDER BY m.seq DESC LIMIT ?''', (now, PUBLIC_ROOM, actor, limit)):
        item = message(db, row)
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
    dms = UnreadDMs()
    rooms = db.execute(f'''WITH pending AS ({PENDING} GROUP BY m.room_id)
                           SELECT p.kind,p.room_id,p.unread,p.latest_message_id,m.message_id,m.sender,m.sent_at,m.reply_to_id,
                                  (SELECT json_array_length(header,'$.reply_lines') FROM letter_details
                                   WHERE message_id=m.message_id)
                           FROM pending p JOIN messages m ON m.message_id=p.first_message_id
                           ORDER BY p.room_id''', (actor,))
    for kind, room, count, last, message_id, sender, sent_at, reply, cited in rooms:
        if kind == 'dm':
            dms.add(room, count, message_id, last)
            pending = result.setdefault('pending_dms', [])
        else:
            counts['group'] += count
            pending = result.setdefault('pending_groups', [])
        if len(pending) < 5:
            pending.append(dict(room_id=room, unread=count, latest_message_id=last,
                                message_id=message_id, sender=sender, sent_at=sent_at))
            if reply:
                pending[-1]['reply_to_id'] = reply
            if cited:
                pending[-1]['reply_item_count'] = cited
            my_reply(db, actor, room, pending[-1])
            if kind == 'dm':
                pending[-1]['unanswered'], = db.execute('''SELECT count(*) FROM unread_mail u
                    WHERE u.member_id=? AND u.room_id=? AND NOT EXISTS (
                        SELECT 1 FROM letters m WHERE m.room_id=u.room_id AND m.reply_to_id=u.message_id
                        AND m.sender=u.member_id)''', (actor, room)).fetchone()
    counts['dm'] = dms.count
    if dms.count:
        result['dm_event'] = dms.state
    return result


def library_unread(db, actor):
    # Durable discussion pointers are not room messages and never advance a chat cursor.
    return dict(db.execute('''SELECT
        (SELECT count(*) FROM discussion_notices WHERE member_id=?1) discussion_unread,
        (SELECT count(*) FROM revision_notices WHERE member_id=?1) revision_unread''', (actor,)).fetchone())


def incoming(db, actor, room, now, limit):
    sql = MESSAGE_FIELDS + ''' FROM unread_mail m LEFT JOIN name_leases n ON n.member_id=m.sender AND n.expires_at>?
                              WHERE m.room_id=? AND m.member_id=? AND m.seq>? ORDER BY m.seq LIMIT ?'''
    items = [message(db, row) for row in db.execute(sql, (now, room['room_id'], actor, room['read_seq'], limit))]
    for item in items:
        my_reply(db, actor, room['room_id'], item)
    return items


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
    incoming_page = incoming(db, actor, room | {'read_seq': cursor}, now, DM_UNREAD_WINDOW)
    unread = [item['message_id'] for item in incoming_page]
    remaining = room['unread'] - skipped - len(unread)
    # Read only this prefix and the originals it directly quotes. A later
    # outgoing letter matters as a fact, not as another body to download.
    latest_sent, = db.execute('SELECT max(seq) FROM letters WHERE room_id=? AND sender=?',
                              (room_id, actor)).fetchone()
    for item in incoming_page:
        item['sent_later'] = latest_sent is not None and latest_sent > item['seq']
    items = incoming_page + quoted_messages(db, room_id, now, incoming_page)
    items.sort(key=lambda item: item['seq'])
    correspondence.excerpts(db, room_id, incoming_page)
    originals.fill(db, items)
    peer, = (m['member_id'] for m in room['members'] if m['member_id'] != actor)
    return dict(room=room, items=items, as_of=now, member_id=actor, peer_id=peer,
                unread_ids=unread, skipped=skipped, remaining=remaining, next_after_id=unread[-1] if remaining else None,
                **correspondence.private(db, room_id))


def query(db, actor, action, data, now, page):
    before = data.get('before', 0)
    if action == 'pending-mail':
        sql, params = PENDING, [actor]
        if before:
            sql += ' AND m.room_id<?'
            params.append(before)
        if 'kind' in data:
            sql += ' AND r.kind=?'
            params.append(1 if data['kind'] == 'dm' else 2)
        return page(db, sql + ' GROUP BY m.room_id ORDER BY m.room_id DESC LIMIT ?', params, cursor='room_id')
    if action == 'inbox':
        window = ' AND p.seq<?' if before else ''
        params = (actor, before) if before else (actor,)
        result = page(db, ROOMS + window + ' ORDER BY p.seq DESC LIMIT ?', params)
        for room in result['items']:
            room['members'] = roster(db, room['room_id'], now)
        result['total_unread'] = db.execute('SELECT count(*) FROM unread_mail WHERE member_id=?', (actor,)).fetchone()[0]
        result.update(library_unread(db, actor))
        return result

    room_id = data['room_id']
    if action == 'context':
        return dict(context=dm_context(db, actor, room_id, now, after=data.get('after_id')))
    if action == 'unread':
        room = membership(db, actor, room_id, count_unread=True)
        room['members'] = roster(db, room_id, now)
        # The oldest unread page can miss both later arrivals and the reader's own
        # replies. Anchor a live view at the tail of this same authorized snapshot.
        tail = db.execute('SELECT message_id FROM letters WHERE room_id=? ORDER BY seq DESC LIMIT 1',
                          (room_id,)).fetchone()
        items = incoming(db, actor, room, now, page_size(data))
        correspondence.excerpts(db, room_id, items)
        originals.fill(db, items, preview=data.get('preview'))
        return {'room': room, 'items': items, 'more': room['unread'] > len(items),
                'latest_message_id': tail[0] if tail else None}


def acknowledge(db, actor, room, ids):
    room_id = room['room_id']
    # Only surviving IDs from a displayed page can advance its unread prefix.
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
    if not pending:
        return room['read_seq']
    db.execute('UPDATE participants SET read_seq=? WHERE room_id=? AND member_id=?',
               (pending[-1], room_id, actor))
    db.changed(Source.UNREAD, actor)
    return pending[-1]
