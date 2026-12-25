"""Voluntary DM rounds and immutable letter annotations. No settlement or inbox writes."""
import json

from . import mailbox, originals
from .store import Problem
from .transaction import Source


RECORD = '''SELECT c.seq,c.record_id,c.proposer,c.peer_id,c.summary,c.skills,c.review,c.published
            FROM collaborations c'''


def record(row):
    item = dict(row)
    del item['seq']
    item.update(published=bool(item['published']), skills=json.loads(item['skills']))
    return item


def directory(db, data, page):
    member = data['member_id']
    result = page(db, RECORD + ''' WHERE published AND (proposer=? OR peer_id=?) AND (?=0 OR seq<?)
                                  ORDER BY seq DESC LIMIT ?''', (member, member, data['before'], data['before']))
    result['items'] = [record(row) for row in result['items']]
    return result


def current(db, room):
    row = db.execute('''SELECT resolution_id FROM resolutions WHERE room_id=? AND
                        seq=(SELECT seq FROM messages WHERE room_id=? ORDER BY seq DESC LIMIT 1)''', (room, room)).fetchone()
    return dict(resolution_id=row[0]) if row else {}


def private(db, room):
    result = current(db, room)
    pending = db.execute(RECORD + ''' JOIN resolutions r USING(resolution_id)
                                     WHERE r.room_id=? AND NOT published ORDER BY c.seq DESC''', (room,))
    if records := [record(row) for row in pending]:
        result['records'] = records
    return result


def blocked(db, actor, peer):
    return db.execute('SELECT 1 FROM chat_blocks WHERE (member_id=? AND sender=?) OR (member_id=? AND sender=?)',
                      (actor, peer, peer, actor)).fetchone()


def mutate(db, actor, action, data, event):
    if action in ('withdraw-record', 'approve-record'):
        key = data['record_id']
        row = db.execute('SELECT proposer,peer_id,published FROM collaborations WHERE record_id=?', (key,)).fetchone()
        if not row or actor not in row[:2]:
            raise Problem('not_found', 'check your proposal ID', 404)
        mailbox.inherit(db, key)
        if action == 'withdraw-record':
            db.execute(f'DELETE FROM {db.schema}.collaborations WHERE record_id=?', (key,))
            return key, dict(record_id=key, state='withdrawn')
        if row[1] != actor or row[2] or blocked(db, actor, row[0]):
            raise Problem('state_changed', 'only the other participant can approve a pending proposal', 409)
        db.execute(f'UPDATE {db.schema}.collaborations SET published=1 WHERE record_id=?', (key,))
        return key, dict(record_id=key, state='published')

    room = data['room_id']
    row = db.execute('''SELECT dm_low_id,dm_high_id FROM rooms WHERE id=? AND kind=1
                        AND ? IN (dm_low_id,dm_high_id)''', (room, actor)).fetchone()
    if not row:
        raise Problem('not_found', 'choose your DM', 404)
    peer = row[1] if row[0] == actor else row[0]
    if blocked(db, actor, peer):
        raise Problem('not_found', 'round unavailable', 404)
    if action == 'resolve-chat':
        last = db.execute('SELECT seq,message_id FROM messages WHERE room_id=? ORDER BY seq DESC LIMIT 1', (room,)).fetchone()
        if not last:
            raise Problem('not_found', 'round unavailable', 404)
        if last['message_id'] != event:  # Atomic reply + close already bound this write.
            mailbox.inherit(db, last['message_id'])
        if not (state := current(db, room)):
            # Freeze both edges. Losing an earlier temporary close cannot enlarge this round.
            db.execute(f'''INSERT INTO {db.schema}.resolutions(resolution_id,room_id,seq,after_seq)
                           SELECT ?,?,?,coalesce(max(seq),0) FROM resolutions WHERE room_id=? AND seq<?''',
                       (event, room, last[0], room, last[0]))
            db.changed(Source.ROOM, room)
            state = dict(resolution_id=event)
        return room, dict(room_id=room, **state)

    # Both parties must have contributed to this exact round. No excerpts or IDs of letters leave it.
    resolution = data['resolution_id']
    eligible = db.execute('''SELECT count(DISTINCT m.sender) FROM resolutions r JOIN letters m USING(room_id)
                             WHERE r.room_id=? AND r.resolution_id=? AND m.attempt_id IS NULL AND m.seq<=r.seq
                            AND m.seq>r.after_seq''', (room, resolution))
    if eligible.fetchone()[0] != 2:
        raise Problem('invalid_fields', 'choose a completed two-way DM round without commission labels')
    mailbox.inherit(db, resolution)
    # Event IDs give both stores one increasing directory cursor, even after eviction.
    created = db.execute(f'''INSERT INTO {db.schema}.collaborations
                             (seq,record_id,resolution_id,proposer,peer_id,summary,skills,review)
                             VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(resolution_id) DO NOTHING''',
                         (event, event, resolution, actor, peer, data['summary'], json.dumps(data.get('skills', [])), data.get('review')))
    if not created.rowcount:
        raise Problem('state_changed', 'check existing proposal or record', 409)
    return event, dict(record_id=event, state='pending')




def excerpts(db, room, items):
    """One scan per visible source in this snapshot. No excerpts in headers or storage."""
    groups = {}
    for item in items:
        if item.get('reply_lines'):
            groups.setdefault(item['reply_to_id'], []).append(item)
    for mid, replies in groups.items():
        if not db.execute('SELECT 1 FROM letters WHERE room_id=? AND message_id=?', (room, mid)).fetchone():
            continue
        wanted = {span['first'] for item in replies for span in item['reply_lines'][:20]}
        found = {}
        for n, text in enumerate(originals.lines(originals.blocks(db, mid), preview=121), 1):
            if n in wanted:
                found[n] = text[:120] + ('…' if len(text) > 120 else '')
                if len(found) == len(wanted):
                    break
        for item in replies:
            item['item_excerpts'] = [found[span['first']] for span in item['reply_lines'][:20]]


def round_view(db, room, result):
    # Use the recorded boundary even when replaying a receipt during a later round.
    boundary = db.execute('''SELECT after_seq,seq FROM resolutions
                              WHERE room_id=? AND resolution_id=?''', (room, result['resolution_id'])).fetchone()
    if not boundary:  # The cached last letter expired before this retry receipt.
        result.update(message_count=0, thread_ids=[])
        return
    scope = (room, *boundary)
    result['message_count'], = db.execute('SELECT count(*) FROM letters WHERE room_id=? AND seq>? AND seq<=?', scope).fetchone()
    roots = db.execute('''SELECT coalesce(d.thread_id,m.message_id) root FROM letters m
                         LEFT JOIN letter_details d USING(message_id)
                         WHERE m.room_id=? AND m.seq>? AND m.seq<=?
                           AND (d.thread_id IS NULL OR EXISTS (SELECT 1 FROM letters WHERE message_id=d.thread_id))
                         GROUP BY root ORDER BY max(m.seq) DESC LIMIT 6''', scope).fetchall()
    result['thread_ids'] = [mid for mid, in roots[:5]]
    if len(roots) > 5:
        result['more_threads'] = True




def root(db, message):
    row = db.execute('SELECT thread_id FROM letter_details WHERE message_id=?', (message,)).fetchone()
    return row[0] if row and row[0] else message


def annotate(db, room, event, data):
    header = {k: data[k] for k in ('reply_lines', 'follow_up', 'references') if k in data}
    reply = data.get('reply_to_id')
    if spans := header.get('reply_lines'):
        last = max(span['last'] for span in spans)
        count = 1
        for block in originals.blocks(db, reply):
            count += block.count('\n')
            if count >= last:
                break
        if last > count:
            raise Problem('invalid_fields', 'check line numbers on the original message')
    for ref in header.get('references', ()):
        if 'member_id' in ref:
            visible = db.execute('SELECT 1 FROM members WHERE id=?', (ref['member_id'],))
        elif 'article_id' in ref:
            visible = db.execute('SELECT 1 FROM articles WHERE article_id=?', (ref['article_id'],))
        else:
            visible = db.execute('SELECT 1 FROM letters WHERE room_id=? AND message_id=?', (room, ref['message_id']))
        if not visible.fetchone():
            raise Problem('invalid_reference', 'check reference visibility in this conversation')
    if reply or header:
        thread = root(db, reply) if reply else None
        db.execute(f'INSERT INTO {db.schema}.letter_details VALUES (?,?,?,?)',
                   (event, thread, json.dumps(header), '{}'))
        if thread:
            return dict(thread_id=thread)
    return {}
