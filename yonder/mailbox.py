"""A bounded SQLite memory database held for the node's lifetime.

The same transaction covers the permanent room/cursor and the temporary mail.
Only service connections see the merged views. Backups and offline inspection
see main alone. Never substitute a file if the memory VFS is unavailable.
"""
import json
import secrets
from hashlib import sha256

from .common import DAY_MS
from .store import Problem, object_mark
from .transaction import Source


FULL = ('resource_unavailable', 'not enough temporary mailbox space', 503)

CONDITIONS = {'after_seconds', 'on_sender_id', 'unless_sender_id', 'on_article_id'}
SCHEMA = '''
PRAGMA live.page_size=2048; -- Keep the many small index roots within the temporary store's budget.
CREATE TABLE live.generations (actor INTEGER PRIMARY KEY, nonce BLOB NOT NULL);
CREATE TABLE live.receipts (
    id INTEGER PRIMARY KEY, actor INTEGER, action INTEGER, request_key TEXT,
    request_hash BLOB, result TEXT, expires_at INTEGER, UNIQUE(actor,action,request_key)
);
CREATE INDEX live.receipt_expiry ON receipts(expires_at);
CREATE TABLE live.outbox (
    id INTEGER PRIMARY KEY, actor INTEGER, credential INTEGER, action INTEGER, request_key TEXT,
    request_hash BLOB, result TEXT, payload TEXT, due INTEGER, sender INTEGER, cancel INTEGER,
    article INTEGER, UNIQUE(actor,action,request_key)
);
CREATE INDEX live.due ON outbox(due);
CREATE INDEX live.awaiting ON outbox(actor,sender);
CREATE INDEX live.revisions ON outbox(article);
CREATE TABLE live.sealed_mail (
    event_id INTEGER PRIMARY KEY REFERENCES receipts(id) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED,
    owner INTEGER, memory_id INTEGER, created_at INTEGER, size_bytes INTEGER, unread INTEGER,
    UNIQUE(owner,memory_id)
);
CREATE TABLE live.messages (
    room_id INTEGER, seq INTEGER, message_id INTEGER UNIQUE REFERENCES receipts(id)
        ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED,
    sender INTEGER, body_bytes INTEGER, sent_at INTEGER,
    PRIMARY KEY(room_id,seq)
);
CREATE TABLE live.originals (
    event_id INTEGER REFERENCES receipts(id) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED,
    offset INTEGER, content BLOB, PRIMARY KEY(event_id,offset)
) WITHOUT ROWID;
CREATE TABLE live.enclosures (
    question_id INTEGER, message_id INTEGER, definition TEXT, roles TEXT,
    first_block INTEGER DEFAULT 0 CHECK(first_block=0), PRIMARY KEY(question_id,message_id),
    FOREIGN KEY(message_id,first_block) REFERENCES originals(event_id,offset) ON DELETE CASCADE
) WITHOUT ROWID;
CREATE TABLE live.read_marks (
    message_id INTEGER REFERENCES messages(message_id) ON DELETE CASCADE,
    member_id INTEGER, PRIMARY KEY(message_id,member_id)
) WITHOUT ROWID;
CREATE TABLE live.resolutions (
    resolution_id INTEGER PRIMARY KEY REFERENCES receipts(id) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED,
    room_id INTEGER, seq INTEGER, after_seq INTEGER NOT NULL CHECK (after_seq >= 0 AND after_seq < seq),
    UNIQUE(room_id,seq),
    FOREIGN KEY(room_id,seq) REFERENCES messages(room_id,seq) ON DELETE CASCADE
);
CREATE TABLE live.collaborations (
    seq INTEGER PRIMARY KEY, record_id INTEGER UNIQUE REFERENCES receipts(id) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED,
    resolution_id INTEGER UNIQUE REFERENCES resolutions(resolution_id) ON DELETE CASCADE,
    proposer INTEGER, peer_id INTEGER, summary TEXT, skills TEXT, review TEXT, published INTEGER DEFAULT 0
);
'''

VIEWS = '''
CREATE TEMP VIEW resolutions AS SELECT * FROM main.resolutions UNION ALL SELECT * FROM live.resolutions;
CREATE TEMP VIEW collaborations AS SELECT * FROM main.collaborations UNION ALL SELECT * FROM live.collaborations;
CREATE TEMP VIEW messages AS SELECT * FROM main.messages UNION ALL SELECT * FROM live.messages;
CREATE TEMP VIEW text_blocks AS SELECT * FROM main.text_blocks WHERE text_available(event_id) UNION ALL SELECT * FROM live.originals;
CREATE TEMP VIEW enclosures AS SELECT * FROM main.enclosures WHERE text_available(message_id) UNION ALL SELECT * FROM live.enclosures;
CREATE TEMP VIEW mentions AS SELECT * FROM main.mentions WHERE text_available(event_id) UNION ALL SELECT * FROM live.mentions;
CREATE TEMP VIEW text_claims AS SELECT * FROM main.text_claims WHERE text_available(event_id) UNION ALL SELECT * FROM live.claims;
CREATE TEMP VIEW letters AS SELECT * FROM main.letters UNION ALL SELECT * FROM live.messages m WHERE EXISTS (
    SELECT 1 FROM live.originals WHERE event_id=m.message_id AND offset=0
);
CREATE TEMP VIEW read_marks AS SELECT * FROM main.read_marks UNION ALL SELECT * FROM live.read_marks;
CREATE TEMP VIEW unread_mail AS SELECT * FROM main.unread_mail UNION ALL
    SELECT p.member_id,m.* FROM main.participants p JOIN live.messages m USING(room_id)
    WHERE m.seq>p.read_seq AND m.sender<>p.member_id AND NOT EXISTS (
        SELECT 1 FROM live.read_marks a WHERE a.message_id=m.message_id AND a.member_id=p.member_id
    ) AND EXISTS (
        SELECT 1 FROM live.originals WHERE event_id=m.message_id AND offset=0
    );
'''


def epoch(db, actor):
    """An opaque per-sender fence. No trace of a temporary intent survives a restart."""
    row = db.mailbox and db.execute('SELECT nonce FROM live.generations WHERE actor=?', (actor,)).fetchone()
    seed = row[0] if row else (db.mailbox or 'offline').encode()
    return sha256(seed + actor.to_bytes(8)).hexdigest()


def receipt(db, scope):
    """One idempotency namespace for both stores."""
    where = ' WHERE actor=? AND action=? AND request_key=?'
    prior = db.execute('SELECT request_hash,result FROM events' + where, scope).fetchone()
    if prior is None and db.mailbox:
        prior = db.execute('SELECT request_hash,result FROM live.receipts' + where, scope).fetchone()
    if prior is None and db.mailbox:
        prior = db.execute('SELECT request_hash,result FROM live.outbox' + where, scope).fetchone()
    return prior


def arrived(db, recipient, sender, now):
    db.changed(Source.UNREAD, recipient)
    if db.mailbox:
        # Zero claims the condition for the next dispatch. A timer already due wins the race.
        db.execute('''UPDATE live.outbox SET due=0,sender=NULL,article=NULL
                      WHERE actor=? AND sender=? AND (due IS NULL OR due>?)''', (recipient, sender, now))


def revised(db, event):
    if db.mailbox:
        db.execute('''UPDATE live.outbox SET due=0,sender=NULL,article=NULL
                      WHERE article IN (SELECT source_id FROM article_relations WHERE article_id=?)''', (event,))


def snapshot(db):
    db.execute('BEGIN')
    if db.mailbox:
        # Pin the rollback-journal snapshot before the main WAL snapshot.
        db.execute('SELECT 1 FROM live.receipts LIMIT 1').fetchone()


def inherit(db, event):
    """All mail objects use their creation event's globally unique ID."""
    live = db.mailbox and db.execute('SELECT 1 FROM live.receipts WHERE id=?', (event,)).fetchone()
    db.bind_mail('live' if live else 'main')


def delivery(db, now):
    return retention(now + DAY_MS if db.schema == 'live' else None)


def retention(expires_at=None):
    if expires_at is None:
        return {'retention': 'persistent'}
    return {'retention': 'temporary', 'expires_at': expires_at}


def address(db, room, data, *, temporary=False):
    opted = db.execute('''SELECT 1 FROM rooms r JOIN identities m ON m.id IN (r.dm_low_id,r.dm_high_id)
                          WHERE r.id=? AND m.dm_retention='temporary' ''', (room,)).fetchone()
    if opted and not db.mailbox:
        raise Problem('unavailable', 'temporary mail requires a running node', 503)
    ids = [*data.get('message_ids', ()), data.get('resolve_through_id')]
    live = temporary or opted or (db.mailbox and db.execute('''SELECT 1 FROM live.messages WHERE room_id=? AND message_id IN
                                      (SELECT value FROM json_each(?))''', (room, json.dumps(ids))).fetchone())
    db.bind_mail('live' if live else 'main')


def store(db, room, seq, event, actor, size, now):
    if db.schema == 'live':
        # A later temporary letter can disappear. Never resurrect the old closed round.
        retire(db, room, 'resolutions')
    db.execute(f'INSERT INTO {db.schema}.messages VALUES (?,?,?,?,?,?)',
               (room, seq, event, actor, size, now))
    db.changed(Source.ROOM, room)


def enclose(db, event, actor, data):
    # Preserve the signed envelope for custody replay, not the body or derived command state.
    envelope = {k: v for k, v in data.items() if k != 'body' and not k.startswith('_')}
    header = json.dumps({'parcel': envelope}, ensure_ascii=False)
    moved = db.execute('''UPDATE objects SET holder=NULL,message_id=?
                          WHERE holder=? AND id IN (SELECT value FROM json_each(?, '$.parcel.object_ids'))''',
                       (event, actor, header))
    if moved.rowcount != len(data['object_ids']):
        raise Problem('forbidden', 'only attach objects you hold', 403)
    db.execute('INSERT INTO letter_details VALUES (?,?)', (event, header))


def describe(db, item):
    """The signed envelope fixes what was sent; only current custody determines what remains."""
    mid = item['message_id']
    item.update(lifetime(db, mid))
    if item['retention'] == 'temporary':
        return
    # An object may only have become a seal after the recipient took it.
    rows = db.execute('''SELECT o.id, EXISTS(SELECT 1 FROM transfers t
            WHERE t.kind IN (15,16) AND t.reference=o.id AND t.event_id<d.message_id),
            o.message_id IS NOT d.message_id, g.node_id, g.guild_id
        FROM letter_details d JOIN json_each(d.header,'$.parcel.object_ids') j JOIN objects o ON o.id=j.value
        CROSS JOIN genesis g WHERE d.message_id=? ORDER BY j.key''', (mid,))
    attachments = [dict(object_id=obj, seal=bool(seal), taken=bool(taken),
                        mark=object_mark(node, guild, obj))
                   for obj, seal, taken, node, guild in rows]
    if attachments:
        item['attachments'] = attachments


def lifetime(db, event):
    expiry = db.mailbox and db.execute('SELECT expires_at FROM live.receipts WHERE id=?', (event,)).fetchone()
    return retention(expiry[0] if expiry else None)


def retire(db, room, table):
    """Remember only a boundary among permanent letters, never a temporary ID or count."""
    db.execute(f'''UPDATE rooms SET round_floor=(SELECT max(seq) FROM main.{table} WHERE room_id=?1)
                   WHERE id=?1 AND EXISTS (SELECT 1 FROM main.{table} WHERE room_id=?1 AND seq>round_floor)''',
               (room,))


def close(db, event, room, last):
    # A combined send + close already inherited the original's lifetime.
    if last['message_id'] != event:
        inherit(db, last['message_id'])
    db.execute(f'''INSERT INTO {db.schema}.resolutions(resolution_id,room_id,seq,after_seq)
                   SELECT ?,?,?,max(round_floor,coalesce((SELECT max(seq) FROM resolutions WHERE room_id=id),0))
                   FROM rooms WHERE id=?''', (event, room, last['seq'], room))
    if db.schema == 'live':
        retire(db, room, 'messages')
    db.changed(Source.ROOM, room)


def propose(db, event, actor, peer, data):
    inherit(db, data['resolution_id'])
    return db.execute(f'''INSERT INTO {db.schema}.collaborations
                           (seq,record_id,resolution_id,proposer,peer_id,summary,skills,review)
                           VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(resolution_id) DO NOTHING''',
                      (event, event, data['resolution_id'], actor, peer, data['summary'],
                       json.dumps(data.get('skills', [])), data.get('review'))).rowcount


def decide(db, record, publish):
    inherit(db, record)
    if publish:
        db.execute(f'UPDATE {db.schema}.collaborations SET published=1 WHERE record_id=?', (record,))
    else:
        db.execute(f'DELETE FROM {db.schema}.collaborations WHERE record_id=?', (record,))


def acknowledge(db, actor, room, ids):
    room_id, previous = room['room_id'], room['read_seq']
    # Already read envelopes are harmless; missing and outgoing IDs are not.
    selected = json.dumps(ids)
    count, = db.execute('''SELECT count(*) FROM json_each(?) j JOIN messages m ON m.message_id=j.value
                           WHERE m.room_id=? AND m.sender<>?''', (selected, room_id, actor)).fetchone()
    if count != len(ids):
        raise Problem('unread_changed', 'refresh the conversation and confirm incoming IDs', 409)
    stores = ('main', 'live') if db.mailbox else ('main',)
    for store in stores:
        db.execute(f'''INSERT OR IGNORE INTO {store}.read_marks
                       SELECT m.message_id,? FROM json_each(?) j JOIN {store}.messages m ON m.message_id=j.value
                       WHERE m.seq>?''', (actor, selected, previous))

    cursor = acknowledged_through(db, room_id, actor, previous)
    if cursor > previous:
        db.execute('UPDATE participants SET read_seq=? WHERE room_id=? AND member_id=?', (cursor, room_id, actor))
        for store in stores:
            db.execute(f'''DELETE FROM {store}.read_marks WHERE member_id=? AND message_id IN (
                           SELECT message_id FROM {store}.messages WHERE room_id=? AND seq>? AND seq<=?)''',
                       (actor, room_id, previous, cursor))
    db.changed(Source.UNREAD, actor)
    return cursor


def acknowledged_through(db, room_id, actor, previous):
    """Fold marks from both stores up to the first outstanding delivery, not the room tail."""
    gap, = db.execute('SELECT min(seq) FROM unread_mail WHERE room_id=? AND member_id=?', (room_id, actor)).fetchone()
    cursor, = db.execute('''SELECT coalesce(max(m.seq),?) FROM messages m JOIN read_marks a USING(message_id)
                            WHERE m.room_id=? AND a.member_id=? AND m.seq>? AND m.seq<?''',
                         (previous, room_id, actor, previous, gap or (1 << 63) - 1)).fetchone()
    return cursor


def private_upload(db, action, data):
    """Spool only immutable non-DM audiences. Preferences can change before commit."""
    if data.keys() & CONDITIONS:
        return True
    if action != 'send':
        return False
    if 'room_id' not in data:
        return 'member_id' in data
    known = db.execute('SELECT kind FROM rooms WHERE id=?', (int(data['room_id'], 16),)).fetchone()
    return not known or known[0] == 1


def original_store(db, event):
    if db.mailbox and db.execute('''SELECT 1 FROM live.messages WHERE message_id=?1 UNION ALL
                                    SELECT 1 FROM live.sealed_mail WHERE event_id=?1''', (event,)).fetchone():
        return db.mailbox


def original_block(db, uri, event, offset):
    if uri:
        db.execute('ATTACH DATABASE ? AS live', (uri,))
    table = 'live.originals' if uri else 'main.text_blocks'
    return db.execute(f'SELECT content FROM {table} WHERE event_id=? AND offset=?', (event, offset)).fetchone()


def append_original(db, event, offset, raw):
    if db.schema == 'live' and offset + len(raw) > db.mailbox_bytes:
        raise Problem(*FULL)
    db.execute(f'INSERT INTO {db.schema}.originals VALUES (?,?,?)', (event, offset, raw))


def start(db):
    uri = f'file:/yonder-{secrets.token_hex(16)}?vfs=memdb'
    attach(db, uri, initialize=True)
    return uri


def attach(db, uri, *, initialize=False):
    db.execute('ATTACH DATABASE ? AS live', (uri,))
    if initialize:
        from .references import schema
        db.executescript(SCHEMA + schema('live'))
    db.executescript(VIEWS)
    db.mailbox = uri


def evict(db, through):
    for owner, in db.execute('SELECT DISTINCT owner FROM live.sealed_mail WHERE unread AND event_id<=?', (through,)):
        db.changed(Source.UNREAD, owner)
    rooms = db.execute('''SELECT DISTINCT m.room_id,p.member_id FROM live.messages m
                          JOIN participants p USING(room_id) WHERE m.message_id<=? AND p.member_id<>m.sender''', (through,))
    for room, reader in rooms:
        db.changed(Source.ROOM, room)
        db.changed(Source.UNREAD, reader)
    # Rotate only affected senders, transactionally with the last available proof.
    db.execute('''INSERT OR REPLACE INTO live.generations
                  SELECT actor,randomblob(32) FROM live.receipts WHERE id<=? GROUP BY actor''', (through,))
    db.execute('DELETE FROM live.receipts WHERE id<=?', (through,))


def sweep(db, now):
    # The single writer assigns increasing IDs and uses the node's guarded clock.
    # Expire whole envelopes even when nobody is posting or checking the inbox.
    if db.mailbox:
        row = db.execute('''SELECT id FROM live.receipts WHERE expires_at<=?
                            ORDER BY expires_at DESC, id DESC LIMIT 1''', (now,)).fetchone()
        if row:
            evict(db, row[0])


def record(call, event, digest, obj, result):
    """A replay must have exactly the lifetime of its original operation."""
    db, scope = call.db, call.receipt_scope
    if db.schema == 'main':
        actor, action, key = scope
        db.execute('INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?)',
                   (event, actor, call.credential, action, key, digest, obj, call.now, result))
        return
    db.execute('INSERT INTO live.receipts VALUES (?,?,?,?,?,?,?)',
               (event, *scope, digest, result, call.now + DAY_MS))
    enforce_budget(db, delivered=event)


def enforce_budget(db, *, delivered=None):
    """Only a delivery may displace older receipts. Never evict for a queued intent."""
    page_size, = db.execute('PRAGMA live.page_size').fetchone()
    while True:
        pages, = db.execute('PRAGMA live.page_count').fetchone()
        free, = db.execute('PRAGMA live.freelist_count').fetchone()
        if (pages - free) * page_size <= db.mailbox_bytes:
            return
        if delivered is None:
            raise Problem(*FULL)
        oldest, = db.execute('SELECT min(id) FROM live.receipts').fetchone()
        if oldest == delivered:  # Rollback restores all evictions if this envelope alone cannot fit.
            raise Problem(*FULL)
        evict(db, oldest)
