"""The wire has explicit object frames. SQLite holds text, byte positions and interned addresses.

NUL was never a text character. Only NUL introduces a frame; braces and U+FFFC in
text are always literal. The canonical wire bytes, not an address rowid, are signed.
"""
import re
from itertools import islice
import json
from pathlib import Path

from .store import Problem

MARK = '\ufffc'.encode()
FRAME = re.compile(rb'\x00\{([UDIVHMCP]):([0-7][0-9a-f]{15}):([0-7][0-9a-f]{15}):([0-7][0-9a-f]{15})\}')
WIDTH = 55
EXTRA = WIDTH - len(MARK)
INVALID = ('invalid_reference', 'check the object address and audience')


def schema(store):
    return Path(__file__).with_name('references.sql').read_text(encoding='utf8').replace('main.', store + '.')


def segments(chunks):
    """One pass with at most one unfinished frame. Text bytes may split UTF-8."""
    tail = b''
    for chunk in chunks:
        raw = tail + chunk
        start = 0
        while (pos := raw.find(b'\0', start)) >= 0:
            if pos > start:
                yield raw[start:pos], None
            start = pos
            if len(raw) - pos < WIDTH:
                break
            match = FRAME.match(raw, pos)
            if not match:
                raise Problem(*INVALID)
            kind, *ids = match.groups()
            address = kind.decode(), *(int(field, 16) for field in ids)
            if not all(address):
                raise Problem(*INVALID)
            yield MARK, address
            start += WIDTH
        else:
            if start < len(raw):
                yield raw[start:], None
            start = len(raw)
        tail = raw[start:]
    if tail:
        raise Problem(*INVALID)


def addresses(body, block):
    if isinstance(body, str):
        if '\0' in body:
            for _, address in segments([body.encode()]):
                if address:
                    yield address
    else:
        try:
            for _, address in segments(iter(lambda: body.read(block), b'')):
                if address:
                    yield address
        finally:
            body.seek(0)


# Only guild-wide kinds travel between guilds. A foreign address is an assertion
# by the writer, never evidence of existence or an instruction to contact a host.
PUBLIC = {
    'U': 'SELECT 1 FROM members WHERE id=target.value',
    'D': 'SELECT 1 FROM articles WHERE article_id=target.value',
    'I': 'SELECT 1 FROM issues WHERE issue_id=target.value AND space_id IS NULL',
    'V': 'SELECT 1 FROM promises WHERE promise_id=target.value AND space_id IS NULL',
    'H': 'SELECT 1 FROM clauses WHERE clause_id=target.value',
    'C': 'SELECT 1 FROM article_discussions WHERE discussion_id=target.value',
    'P': 'SELECT 1 FROM discussion_posts WHERE post_id=target.value AND withdrawn_id IS NULL',
}


def check(call, body, room=None):
    from .parameters import STREAM_CHUNK_BYTES
    db = call.db
    origin = call.guild['node_id'], call.guild['guild_id']
    temporary = False
    stream = addresses(body, STREAM_CHUNK_BYTES)
    while batch := set(islice(stream, 1024)):
        groups = {}
        for kind, node, guild, target in batch:
            if (node, guild) == origin:
                groups.setdefault(kind, []).append(target)
            elif kind not in PUBLIC:
                raise Problem(*INVALID)
        for kind, targets in groups.items():
            ids = json.dumps(targets)
            if kind == 'M' and room is not None:
                count, = db.execute('''SELECT count(*) FROM letters WHERE room_id=? AND
                    message_id IN (SELECT value FROM json_each(?))''', (room, ids)).fetchone()
                if db.mailbox and db.execute('''SELECT 1 FROM live.messages WHERE message_id IN
                        (SELECT value FROM json_each(?))''', (ids,)).fetchone():
                    temporary = True
            elif kind in PUBLIC:
                # A correlated lookup per distinct target, not a scan of all visible objects.
                count, = db.execute(f'''SELECT count(*) FROM json_each(?) AS target
                    WHERE EXISTS ({PUBLIC[kind]})''', (ids,)).fetchone()
            else:
                raise Problem(*INVALID)
            if count != len(targets):
                raise Problem(*INVALID)
    return temporary


def save(db, event, source, block, append_original):
    pending = bytearray()
    offset = 0
    cache = {}
    table = db.schema + '.object_addresses'
    for raw, address in segments(iter(lambda: source.read(block), b'')):
        if address:
            if address not in cache:
                if len(cache) >= 2048:
                    cache.clear()
                db.execute(f'INSERT OR IGNORE INTO {table} VALUES(NULL,?,?,?,?)', address)
                cache[address], = db.execute(f'''SELECT id FROM {table}
                    WHERE kind=? AND node_id=? AND guild_id=? AND object_id=?''', address).fetchone()
            db.execute(f'INSERT INTO {db.schema}.original_references VALUES(?,?,?)',
                       (event, offset + len(pending), cache[address]))
        pending.extend(raw)
        if len(pending) >= block:
            append_original(db, event, offset, bytes(pending[:block]))
            offset += block
            del pending[:block]
    if pending:
        append_original(db, event, offset, bytes(pending))
    return offset + len(pending)


def count(db, event, start, size):
    return db.execute('SELECT count(*) FROM mentions WHERE event_id=? AND offset>=? AND offset<?',
                      (event, start, start + size)).fetchone()[0]


def positions(db, event, start, raw):
    rows = db.execute('''SELECT offset,kind,node_id,guild_id,object_id FROM mentions
                         WHERE event_id=? AND offset>=? AND offset<? ORDER BY offset''',
                      (event, start, start + len(raw)))
    for pos, kind, node, guild, target in rows:
        at = pos - start
        if not raw.startswith(MARK, at):
            raise Problem('storage_error', 'invalid object position', 503)
        yield at, (kind, node, guild, target)


def expand(db, event, start, raw):
    if MARK not in raw:
        return raw
    parts = []
    last = 0
    for at, (kind, node, guild, target) in positions(db, event, start, raw):
        parts.extend((raw[last:at], f'\0{{{kind}:{node:016x}:{guild:016x}:{target:016x}}}'.encode()))
        last = at + len(MARK)
    return b''.join((*parts, raw[last:]))


def search_pattern(keyword):
    """A literal object character requires the absence of an address at that byte."""
    raw = bytearray()
    targets = {}
    for part, address in segments([keyword.encode()]):
        if address:
            targets[len(raw)] = address
        raw.extend(part)
    checks = [(m.start(), targets.get(m.start())) for m in re.finditer(MARK, raw)]
    return raw.decode(), checks


def excerpt(text, characters):
    end = characters
    start = 0
    while (at := text.find('\0', start, end)) != -1:
        start = at + WIDTH
        end += WIDTH - 1
    return text[:end] + ('…' if len(text) > end else '')


def render(db, event, start, text):
    return expand(db, event, start, text.encode()).decode() if '\ufffc' in text else text
