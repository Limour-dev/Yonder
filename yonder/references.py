"""The wire has explicit object frames. SQLite holds text, byte positions and interned addresses.

NUL was never a text character. Only NUL introduces a frame; braces and U+FFFC in
text are always literal. The canonical wire bytes, not an address rowid, are signed.
"""
import re
from itertools import islice
import json
from pathlib import Path
from typing import NamedTuple

from .statements import BUILTINS, Declarations, k_roles
from .codes import ACTION
from .store import Problem

MARK = '\ufffc'.encode()
NUMBER = rb'(?:[1-9][0-9]{0,14}|1000000000000000)'
LOCATOR = rb'[^{}\x00:]+'
ADDRESS = rb'\x00\{([%s]):([0-7][0-9a-f]{15}):([0-7][0-9a-f]{15}):([0-7][0-9a-f]{15})(?::(' + LOCATOR + rb'))?\}'
PROSE_KINDS = b'UDIVHMKAQCZzE'
POSITION = re.compile(NUMBER + rb'|I' + NUMBER + rb'|L' + NUMBER + rb'(?:-' + NUMBER + rb')?')
# A claim begins at the K frame in compact UTF-8, not in expanded wire text.
# Include the visible edition: one V, L or profile can have several originals.
CLAIM = re.compile(rb'@[0-7][0-9a-f]{15}\.[0-7][0-9a-f]{15}')
CLAIM_SOURCES = frozenset('DMFLUzIHV')
FRAME = re.compile(ADDRESS % PROSE_KINDS)
# A manuscript or poll can be the source of a mention, never an attachment in prose.
SOURCE_FRAME = re.compile(ADDRESS % (PROSE_KINDS + b'FL'))
WIDTH = 55
MAX_WIDTH = WIDTH + len(':L1000000000000000-1000000000000000')
INVALID = ('invalid_reference', 'check the object address and audience')


class Reference(NamedTuple):
    address: tuple[str, int, int, int]
    locator: int | str | None

    @property
    def kind(self):
        # Both mark namespaces fill Z roles. Equality still compares the full address.
        return self.address[0].upper()

    def claim(self, event, offset):
        # A already names exactly one declaration.
        if self.kind == 'A':
            return self
        return Reference(self.address, f'@{event:016x}.{offset:016x}')

    @property
    def position(self):
        if isinstance(self.locator, str) and self.locator.startswith('@'):
            return tuple(int(part, 16) for part in self.locator[1:].split('.'))

    def stable(self):
        kind, node, guild, target = self.address
        suffix = f':{self.locator}' if self.locator else ''
        return f'{kind}:{node:016x}:{guild:016x}:{target:016x}{suffix}'

    def wire(self):
        return f'\0{{{self.stable()}}}'.encode()


def resolve(db, ref):
    """Resolve local Q values for comparison, never for reconstructing signed prose."""
    if ref is not None and ref.address[0] == 'Q':
        row = db.execute('''SELECT question_id FROM question_aliases, genesis
                            WHERE node_id=? AND guild_id=? AND alias_id=?''', ref.address[1:]).fetchone()
        if row:
            return Reference((*ref.address[:3], row[0]), ref.locator)
    return ref


# Keep indexed lookups on the original address, including in the live mailbox.
TARGET = '''kind=?1 AND node_id=?2 AND guild_id=?3 AND object_id IN (
    SELECT ?4 UNION ALL SELECT alias_id FROM question_aliases, genesis
    WHERE ?1='Q' AND node_id=?2 AND guild_id=?3 AND question_id=?4)'''


def matches(ref: Reference | None, query: Reference | None):
    # A literal U+FFFC matches only another literal. An unlocated query accepts any paragraph.
    if ref is None or query is None:
        return ref is query
    return ref.address == query.address and (query.locator is None or ref.locator == query.locator)


def schema(store):
    return Path(__file__).with_name('references.sql').read_text(encoding='utf8').replace('main.', store + '.')


def from_frame(match):
    kind, *ids, locator = match.groups()
    address = kind.decode(), *(int(field, 16) for field in ids)
    if not all(address):
        raise Problem(*INVALID)
    if not locator:
        return Reference(address, None)
    if address[0] in CLAIM_SOURCES and CLAIM.fullmatch(locator):
        ref = Reference(address, locator.decode())
        event, _ = ref.position
        if not event or address[0] in 'DMF' and event != address[3]:
            raise Problem(*INVALID)
        return ref
    if kind in (b'Q', b'K'):
        role = locator.decode(errors='replace')
        if role.isidentifier():
            return Reference(address, role)
    if not POSITION.fullmatch(locator):
        raise Problem(*INVALID)
    if locator.isdigit() and kind in (b'D', b'F', b'M'):
        return Reference(address, int(locator))
    if kind == b'M':
        place = locator.decode()
        first, _, last = place[1:].partition('-')
        if not last or int(first) <= int(last):
            return Reference(address, place)
    raise Problem(*INVALID)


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
            match = FRAME.match(raw, pos)
            if not match:
                if len(raw) - pos < MAX_WIDTH or (raw.startswith((b'\0{Q:', b'\0{K:'), pos) and b'}' not in raw[pos:]):
                    break
                raise Problem(*INVALID)
            yield MARK, from_frame(match)
            start = match.end()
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
            yield from (ref for _, ref in segments([body.encode()]) if ref)
    else:
        try:
            yield from (ref for _, ref in segments(iter(lambda: body.read(block), b'')) if ref)
        finally:
            body.seek(0)

# Only guild-wide kinds travel between guilds. A foreign address is an assertion
# by the writer, never evidence of existence or an instruction to contact a host.
PUBLIC = {
    'z': '''SELECT 1 FROM objects WHERE id=target.value UNION ALL SELECT 1 FROM members WHERE id=target.value
            UNION ALL SELECT 1 FROM interiors WHERE space_id=target.value AND object_id IS NULL''',
    'U': 'SELECT 1 FROM members WHERE id=target.value',
    'D': f"SELECT 1 FROM events WHERE id=target.value AND action={ACTION['publish-article']}",
    'I': 'SELECT 1 FROM issues WHERE issue_id=target.value AND space_id IS NULL',
    'V': 'SELECT 1 FROM promises WHERE promise_id=target.value AND space_id IS NULL',
    'H': 'SELECT 1 FROM clauses WHERE clause_id=target.value',
    'K': 'SELECT 1 FROM relations WHERE relation_id=target.value',
    'A': f"SELECT 1 FROM events WHERE id=target.value AND action={ACTION['relate']}",
    'Q': '''SELECT 1 FROM questions WHERE question_id=target.value AND json_extract(definition,'$[0]')!='command'
            UNION ALL SELECT 1 FROM question_aliases WHERE alias_id=target.value''',
}


def check_keyword(call):
    # Reject malformed frames even on an empty page. Never resolve a query target.
    if '\0' in (keyword := call.data.get('keyword', '')):
        search_pattern(keyword)


class Stored(NamedTuple):
    """A complete original already authorized in this transaction."""
    event: int
    size: int
    root: int

    def same_readers(self, db, room, space):
        # Every reader can already resolve the complete private packet. A room is
        # fixed; in a space even one later arrival (including a return) matters.
        if room is not None:
            return db.execute('SELECT 1 FROM main.letters WHERE message_id=? AND room_id=?',
                              (self.root, room)).fetchone()
        if space is not None:
            return db.execute('''SELECT 1 FROM space_messages m WHERE message_id=? AND space_id=?
                AND NOT EXISTS (SELECT 1 FROM space_members p WHERE p.space_id=m.space_id
                                AND p.joined_version>m.version)''', (self.root, space.space_id)).fetchone()


def stored_addresses(db, event):
    rows = db.execute('''SELECT kind,node_id,guild_id,object_id,coalesce(paragraph,selection)
                         FROM mentions WHERE event_id=? AND offset IS NOT NULL''', (event,))
    for *address, locator in rows:
        yield Reference(tuple(address), locator)


def check_position(db, ref):
    # Called only after authorizing the enclosing address for this audience. Never
    # validate a guessed event in isolation, or a private index becomes an oracle.
    event, offset = ref.position
    kind, _, _, target = ref.address
    if kind not in 'DM':  # D and M already carry the event as their object ID.
        sql = {
            'U': 'SELECT 1 FROM profiles WHERE member_id=? AND bio_id=?',
            'z': 'SELECT 1 FROM descriptions JOIN objects ON id=subject_id WHERE subject_id=? AND bio_id=?',
            'I': 'SELECT 1 FROM issues WHERE issue_id=? AND revision_id=?',
            'H': 'SELECT 1 FROM clauses WHERE clause_id=? AND revision_id=?',
            'V': 'SELECT 1 FROM promises WHERE promise_id=? AND ? IN (promise_id,completion_id)',
        }[kind]
        if not db.execute(sql, (target, event)).fetchone():
            raise Problem(*INVALID)
    if not db.execute('SELECT 1 FROM text_claims WHERE event_id=? AND offset=?', (event, offset)).fetchone():
        raise Problem(*INVALID)


def check(call, body, room=None, *, space=None):
    from .parameters import STREAM_CHUNK_BYTES
    db = call.db
    origin = call.guild['node_id'], call.guild['guild_id']
    visitor = call.action in ('send', 'say') and not db.execute('SELECT 1 FROM members WHERE id=?', (call.actor,)).fetchone()
    temporary = False
    stream = stored_addresses(db, body.event) if isinstance(body, Stored) else addresses(body, STREAM_CHUNK_BYTES)
    private = isinstance(body, Stored) and body.same_readers(db, room, space)
    while batch := set(islice(stream, 1024)):
        groups = {}
        for ref in batch:
            kind, node, guild, target = ref.address
            # An E is a citation, not evidence. Never turn validation (including
            # reusing someone's words) into an oracle for private events.
            if kind == 'E':
                continue
            # Free marks have no target. An object mark can be verified at its origin.
            if ref.kind == 'Z' and (kind == 'Z' or (node, guild) != origin):
                continue
            if (node, guild) == origin:
                if visitor:
                    if kind == 'U' and not ref.position and db.execute('SELECT 1 FROM participants WHERE room_id=? AND member_id=?',
                                                 (room, target)).fetchone():
                        continue
                    if kind == 'D' and db.execute('SELECT 1 FROM guest_articles WHERE article_id=?', (target,)).fetchone():
                        continue
                    if kind != 'M':
                        raise Problem(*INVALID)
                if kind == 'K' and ref.locator:
                    if ref.locator not in k_roles(db, target):
                        raise Problem(*INVALID)
                if kind == 'K' and target in BUILTINS:
                    continue
                if private and kind in ('Q', 'C'):
                    row = db.execute('''SELECT json_extract(definition,'$[0]'),roles FROM main.enclosures
                                        WHERE message_id=? AND question_id=?''', (body.root, target)).fetchone()
                    if row:
                        if (kind == 'C') != (row[0] == 'command') or ref.locator and ref.locator not in json.loads(row[1]):
                            raise Problem(*INVALID)
                        continue
                if kind == 'C' and target in call.data.get('_commands', ()):
                    continue
                if kind == 'Q' and (roles := call.data.get('_enclosed', {}).get(target)) is not None:
                    if ref.locator and ref.locator not in roles:
                        raise Problem(*INVALID)
                    continue
                if kind == 'Q' and ref.locator:
                    target = resolve(db, ref).address[3]
                    row = db.execute('SELECT roles FROM questions WHERE question_id=?', (target,)).fetchone()
                    if not row or ref.locator not in json.loads(row[0]):
                        raise Problem(*INVALID)
                groups.setdefault(kind, set()).add(target)
            elif kind not in PUBLIC:
                raise Problem(*INVALID)
        for kind, targets in groups.items():
            ids = json.dumps(list(targets))
            if kind == 'M' and room is not None:
                count, = db.execute('''SELECT count(*) FROM letters WHERE room_id=? AND
                    message_id IN (SELECT value FROM json_each(?))''', (room, ids)).fetchone()
                if db.mailbox and db.execute('''SELECT 1 FROM live.messages WHERE message_id IN
                        (SELECT value FROM json_each(?))''', (ids,)).fetchone():
                    temporary = True
            elif kind == 'M' and space is not None:
                count, = db.execute('''SELECT count(*) FROM json_each(?) AS target WHERE EXISTS (
                    SELECT 1 FROM discussion WHERE message_id=target.value AND membership_id=?)''',
                                    (ids, space.membership_id)).fetchone()
            elif kind == 'I' and space is not None:
                count, = db.execute('''SELECT count(*) FROM issues WHERE (space_id IS NULL OR space_id=?)
                    AND issue_id IN (SELECT value FROM json_each(?))''', (space.space_id, ids)).fetchone()
            elif kind == 'C':  # Only locally published forms. A foreign C cannot be verified here.
                count, = db.execute('''SELECT count(*) FROM json_each(?) t JOIN questions q ON q.question_id=t.value
                                       WHERE json_extract(q.definition,'$[0]')='command' ''', (ids,)).fetchone()
            elif kind in PUBLIC:
                # A correlated lookup per distinct target, not a scan of all visible objects.
                count, = db.execute(f'''SELECT count(*) FROM json_each(?) AS target
                    WHERE EXISTS ({PUBLIC[kind]})''', (ids,)).fetchone()
            else:
                raise Problem(*INVALID)
            if count != len(targets):
                raise Problem(*INVALID)
        for ref in batch:
            if ref.address[1:3] == origin and ref.position:
                check_position(db, ref)
    return temporary


def save(db, event, source, block, append_original):
    pending = bytearray()
    offset = 0
    cache = {}
    table = db.schema + '.object_addresses'
    declarations = Declarations(db, event)
    for raw, ref in segments(iter(lambda: source.read(block), b'')):
        if ref:
            address, locator = ref
            if address not in cache:
                if len(cache) >= 2048:
                    cache.clear()
                db.execute(f'INSERT OR IGNORE INTO {table} VALUES(NULL,?,?,?,?)', address)
                cache[address], = db.execute(f'''SELECT id FROM {table}
                    WHERE kind=? AND node_id=? AND guild_id=? AND object_id=?''', address).fetchone()
            db.execute(f'''INSERT INTO {db.schema}.original_references
                           (event_id,offset,address_id,paragraph,selection) VALUES(?,?,?,?,?)''',
                       (event, offset + len(pending), cache[address],
                        locator if isinstance(locator, int) else None,
                        locator if isinstance(locator, str) else None))
        declarations.feed(raw, ref, offset + len(pending))
        pending.extend(raw)
        if len(pending) >= block:
            append_original(db, event, offset, bytes(pending[:block]))
            offset += block
            del pending[:block]
    declarations.finish()
    if pending:
        append_original(db, event, offset, bytes(pending))
    return offset + len(pending)


def expansion(db, event, start, size):
    return db.execute('''SELECT coalesce(sum(? + coalesce(1+length(cast(coalesce(paragraph,selection) AS BLOB)),0)),0) FROM mentions
                         WHERE event_id=? AND offset>=? AND offset<?''',
                      (WIDTH - len(MARK), event, start, start + size)).fetchone()[0]


def positions(db, event, start, raw):
    rows = db.execute('''SELECT offset,kind,node_id,guild_id,object_id,coalesce(paragraph,selection) FROM mentions
                         WHERE event_id=? AND offset>=? AND offset<? ORDER BY offset''',
                      (event, start, start + len(raw)))
    for pos, kind, node, guild, target, paragraph in rows:
        at = pos - start
        if not raw.startswith(MARK, at):
            raise Problem('storage_error', 'invalid object position', 503)
        yield at, Reference((kind, node, guild, target), paragraph)


def expand(db, event, start, raw):
    if MARK not in raw:
        return raw
    parts = []
    last = 0
    for at, ref in positions(db, event, start, raw):
        parts.extend((raw[last:at], ref.wire()))
        last = at + len(MARK)
    return b''.join((*parts, raw[last:]))


def search_pattern(keyword):
    """A literal object character requires the absence of an address at that byte."""
    raw = bytearray()
    targets = {}
    for part, ref in segments([keyword.encode()]):
        if ref:
            targets[len(raw)] = ref
        raw.extend(part)
    checks = [(m.start(), targets.get(m.start())) for m in re.finditer(MARK, raw)]
    return raw.decode(), checks


def excerpt(text, characters):
    end = characters
    start = 0
    while (at := text.find('\0', start, end)) != -1:
        start = text.index('}', at) + 1
        end += start - at - 1
    return text[:end] + ('…' if len(text) > end else '')


def render(db, event, start, text):
    return expand(db, event, start, text.encode()).decode() if '\ufffc' in text else text
