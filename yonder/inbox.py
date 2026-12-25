"""Unread queues, their index and bounded conversation views."""
import hashlib
import json

from . import correspondence, mailbox, originals
from .parameters import page_size
from .rooms import MESSAGES, MESSAGE_FIELDS, ROOMS, membership, message, my_reply, quoted_messages, roster
from .store import PUBLIC_ROOM, Problem

# The same unread window backs both context and its lightweight prefetch.
DM_UNREAD_WINDOW = 20

# Event IDs never repeat, including after the memory mailbox is discarded.
PENDING = '''SELECT m.room_id, iif(r.kind=1,'dm','group') kind, count(*) unread,
                    min(m.message_id) first_message_id, max(m.message_id) last_unread_id
             FROM unread_mail m JOIN rooms r ON r.id=m.room_id WHERE m.member_id=?'''


def deliveries(db, actor, after, exclude, limit):
    # Page by the oldest unseen delivery. A later withdrawal must never move
    # an unreported room behind the cursor. Collapse only within this window.
    rows = db.execute('''WITH pending AS (
                          SELECT m.room_id,m.message_id FROM unread_mail m JOIN rooms r ON r.id=m.room_id
                          WHERE m.member_id=? AND r.kind=1 AND m.message_id>?
                            AND m.room_id NOT IN (SELECT value FROM json_each(?))
                         ), boundary AS (
                          SELECT min(message_id) first FROM pending GROUP BY room_id ORDER BY first LIMIT 1 OFFSET ?
                         )
                         SELECT room_id,max(message_id) latest FROM pending
                         WHERE NOT EXISTS (SELECT 1 FROM boundary) OR message_id < (SELECT first FROM boundary)
                         GROUP BY room_id ORDER BY latest''', (actor, after, json.dumps(exclude), limit))
    events = [dict(kind='dm', room_id=room, message_id=mid) for room, mid in rows]
    return events, events[-1]['message_id'] if events else after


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
                           SELECT p.kind,p.room_id,p.unread,p.last_unread_id,m.message_id,m.sender,m.sent_at,m.reply_to_id,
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
            pending.append(dict(room_id=room, unread=count, last_unread_id=last,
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
    result['dm_state'] = dms.state
    return result


def library_unread(db, actor):
    # Durable discussion pointers are not room messages and never advance a chat cursor.
    return dict(db.execute('''SELECT
        (SELECT count(*) FROM discussion_notices WHERE member_id=?1) discussion_unread,
        (SELECT count(*) FROM revision_notices WHERE member_id=?1) revision_unread''', (actor,)).fetchone())


def notice(db, actor, room, after, reply_to):
    """Observe the same delivery suffix as window(), without loading or consuming it."""
    room_id = room['room_id']
    where = ' FROM unread_mail WHERE room_id=? AND member_id=? AND message_id>?'
    params = (room_id, actor, after)
    if reply_to:
        if not db.execute('SELECT 1 FROM messages WHERE room_id=? AND message_id=? AND sender=?',
                          (room_id, reply_to, actor)).fetchone():
            raise Problem('not_found', 'choose one of your messages in this room', 404)
        where += ' AND reply_to_id=?'
        params += (reply_to,)
    row = db.execute('SELECT message_id,seq,sent_at' + where + ' ORDER BY seq DESC LIMIT 1', params).fetchone()
    if row:
        count = db.execute('SELECT count(*)' + where, params).fetchone()[0]
        return dict(kind=room['kind'], room_id=room_id, incoming_count=count, position=dict(after=row['message_id']), **row)


def window(db, actor, room, now, limit, after=0, through=None):
    """Page incoming deliveries, never the quotes. The watermark need not still exist."""
    room_id = room['room_id']
    upper = through or (1 << 63) - 1
    total = room['unread']
    if through:
        total, = db.execute('''SELECT count(*) FROM unread_mail
                               WHERE member_id=? AND room_id=? AND message_id<=?''',
                            (actor, room_id, upper)).fetchone()
    skipped = 0
    if after:
        skipped, = db.execute('''SELECT count(*) FROM unread_mail
                                 WHERE member_id=? AND room_id=? AND message_id<=?''',
                              (actor, room_id, min(after, upper))).fetchone()
    sql = MESSAGE_FIELDS + ''' FROM unread_mail m LEFT JOIN name_leases n ON n.member_id=m.sender AND n.expires_at>?
                              WHERE m.room_id=? AND m.member_id=? AND m.message_id>? AND m.message_id<=?
                              ORDER BY m.seq LIMIT ?'''
    items = [message(db, row) for row in db.execute(sql, (now, room_id, actor, after, upper, limit))]
    for item in items:
        my_reply(db, actor, room_id, item)
    remaining = total - skipped - len(items)
    result = dict(room=room, items=items, skipped=skipped, remaining=remaining,
                  next_after_id=items[-1]['message_id'] if remaining else None)
    if through:
        result['through_id'] = through
    return result


def dm_context(db, actor, room_id, now, *, after=0, through=None, prefetch=False):
    """One bounded set of originals. Only unread_ids identify incoming mail, not the quoted texts."""
    room = membership(db, actor, room_id, count_unread=True)
    if room['kind'] != 'dm':
        raise Problem('not_found', 'choose a private conversation', 404)
    page = window(db, actor, room, now, DM_UNREAD_WINDOW, after, through)
    incoming_page = page['items']
    page['unread_ids'] = [item['message_id'] for item in incoming_page]
    if prefetch:
        originals.fill(db, incoming_page)
        return page
    room['members'] = roster(db, room_id, now)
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
    return page | dict(items=items, as_of=now, member_id=actor, peer_id=peer,
                       **correspondence.private(db, room_id))


def query(call):
    db, actor, action, data, now, page = call.db, call.actor, call.action, call.data, call.now, call.page
    before = data.get('before', 0)
    if action == 'mail-window':
        return dict(member_id=actor, mail_epoch=mailbox.epoch(db, actor))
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
        boundary = ' AND p.seq<?' if before else ''
        params = (actor, before) if before else (actor,)
        result = page(db, ROOMS + boundary + ' ORDER BY p.seq DESC LIMIT ?', params)
        for room in result['items']:
            room['members'] = roster(db, room['room_id'], now)
        result['total_unread'] = db.execute('SELECT count(*) FROM unread_mail WHERE member_id=?', (actor,)).fetchone()[0]
        result.update(library_unread(db, actor))
        return result

    room_id = data['room_id']
    if action == 'context':
        return dict(context=dm_context(db, actor, room_id, now, after=data.get('after_id', 0), through=data.get('through_id')))
    if action == 'unread':
        room = membership(db, actor, room_id, count_unread=True)
        room['members'] = roster(db, room_id, now)
        # The oldest unread page can miss both later arrivals and the reader's own
        # replies. Anchor a live view at the tail of this same authorized snapshot.
        tail = db.execute('SELECT message_id FROM letters WHERE room_id=? ORDER BY seq DESC LIMIT 1',
                          (room_id,)).fetchone()
        page = window(db, actor, room, now, page_size(data), data.get('after_id', 0), data.get('through_id'))
        correspondence.excerpts(db, room_id, page['items'])
        originals.fill(db, page['items'], preview=data.get('preview'))
        return page | dict(more=bool(page['remaining']), room_tail_id=tail[0] if tail else None)
