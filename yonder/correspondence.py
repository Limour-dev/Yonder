"""Voluntary DM rounds and immutable letter annotations. No settlement or inbox writes."""
import json

from . import mailbox, originals, references
from .store import Problem


RECORD = '''SELECT c.seq,c.record_id,c.proposer,c.peer_id,c.summary,c.skills,c.review,c.published
            FROM collaborations c'''


def record(db, row):
    item = dict(row)
    item.update(mailbox.lifetime(db, item['record_id']))
    del item['seq']
    item.update(published=bool(item['published']), skills=json.loads(item['skills']))
    return item


def directory(db, actor, data, page):
    member = data['member_id']
    if data.get('pending'):
        where = 'NOT published AND ((proposer=? AND peer_id=?) OR (proposer=? AND peer_id=?))'
        params = actor, member, member, actor
    else:
        where = 'published AND (proposer=? OR peer_id=?)'
        params = member, member
    result = page(db, RECORD + f' WHERE {where} AND (?=0 OR seq<?) ORDER BY seq DESC LIMIT ?',
                  (*params, data['before'], data['before']))
    result['items'] = [record(db, row) for row in result['items']]
    return result


def current(db, room):
    row = db.execute('''SELECT resolution_id FROM resolutions JOIN rooms ON id=room_id
                        WHERE room_id=? AND seq>round_floor AND
                        seq=(SELECT max(seq) FROM messages WHERE room_id=?)''', (room, room)).fetchone()
    return dict(resolution_id=row[0]) if row else {}


def private(db, room):
    result = current(db, room)
    result['pending_records'], = db.execute('''SELECT count(*) FROM collaborations JOIN resolutions USING(resolution_id)
                                              WHERE room_id=? AND NOT published''', (room,)).fetchone()
    return result


def blocked(db, actor, peer):
    return db.execute('SELECT 1 FROM chat_blocks WHERE (member_id=? AND sender=?) OR (member_id=? AND sender=?)',
                      (actor, peer, peer, actor)).fetchone()


def require_open(db, actor, peer):
    if blocked(db, actor, peer):
        raise Problem('dm_blocked', 'private messaging unavailable between these members', 403)


def mutate(db, actor, action, data, event):
    if action in ('withdraw-record', 'approve-record'):
        key = data['record_id']
        row = db.execute('SELECT proposer,peer_id,published FROM collaborations WHERE record_id=?', (key,)).fetchone()
        if not row or actor not in row[:2]:
            raise Problem('not_found', 'check your proposal ID', 404)
        if action == 'withdraw-record':
            mailbox.decide(db, key, publish=False)
            return key, dict(record_id=key, state='withdrawn')
        if row[1] != actor or row[2] or blocked(db, actor, row[0]):
            raise Problem('state_changed', 'only the other participant can approve a pending proposal', 409)
        mailbox.decide(db, key, publish=True)
        return key, dict(record_id=key, state='published')

    room = data['room_id']
    row = db.execute('''SELECT dm_low_id,dm_high_id FROM rooms WHERE id=? AND kind=1
                        AND ? IN (dm_low_id,dm_high_id)''', (room, actor)).fetchone()
    if not row:
        raise Problem('not_found', 'choose your DM', 404)
    peer = row[1] if row[0] == actor else row[0]
    require_open(db, actor, peer)
    if action == 'resolve-chat':
        last = db.execute('''SELECT seq,message_id FROM messages JOIN rooms ON id=room_id
                             WHERE room_id=? AND seq>round_floor ORDER BY seq DESC LIMIT 1''', (room,)).fetchone()
        if not last:
            raise Problem('not_found', 'round unavailable', 404)
        if last['message_id'] != data['message_id']:
            raise Problem('state_changed', 'review the latest letter before closing this round', 409)
        if state := current(db, room):
            mailbox.inherit(db, state['resolution_id'])
        else:
            mailbox.close(db, event, room, last)
            state = dict(resolution_id=event)
        return room, dict(room_id=room, **state)

    # Both parties must have contributed to this exact round. No excerpts or IDs of letters leave it.
    resolution = data['resolution_id']
    eligible = db.execute('''SELECT count(DISTINCT m.sender) FROM resolutions r JOIN letters m USING(room_id)
                             WHERE r.room_id=? AND r.resolution_id=? AND m.seq<=r.seq
                            AND m.seq>r.after_seq''', (room, resolution))
    if eligible.fetchone()[0] != 2:
        raise Problem('invalid_fields', 'choose a completed two-way DM round')
    if not mailbox.propose(db, event, actor, peer, data):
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
        chunks = (raw.decode() for raw in originals.wire_blocks(db, mid))
        for n, text in enumerate(originals.lines(chunks, preview=121 * references.MAX_WIDTH), 1):
            if n in wanted:
                found[n] = references.excerpt(text, 120)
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


# A room's readership never follows a space's membership. Only cite guild-wide objects here.
GUILD_REFERENCE = {
    'member_id': 'SELECT 1 FROM members WHERE id=?',
    'article_id': 'SELECT 1 FROM articles WHERE article_id=?',
    'issue_id': 'SELECT 1 FROM issues WHERE issue_id=? AND space_id IS NULL',
    'promise_id': 'SELECT 1 FROM promises WHERE promise_id=? AND space_id IS NULL',
    'clause_id': 'SELECT 1 FROM clauses WHERE clause_id=?',
}


def annotate(db, room, event, data):
    header = {k: data[k] for k in mailbox.LETTER_FIELDS if k in data}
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
        key, target = next(iter(ref.items()))
        if key == 'message_id':
            visible = db.execute('SELECT 1 FROM letters WHERE room_id=? AND message_id=?', (room, target))
        else:
            visible = db.execute(GUILD_REFERENCE[key], (target,))
        if not visible.fetchone():
            raise Problem('invalid_reference', 'check reference visibility in this conversation')
    if reply or header:
        thread = root(db, reply) if reply else None
        mailbox.annotate(db, event, thread, header)
        if thread:
            return dict(thread_id=thread)
    return {}
