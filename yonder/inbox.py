"""Unread queues, their index and bounded conversation views."""
import hashlib
import json

from . import correspondence, originals
from . import post
from .parameters import page_size
from .rooms import MESSAGES, MESSAGE_FIELDS, ROOMS, membership, message, roster
from .store import public_stream, Problem

# The same unread window backs both context and its lightweight prefetch.
DM_UNREAD_WINDOW = 20

PENDING = '''SELECT m.room_id, iif(r.kind=1,'dm','group') kind, count(*) unread,
                    min(m.message_id) first_message_id, max(m.message_id) last_unread_id
             FROM notifications m JOIN streams r ON r.id=m.room_id WHERE m.member_id=?'''


def deliveries(db, actor, after, exclude, limit):
    # Page by oldest unseen delivery. Collapse rooms only within this window.
    rows = db.execute('''WITH pending AS (
                          SELECT m.room_id,m.message_id FROM notifications m JOIN streams r ON r.id=m.room_id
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


def last_self(db, actor):
    return db.execute(f'SELECT max(message_id) FROM ({post.ARCHIVE}) WHERE unread', (actor,)).fetchone()[0]


def snapshot(db, actor, now, data):
    result = dict(chat=preview(db, actor, 0))
    if 'context_room_id' in data:
        result['context'] = dm_context(db, actor, data['context_room_id'], now, prefetch=True)
    return result


def preview(db, actor, limit, before=None):
    public = []
    for row in db.execute('''SELECT m.message_id seq,m.message_id,m.sender,coalesce(n.name,m.sender) name,m.sent_at,m.body_bytes
        FROM space_letters m JOIN identities n ON n.id=m.sender WHERE m.space_id=?
        AND m.sender NOT IN (SELECT sender FROM blocked WHERE member_id=?)
        AND m.message_id<? ORDER BY m.message_id DESC LIMIT ?''', (public_stream(db), actor, before or (1 << 63) - 1, limit)):
        item = message(db, row)
        originals.preview(db, item, 100)
        public.append(item)
    counts = {'dm': 0, 'group': 0}
    result = {'public': public, 'room_id': public_stream(db), 'unread': counts, **library_unread(db, actor)}
    if result['revision_unread']:
        result['first_revision_id'], = db.execute('SELECT max(revision_id) FROM unread_links WHERE member_id=?',
                                                  (actor,)).fetchone()
    dms = UnreadDMs()
    rooms = db.execute(f'''WITH pending AS ({PENDING} GROUP BY m.room_id)
                           SELECT p.kind,p.room_id,p.unread,p.last_unread_id,m.message_id,m.sender,m.sent_at
                           FROM pending p JOIN letters m ON m.message_id=p.first_message_id
                           ORDER BY p.room_id''', (actor,))
    for kind, room, count, last, message_id, sender, sent_at in rooms:
        if kind == 'dm':
            dms.add(room, count, message_id, last)
            pending = result.setdefault('pending_dms', [])
        else:
            counts['group'] += count
            pending = result.setdefault('pending_groups', [])
        if len(pending) < 5:
            pending.append(dict(room_id=room, unread=count, last_unread_id=last,
                                message_id=message_id, sender=sender, sent_at=sent_at))
    count, own = post.pending(db, actor)
    if count:
        counts['self'] = count
        result['pending_self'] = own
    counts['dm'] = dms.count
    result['dm_state'] = dms.state
    return result


def library_unread(db, actor):
    count, = db.execute('SELECT count(*) FROM unread_links WHERE member_id=?', (actor,)).fetchone()
    return dict(revision_unread=count)


def notice(db, actor, room, after):
    """Observe the same delivery suffix as window(), without loading or consuming it."""
    room_id = room['room_id']
    where = ' FROM notifications WHERE room_id=? AND member_id=? AND message_id>?'
    params = (room_id, actor, after)
    row = db.execute('SELECT message_id,seq,sent_at' + where + ' ORDER BY seq DESC LIMIT 1', params).fetchone()
    if row:
        count = db.execute('SELECT count(*)' + where, params).fetchone()[0]
        return dict(kind=room['kind'], room_id=room_id, incoming_count=count, position=dict(after=row['message_id']), **row)


def window(db, actor, room, limit, after=0, through=None):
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
    sql = MESSAGE_FIELDS + ''' FROM unread_mail m JOIN identities n ON n.id=m.sender
                              WHERE m.room_id=? AND m.member_id=? AND m.message_id>? AND m.message_id<=?
                              ORDER BY m.seq LIMIT ?'''
    items = [message(db, row) for row in db.execute(sql, (room_id, actor, after, upper, limit))]
    remaining = total - skipped - len(items)
    result = dict(room=room, items=items, skipped=skipped, remaining=remaining,
                  next_after_id=items[-1]['message_id'] if remaining else None)
    if through:
        result['through_id'] = through
    return result


def dm_context(db, actor, room_id, now, *, after=0, through=None, prefetch=False):
    """Open one unread window; prefetch omits the roster and private round state."""
    room = membership(db, actor, room_id, count_unread=True)
    if room['kind'] != 'dm':
        raise Problem('not_found', 'choose a private conversation', 404)
    page = window(db, actor, room, DM_UNREAD_WINDOW, after, through)
    originals.fill(db, page['items'])
    if prefetch:
        return page
    room['members'] = roster(db, room_id)
    peer, = (m['member_id'] for m in room['members'] if m['member_id'] != actor)
    return page | dict(as_of=now, member_id=actor, peer_id=peer,
                       **correspondence.current(db, room_id))


def query(call):
    db, actor, action, data, page = call.db, call.actor, call.action, call.data, call.page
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
        boundary = " AND (a.history_policy<>'public' OR i.owner_u=?1 OR i.notification_policy='readers')"
        if before:
            boundary += ' AND p.seq<?'
        params = (actor, before) if before else (actor,)
        result = page(db, ROOMS + boundary + ' ORDER BY p.seq DESC LIMIT ?', params)
        for room in result['items']:
            room['muted'] = bool(room['muted'])
            room['members'] = roster(db, room['room_id'])
        result['total_unread'] = db.execute('SELECT count(*) FROM notifications WHERE member_id=?', (actor,)).fetchone()[0]
        result.update(library_unread(db, actor))
        return result

    room_id = data['room_id']
    if action == 'unread':
        room = membership(db, actor, room_id, count_unread=True)
        room['members'] = roster(db, room_id)
        # The oldest unread page can miss both later arrivals and the reader's own
        # replies. Anchor a live view at the tail of this same authorized snapshot.
        tail = db.execute('SELECT message_id FROM letters WHERE room_id=? ORDER BY seq DESC LIMIT 1',
                          (room_id,)).fetchone()
        page = window(db, actor, room, page_size(data), data.get('after_id', 0), data.get('through_id'))
        originals.fill(db, page['items'], preview=data.get('preview'))
        return page | dict(more=bool(page['remaining']), room_tail_id=tail[0] if tail else None)
