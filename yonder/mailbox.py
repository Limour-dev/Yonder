"""A bounded, node-local SQLite memory database, held open by the writer.

The same transaction covers the permanent room/cursor and the temporary mail.
Only service connections see the merged views. Backups and offline inspection
see main alone. Never substitute a file if the memory VFS is unavailable.
"""
import secrets

from .common import DAY_MS
from .store import Problem
from .transaction import Source


MAX_BYTES = 16 * 1024 * 1024
MAX_RECEIPTS = 8192
FULL = ('resource_unavailable', 'not enough temporary mailbox space', 503)

SCHEMA = '''
CREATE TABLE live.receipts (
    id INTEGER PRIMARY KEY, actor INTEGER, action INTEGER, request_key TEXT,
    request_hash BLOB, result TEXT, cost INTEGER, expires_at INTEGER, UNIQUE(actor,action,request_key)
);
CREATE INDEX live.receipt_costs ON receipts(cost);
CREATE INDEX live.receipt_expiry ON receipts(expires_at);
CREATE TABLE live.messages (
    room_id INTEGER, seq INTEGER, message_id INTEGER UNIQUE REFERENCES receipts(id)
        ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED,
    sender INTEGER, body_bytes INTEGER, sent_at INTEGER, attempt_id INTEGER, reply_to_id INTEGER,
    PRIMARY KEY(room_id,seq)
);
CREATE INDEX live.replies ON messages(room_id,reply_to_id,seq);
CREATE TABLE live.originals (
    event_id INTEGER REFERENCES receipts(id) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED,
    offset INTEGER, content BLOB, PRIMARY KEY(event_id,offset)
) WITHOUT ROWID;
CREATE TABLE live.letter_details (
    message_id INTEGER PRIMARY KEY REFERENCES messages(message_id) ON DELETE CASCADE,
    thread_id INTEGER, header TEXT, attachment TEXT
);
CREATE TABLE live.resolutions (
    resolution_id INTEGER PRIMARY KEY REFERENCES receipts(id) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED,
    room_id INTEGER, seq INTEGER, UNIQUE(room_id,seq),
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
CREATE TEMP VIEW originals AS SELECT * FROM main.originals UNION ALL SELECT * FROM live.originals;
CREATE TEMP VIEW letter_details AS SELECT * FROM main.letter_details UNION ALL SELECT * FROM live.letter_details;
CREATE TEMP VIEW letters AS SELECT * FROM main.letters UNION ALL SELECT * FROM live.messages m WHERE EXISTS (
    SELECT 1 FROM live.originals WHERE event_id=m.message_id AND offset=0
);
CREATE TEMP VIEW unread_mail AS SELECT * FROM main.unread_mail UNION ALL
    SELECT p.member_id,m.* FROM main.participants p JOIN live.messages m USING(room_id)
    WHERE m.seq>p.read_seq AND m.sender<>p.member_id AND EXISTS (
        SELECT 1 FROM live.originals WHERE event_id=m.message_id AND offset=0
    ) AND NOT EXISTS (
        SELECT 1 FROM main.chat_blocks b WHERE b.member_id=p.member_id AND b.sender=m.sender
    );
'''


def start(db):
    uri = f'file:/yonder-{secrets.token_hex(16)}?vfs=memdb'
    attach(db, uri, initialize=True)
    return uri


def attach(db, uri, *, initialize=False):
    db.execute('ATTACH DATABASE ? AS live', (uri,))
    if initialize:
        db.executescript(SCHEMA)
    db.executescript(VIEWS)
    db.mailbox = uri


def evict(db, through):
    rooms = db.execute('SELECT DISTINCT room_id FROM live.messages WHERE message_id<=?', (through,))
    for room, in rooms:
        db.changed(Source.ROOM, room)
    db.execute('DELETE FROM live.receipts WHERE id<=?', (through,))


def sweep(db, now):
    # The single writer assigns increasing IDs and uses the node's guarded clock.
    # Expire whole envelopes even when nobody is posting or checking the inbox.
    if db.mailbox:
        row = db.execute('''SELECT id FROM live.receipts WHERE expires_at<=?
                            ORDER BY expires_at DESC, id DESC LIMIT 1''', (now,)).fetchone()
        if row:
            evict(db, row[0])


def record(db, event, scope, digest, result, now):
    # Include annotations and keys in the budget, not just the UTF-8 body.
    size, = db.execute('''SELECT coalesce((SELECT body_bytes FROM live.messages WHERE message_id=?1),0)
        + coalesce((SELECT length(header)+length(attachment) FROM live.letter_details WHERE message_id=?1),0)
        + coalesce((SELECT length(CAST(summary AS BLOB))+length(skills)+length(CAST(coalesce(review,'') AS BLOB))
                    FROM live.collaborations WHERE record_id=?1),0)''',
                       (event,)).fetchone()
    cost = size + len(result) + len(scope[2])
    if cost > MAX_BYTES:
        raise Problem(*FULL)
    count, used = db.execute('SELECT count(*),coalesce(sum(cost),0) FROM live.receipts').fetchone()
    if count >= MAX_RECEIPTS or used + cost > MAX_BYTES:
        for oldest, freed in db.execute('SELECT id,cost FROM live.receipts ORDER BY id'):
            count -= 1
            used -= freed
            if count < MAX_RECEIPTS and used + cost <= MAX_BYTES:
                break
        evict(db, oldest)
    db.execute('INSERT INTO live.receipts VALUES (?,?,?,?,?,?,?,?)',
               (event, *scope, digest, result.decode(), cost, now + DAY_MS))
