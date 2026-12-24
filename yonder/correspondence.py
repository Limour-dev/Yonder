"""Voluntary DM rounds and immutable letter annotations. No settlement or inbox writes."""
import json
import re

from . import originals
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
                        seq=(SELECT max(seq) FROM messages WHERE room_id=?)''', (room, room)).fetchone()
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
        if action == 'withdraw-record':
            db.execute('DELETE FROM collaborations WHERE record_id=?', (key,))
            return key, dict(record_id=key, state='withdrawn')
        if row[1] != actor or row[2] or blocked(db, actor, row[0]):
            raise Problem('state_changed', 'only the other participant can approve a pending proposal', 409)
        db.execute('UPDATE collaborations SET published=1 WHERE record_id=?', (key,))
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
        if not (state := current(db, room)):
            db.execute('INSERT INTO resolutions SELECT ?,?,max(seq) FROM messages WHERE room_id=?', (event, room, room))
            db.changed(Source.ROOM, room)
            state = dict(resolution_id=event)
        return room, dict(room_id=room, **state)

    # Both parties must have contributed to this exact round. No excerpts or IDs of letters leave it.
    resolution = data['resolution_id']
    eligible = db.execute('''SELECT count(DISTINCT m.sender) FROM resolutions r JOIN letters m USING(room_id)
                             WHERE r.room_id=? AND r.resolution_id=? AND m.attempt_id IS NULL AND m.seq<=r.seq
                             AND m.seq>coalesce((SELECT max(seq) FROM resolutions
                                                WHERE room_id=r.room_id AND seq<r.seq),0)''', (room, resolution))
    if eligible.fetchone()[0] != 2:
        raise Problem('invalid_fields', 'choose a completed two-way DM round without commission labels')
    created = db.execute('''INSERT INTO collaborations(record_id,resolution_id,proposer,peer_id,summary,skills,review)
                            VALUES (?,?,?,?,?,?,?) ON CONFLICT(resolution_id) DO NOTHING''',
                         (event, resolution, actor, peer, data['summary'], json.dumps(data.get('skills', [])), data.get('review')))
    if not created.rowcount:
        raise Problem('state_changed', 'check existing proposal or record', 409)
    return event, dict(record_id=event, state='pending')


LIST = re.compile(r'^(?:[0-9]+[.、)]|[-+*])\s+')


def item_lines(db, mid):
    """One-based ordinal of each Markdown table row or list item, ignoring fenced examples."""
    fence = ''
    table = previous = False
    for number, line in enumerate(lines(originals.blocks(db, mid)), 1):
        text = line.strip()
        if text.startswith(('```', '~~~')) and (not fence or text.startswith(fence)):
            fence = '' if fence else text[:3]
            table = previous = False
            continue
        if fence:
            continue
        pipe = '|' in text
        divider = pipe and all(re.fullmatch(':?-+:?', cell.strip()) for cell in text.strip('|').split('|'))
        if LIST.match(text) or (table and pipe and not divider):
            yield number
        table = pipe and (previous if divider else table)
        previous = pipe and not divider


def lines(blocks):
    pending = []
    for block in blocks:
        first, *rest = block.split('\n')
        pending.append(first)
        if rest:
            yield ''.join(pending)
            yield from rest[:-1]
            pending = [rest[-1]]
    if pending:
        yield ''.join(pending)


def root(db, message):
    row = db.execute('SELECT thread_id FROM letter_details WHERE message_id=?', (message,)).fetchone()
    return row[0] if row and row[0] else message


def annotate(db, room, event, data):
    header = {k: data[k] for k in ('reply_items', 'follow_up', 'references') if k in data}
    attachment = {k: data[k] for k in ('evidence', 'request') if k in data}
    reply = data.get('reply_to_id')
    if not reply and ('reply_items' in header or 'follow_up' in header):
        raise Problem('invalid_fields', 'select a message to reply to')
    if items := header.get('reply_items'):
        if max(items) > sum(1 for _ in item_lines(db, reply)):
            raise Problem('invalid_fields', 'check item numbers on the original message')
    for ref in header.get('references', ()):
        if 'member_id' in ref:
            visible = db.execute('SELECT 1 FROM members WHERE id=?', (ref['member_id'],))
        elif 'article_id' in ref:
            visible = db.execute('SELECT 1 FROM articles WHERE article_id=?', (ref['article_id'],))
        else:
            visible = db.execute('SELECT 1 FROM letters WHERE room_id=? AND message_id=?', (room, ref['message_id']))
        if not visible.fetchone():
            raise Problem('not_found', 'check reference visibility in this conversation', 404)
    if reply or header or attachment:
        thread = root(db, reply) if reply else None
        db.execute('INSERT INTO letter_details VALUES (?,?,?,?)',
                   (event, thread, json.dumps(header), json.dumps(attachment)))
        if thread:
            return dict(thread_id=thread)
    return {}
