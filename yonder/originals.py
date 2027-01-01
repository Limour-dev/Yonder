"""Immutable UTF-8 originals. Each use has its own audience and download handle."""
from dataclasses import dataclass
from codecs import getincrementaldecoder, utf_8_decode
from hashlib import sha256
from io import BytesIO
from functools import lru_cache
import json
import re

from . import parameters, references, statements
from .codes import ACTION
from .common import DAY_MS, encode, epoch_ms
from .store import Problem, connect, request_digest, utc_now

# Aggregate response budget, never a property of a letter.
INLINE_BYTES = parameters.STREAM_CHUNK_BYTES
SEARCH_WINDOW_CHARS = 160
LEFT_CONTEXT = 48
INVALID = ('invalid_text', 'expected nonblank UTF-8 without NUL')
USES = 'SELECT event_id FROM expressions WHERE root_id=?'

LIFETIME = 30 * DAY_MS
SIGNED = frozenset(ACTION[k] for k in ('make-promise', 'back-promise', 'fulfil-promise'))
UNAVAILABLE = ('not_found', 'original unavailable', 404)


def expiry(born):
    return born + LIFETIME


def root(db, event):
    row = db.execute('SELECT root_id FROM expressions WHERE event_id=?', (event,)).fetchone()
    return row[0] if row else event


def dependencies(db, work=None):
    """A work explicitly based on another promise inherits its terms, not ordinary mentions."""
    while work is not None:
        yield work
        work, = db.execute('SELECT subject_promise_id FROM promises WHERE promise_id=?', (work,)).fetchone()


def sustain(call, event, *, work=None):
    """Authorize the exact additional cost before any dependent effect, once per root."""
    from .store import USED, transfer
    db = call.db
    uses = {}
    for use in (*dependencies(db, work), call.data.get('original_id', event)):
        original = root(db, use)
        if use != event and not reusable(db, use, call.now):
            raise Problem(*UNAVAILABLE)
        if not is_eternal(db, original):
            uses.setdefault(original, use)
    cost = len(uses)
    if call.data.get('eternity_g', 0) != cost:
        raise Problem('eternity_required', f'confirm eternity_g={cost} before deciding', 409)
    source = call.data.get('source_id', call.actor)
    if 'source_id' in call.data and not db.execute('SELECT 1 FROM custody WHERE id=? AND holder=?',
                                                 (source, call.actor)).fetchone():
        raise Problem('forbidden', 'use only a directly held fund', 403)
    for use in uses.values():
        transfer(db, event, 'eternity', use, source, USED, 1, actor=call.actor)
    return {k: call.data[k] for k in ('eternity_g', 'source_id') if k in call.data}


def express(call, event, kind, destination, audience, proof=None):
    source = call.data.get('original_id')
    original = root(call.db, source) if source else event
    roles = call.data.get('roles')
    call.db.execute('INSERT INTO expressions VALUES (?,?,?,?,?,?,?,?,?,?)',
                    (event, call.actor, original, source, kind, destination, audience,
                     call.data.get('title'), json.dumps(roles) if roles else None, proof))


def leave(call, event, destination, audience):
    save(call.db, event, call.data['body'])
    express(call, event, 'D', destination, audience)


def record(call, event, digest, receipt):
    """Finish the original in the same transaction as its event and receipt."""
    db = call.db
    if receipt.get('sealed') or (receipt.get('object_ids') and 'message_id' not in receipt):
        return
    signed = ACTION[call.action] in SIGNED
    signature = None
    if signed:
        field = 'body' if call.action == 'fulfil-promise' else 'statement'
        terms = call.data.copy()
        terms.pop(field, None)
        if 'original_id' not in terms:
            if field == 'body':
                size, = db.execute('SELECT delivery_bytes FROM submissions WHERE delivery_id=?', (event,)).fetchone()
            else:
                size, = db.execute('SELECT statement_bytes FROM promises WHERE promise_id=?', (event,)).fetchone()
            terms[field] = size
        signature = request_digest([event, digest.hex(), terms])
    if 'original_id' not in call.data and (signed or 'body' in call.data or 'definitions' in call.data and call.action == 'register-question'):
        db.execute('''INSERT INTO original_lives(root_id,born,size_bytes,release_at)
                      SELECT event_id,?,length(content),? FROM originals WHERE event_id=?''',
                   (call.now, expiry(call.now), event))
    if signed or call.action in ('send', 'respond') and 'body' in call.data and 'describe' not in call.data:
        destination, = db.execute('SELECT object_id FROM events WHERE id=?', (event,)).fetchone()
        audience = 'terms' if signed else 'response' if call.action == 'respond' else 'channel'
        express(call, event, 'V' if signed else 'M', destination, audience, signature)
    if call.action == 'respond':
        # Retain the bytes for this disclosure, without reopening any other edition.
        db.execute('UPDATE original_lives SET release_at=max(release_at,?) WHERE root_id=?',
                   (expiry(receipt['respond_until']), root(db, event)))
    if call.action in ('publish-article', 'write-draft'):
        original = root(db, event)
        if not db.execute('SELECT 1 FROM paragraphs WHERE root_id=? LIMIT 1', (original,)).fetchone():
            db.executemany('INSERT INTO paragraphs VALUES (?,?,?,?)',
                           ((original, i, start, end) for i, (start, end) in enumerate(paragraphs(db, event), 1)))


def expires(db, event, born):
    # New words under seal get their ordinary reading time at disclosure.
    # For older words only the response itself has the extra reading window.
    reveal, = db.execute('''SELECT max(e.result->>'respond_until') FROM expressions x JOIN events e ON e.id=x.event_id
        WHERE x.audience='response' AND x.event_id IN (?1,(SELECT root_id FROM expressions WHERE event_id=?1))''',
                         (event,)).fetchone()
    return expiry(reveal or born)


def reusable(db, event, now):
    # An expired original held solely for a promised disclosure is not a new source.
    original = root(db, event)
    row = db.execute('SELECT born,state,size_bytes FROM original_lives WHERE root_id=?', (original,)).fetchone()
    return (row and row[1] in ('waiting', 'held') and complete(db, original, row[2])
            and (now < expires(db, original, row[0]) or is_eternal(db, original)))


def available(db, event, now, *, evidence=False):
    """Signing, forwarding and quoting do not extend the original's life."""
    original = root(db, event)
    row = db.execute('SELECT born,state FROM original_lives WHERE root_id=?', (original,)).fetchone()
    if not row:
        # Independent stores can serve their own readers, never supply reusable prose.
        if not evidence or original != event:
            return False
        return bool(db.execute('SELECT 1 FROM memories WHERE event_id=?', (event,)).fetchone())
    born, state = row
    if state in ('clearing', 'gone'):
        return False
    return now < expiry(born) or now < expires(db, event, born) or is_eternal(db, original)


def install(db):
    if not hasattr(db, 'text_views'):
        db.text_views = True
        for name in ('mentions', 'text_claims'):
            db.execute(f'CREATE TEMP VIEW {name} AS SELECT * FROM main.{name} WHERE text_available(event_id)')
        db.execute('CREATE TEMP VIEW enclosures AS SELECT * FROM main.enclosures WHERE text_available(message_id)')
        db.execute('CREATE TEMP VIEW definitions AS SELECT * FROM main.spellings WHERE text_available(root_id)')
        db.execute('''CREATE TEMP VIEW questions AS SELECT question_id,definition,roles FROM definitions d
                      WHERE NOT EXISTS(SELECT 1 FROM question_aliases WHERE alias_id=d.question_id) GROUP BY question_id''')


def bind(db, clock, now):
    """One snapshot for prose, search and relational inference. Never cache across calls."""
    db.text_clock = clock
    check = lru_cache(maxsize=256)(lambda event: available(db, event, now, evidence=True))
    db.create_function('text_available', 1, check)


def faded(db, event):
    return not db.execute('SELECT text_available(?)', (event,)).fetchone()[0]


def check_stream(db, event, clock):
    if not available(db, event, epoch_ms(clock()), evidence=True):
        raise Problem(*UNAVAILABLE)


def due(db, now):
    return db.execute('''SELECT root_id,born,state FROM original_lives
        WHERE state IN ('waiting','clearing') AND release_at<=? ORDER BY release_at,root_id LIMIT 1''', (now,)).fetchone()

def reclaim(directory, *, clock=utc_now, budget=32):
    """One isolated writer turn.

    Return whether work was found. Each turn visits just one due root; releasing
    the lock between turns bounds both the WAL and interruption costs. SQLite
    can reuse freed pages without a database-wide VACUUM.
    """
    if not 1 <= budget <= 256:
        raise ValueError('require bounded batch')
    with connect(directory) as db:
        db.execute('BEGIN IMMEDIATE')
        now = epoch_ms(clock())
        row = due(db, now)
        if not row:
            return False
        event, _, state = row
        if is_eternal(db, event):
            if state != 'waiting':
                raise ValueError('protection changed after expiry')
            db.execute("UPDATE original_lives SET state='held' WHERE root_id=?", (event,))
        else:
            if state == 'waiting':
                db.execute("UPDATE original_lives SET state='clearing' WHERE root_id=?", (event,))
            # Bound cleanup of potentially dense indexes, not the original itself.
            n = db.execute('''DELETE FROM original_references WHERE rowid IN
                (SELECT rowid FROM original_references WHERE event_id=? LIMIT ?)''', (event, budget)).rowcount
            if n < budget:
                n += db.execute('''UPDATE expressions SET title=NULL,roles=NULL WHERE event_id IN
                    (SELECT event_id FROM expressions WHERE root_id=? AND (title IS NOT NULL OR roles IS NOT NULL)
                     LIMIT ?)''', (event, budget - n)).rowcount
            if n < budget:
                n += db.execute('''DELETE FROM definitions WHERE root_id=? AND question_id IN
                    (SELECT question_id FROM definitions WHERE root_id=? LIMIT ?)''',
                                (event, event, budget - n)).rowcount
            if n < budget:
                n += db.execute('''DELETE FROM paragraphs WHERE root_id=? AND paragraph IN
                    (SELECT paragraph FROM paragraphs WHERE root_id=? LIMIT ?)''',
                                (event, event, budget - n)).rowcount
            if n < budget:
                n += db.execute('''DELETE FROM enclosures WHERE (question_id,message_id) IN
                    (SELECT e.question_id,e.message_id FROM expressions x JOIN enclosures e ON e.message_id=x.event_id
                     WHERE x.root_id=? LIMIT ?)''', (event, budget - n)).rowcount
            if n < budget:
                db.execute('DELETE FROM originals WHERE event_id=?', (event,))
                db.execute("UPDATE original_lives SET state='gone' WHERE root_id=?", (event,))
        db.commit()
        return True


@dataclass(frozen=True)
class Upload:
    file: object
    size: int


@dataclass(frozen=True)
class Span:
    """A visible range in compact UTF-8 bytes. Expansion never changes its identity."""
    event: int
    start: int
    size: int
    owner: str | None = None
    position: int | None = None

    @property
    def name(self):
        digest = sha256(encode([self.event, self.start, self.size])).hexdigest()
        return f'{self.position}.{digest}' if self.position is not None else digest

    def wire_size(self, db):
        return self.size + references.expansion(db, self.event, self.start, self.size)

    def render(self, db, characters=None):
        """Count each object as one character, then expand the retained addresses."""
        if not self.size and characters is None:
            return '', False
        count = self.size if characters is None else 4 * (characters + 1)
        text = portion(db, self.event, self.start + self.size, self.start, count)
        clipped = characters is not None and len(text) > characters
        return references.render(db, self.event, self.start, text[:characters]), clipped


@dataclass(frozen=True)
class Source:
    """A stream bound to a store and a wire length, not a live database snapshot."""
    span: Span
    size: int
    clock: object = utc_now
    guest: bool = False
    reader: int | None = None
    visibility: str | None = None

    def authorize(self, db):
        check_stream(db, self.span.event, self.clock)
        if self.guest and not db.execute('SELECT 1 FROM guest_shelf WHERE article_id=?', (self.span.event,)).fetchone():
            raise Problem(*UNAVAILABLE)
        if self.visibility:
            writer = db.execute('SELECT author FROM expressions WHERE event_id=?', (self.span.event,)).fetchone()
            if writer and writer[0] != self.reader:
                if not db.execute(self.visibility, (self.reader, self.span.event, epoch_ms(self.clock()))).fetchone():
                    raise Problem(*UNAVAILABLE)

    def chunks(self, directory):
        # Never hold a SQLite snapshot across network I/O. Recheck visibility
        # before each read, including grant withdrawal.
        offset = self.span.start
        end = offset + self.span.size
        sent = 0
        while offset < end:
            with connect(directory, readonly=True) as db:
                db.execute('BEGIN')
                self.authorize(db)
                size = parameters.STREAM_CHUNK_BYTES
                raw = portion(db, self.span.event, end, offset, max(4, size)).encode()
                wire = raw if self.guest else references.expand(db, self.span.event, offset, raw)
            offset += len(raw)
            sent += len(wire)
            yield wire
        if sent != self.size:
            raise Problem('storage_error', 'incomplete original', 503)



def locate(query, source):
    """Revisit the original row without widening visibility or paging past its boundary."""
    pos, sep, _ = source.partition('.')
    ceiling = (1 << 63) - 1
    if not sep or not pos.isdigit() or not 0 < int(pos) < ceiling:
        raise Problem('not_found', 'original unavailable', 404, recovery='refresh')
    return dict(query, before=min(query.get('before') or ceiling, int(pos) + 1), page_size=1)


def _visible(value):
    if isinstance(value, Span):
        yield value
    elif isinstance(value, (dict, list)):
        children = value.values() if isinstance(value, dict) else value
        for child in children:
            yield from _visible(child)


def project(db, result, wanted=None, *, reader=None, visibility=None):
    """A name selects a span in this result; it never grants access to its event."""
    if wanted is not None:
        for span in _visible(result):
            if span.name == wanted and not faded(db, span.event):
                return Source(span, span.wire_size(db), db.text_clock,
                              reader=reader, visibility=visibility)
        raise Problem('not_found', 'original unavailable', 404, recovery='refresh')
    # Avoid a second trip for short notes, but never expand an entire inbox of large texts.
    remaining = INLINE_BYTES

    def visit(value):
        nonlocal remaining
        if isinstance(value, Span):
            if faded(db, value.event):
                return {'faded': True}
            size = value.wire_size(db)
            if size <= remaining:
                remaining -= size
                text, _ = value.render(db)
                return text
            ref = dict(source=value.name, size=size)
            if value.owner:
                ref['owner'] = value.owner
            return ref
        if isinstance(value, dict):
            return {k: visit(v) for k, v in value.items()}
        if isinstance(value, list):
            return [visit(v) for v in value]
        return value

    return visit(result)


def stream_digest(data, field, size, blocks, expected=None):
    """Hash encode(parsed_input) in key order, streaming the single original field."""
    request, content = sha256(), sha256()
    request.update(b'{')
    for i, key in enumerate(sorted(data)):
        request.update((b',' if i else b'') + encode(key) + b':')
        if key != field:
            request.update(encode(data[key]))
            continue
        request.update(b'"')
        decoder = getincrementaldecoder('utf-8')()
        nonblank = False
        try:
            for raw in blocks:
                size -= len(raw)
                if expected:
                    content.update(raw)
                text = decoder.decode(raw)
                if '\x00' in text and field not in ('body', 'statement'):
                    raise Problem(*INVALID)
                nonblank = nonblank or bool(text.strip())
                request.update(encode(text)[1:-1])
            decoder.decode(b'', final=True)
        except UnicodeDecodeError:
            raise Problem(*INVALID) from None
        if not nonblank:
            raise Problem(*INVALID)
        request.update(b'"')
    request.update(b'}')
    if size or (expected and content.hexdigest() != expected):
        raise Problem('invalid_original', 'retry with the complete original')
    return request.digest()


def verified_digest(data, field, upload):
    source = upload.file
    source.seek(0)
    chunks = iter(lambda: source.read(parameters.STREAM_CHUNK_BYTES), b'')
    result = stream_digest(data, field, upload.size, chunks, data[field])
    source.seek(0)
    return result


def open_text(db, event):
    return db.blobopen('originals', 'content', root(db, event), readonly=True)


def chunks(db, event):
    if hasattr(db, 'text_clock') and faded(db, event):
        return
    decoder = getincrementaldecoder('utf-8')()
    with open_text(db, event) as blob:
        while raw := blob.read(parameters.STREAM_CHUNK_BYTES):
            yield decoder.decode(raw)
        decoder.decode(b'', final=True)


def wire_chunks(db, event):
    start = 0
    for text in chunks(db, event):
        raw = text.encode()
        yield references.expand(db, event, start, raw)
        start += len(raw)


def text_digest(db, event):
    digest = sha256()
    for block in wire_chunks(db, event):
        digest.update(block)
    return digest.hexdigest()


def stored_digest(db, event, data, field):
    size = Span(event, 0, data[field]).wire_size(db)
    return stream_digest(data, field, size, wire_chunks(db, event))


def is_eternal(db, event):
    """Internal fact for a root or use, never an access check. Recheck under the
    same BEGIN IMMEDIATE as reclamation, not when selecting candidates.
    """
    return db.execute('''SELECT 1 FROM expressions x JOIN transfers t ON t.reference=x.event_id
                         WHERE x.root_id=? AND t.kind=25''', (root(db, event),)).fetchone() is not None


def complete(db, original, size):
    return db.execute('SELECT 1 FROM originals WHERE event_id=? AND length(content)=?',
                      (original, size)).fetchone() is not None


def same_words(db, event, body):
    if isinstance(body, references.Stored):
        return root(db, event) == body.root
    if faded(db, event):
        return False
    source = BytesIO(body.encode()) if isinstance(body, str) else body
    try:
        for raw in wire_chunks(db, event):
            if source.read(len(raw)) != raw:
                return False
        return not source.read(1)
    finally:
        source.seek(0)


def save(db, event, body):
    if isinstance(body, references.Stored):
        return body.size
    source = BytesIO(body.encode()) if isinstance(body, str) else body
    buffer = parameters.STREAM_CHUNK_BYTES
    size, framed = references.index(db, event, source, buffer)
    db.execute('INSERT INTO originals VALUES (?,zeroblob(?))', (event, size))
    stream = iter(lambda: source.read(buffer), b'')
    with db.blobopen('originals', 'content', event) as blob:
        for raw in ((part for part, _ in references.segments(stream)) if framed else stream):
            blob.write(raw)
        if blob.tell() != size:
            raise Problem('storage_error', 'incomplete original', 503)
    return size


def paragraphs(db, event):
    """Byte ranges of nonblank source lines, without buffering even one long line."""
    start = None
    line = pos = 0
    nonblank = after_cr = False
    for block in chunks(db, event):
        for token in re.findall(r'\r\n?|\n|[^\r\n]+', block):
            if token[0] not in '\r\n':
                nonblank = nonblank or bool(token.strip())
                pos += len(token.encode())
            else:
                if nonblank:
                    if start is None:
                        start = line
                    end = pos
                elif start is not None and not (after_cr and token == '\n'):
                    yield start, end
                    start = None
                nonblank = False
                pos += len(token)
                line = pos
            after_cr = token == '\r'
    if nonblank:
        yield line if start is None else start, pos
    elif start is not None:
        yield start, end


@dataclass(frozen=True)
class Paragraph:
    number: int | None = None
    start: int = 0
    end: int | None = None

    def excerpt(self, db, event, offset, inline=None):
        """Clip around a known character boundary without leaving the paragraph."""
        left = max(self.start, offset - 4 * LEFT_CONTEXT)
        right = offset + 4 * SEARCH_WINDOW_CHARS
        if self.end is not None:
            right = min(right, self.end)
        raw = inline.encode()[left:right] if inline is not None else _range(db, event, left, right)
        # Only the outer edges of the byte window can cut through a character.
        before = raw[:offset-left].decode(errors='ignore')[-LEFT_CONTEXT:]
        after = raw[offset-left:].decode(errors='ignore')
        start = offset - len(before.encode())
        text = before + after
        return _render_window(db, event, start, text[:SEARCH_WINDOW_CHARS],
                              left=start > self.start, right=len(text) > SEARCH_WINDOW_CHARS)


@dataclass(frozen=True)
class ParagraphIndex:
    """Storage layout for a numbered original. Only used after access is established."""
    ref: str
    hint: str

    def select(self, db, event, number):
        row = db.execute('SELECT start,end FROM paragraphs WHERE root_id=? AND paragraph=?',
                         (root(db, event), number)).fetchone()
        if not row:
            raise Problem('invalid_paragraph', self.hint)
        start, end = row
        return Span(event, start, end - start)

    def detail(self, db, item, number):
        event, size = item[self.ref], item.pop('body_bytes')
        if number:
            item['paragraph'] = number
        item['body'] = self.select(db, event, number) if number and not faded(db, event) else Span(event, 0, size)
        return item

    def containing(self, db, event, start, end):
        row = db.execute('''SELECT paragraph,start,end FROM paragraphs WHERE root_id=? AND start<=? AND end>=?
                            ORDER BY start DESC LIMIT 1''', (root(db, event), start, end)).fetchone()
        return Paragraph(*row) if row else None


ARTICLE = ParagraphIndex('article_id', 'choose a paragraph of this article')
DRAFT = ParagraphIndex('draft_id', 'choose a paragraph of this draft')


def locations(db, event, index=None):
    """Locate ordered references; scan an unindexed original at most once."""
    ranges = enumerate(paragraphs(db, event), 1) if index is None else None
    current = Paragraph()

    def at(offset):
        nonlocal current
        if current.end is None or offset >= current.end:
            if index is not None:
                current = index.containing(db, event, offset, offset + 1)
                if current is None:
                    raise RuntimeError('indexed reference outside all paragraphs')
            else:
                current = next((Paragraph(i, start, end) for i, (start, end) in ranges if offset < end), Paragraph())
        return current

    return at


def _range(db, event, offset, end):
    with open_text(db, event) as blob:
        blob.seek(offset)
        return blob.read(end - offset)


def portion(db, event, size, offset, count):
    if offset >= size:
        raise Problem('invalid_offset', 'offset outside the original')
    end = min(size, offset + count)
    raw = _range(db, event, offset, end)
    if len(raw) != end - offset:
        raise Problem('storage_error', 'incomplete original', 503)
    try:
        return utf_8_decode(raw, 'strict', end == size)[0]
    except UnicodeDecodeError:
        raise Problem('invalid_offset', 'start at a UTF-8 character boundary') from None


def preview(db, item, characters, *, ref='message_id'):
    span = Span(item[ref], 0, item.pop('body_bytes'))
    if faded(db, span.event):
        item.update(preview={'faded': True}, truncated=False)
        return
    item['preview'], item['truncated'] = span.render(db, characters)


def prefix(db, event, size, field):
    if faded(db, event):
        return {field: {'faded': True}}
    text, clipped = Span(event, 0, size).render(db, SEARCH_WINDOW_CHARS)
    return {field + '_preview': text + '…'} if clipped else {field: text}


def fill(db, items, *, ref='message_id', field='body', preview=False, space=False, cursor=None):
    for item in items:
        if preview:
            item.update(prefix(db, item[ref], item.pop('body_bytes'), field))
        else:
            detail(db, item, ref=ref, field=field, space=space, position=item[cursor] if cursor else None)


def message_window(db, anchor, direction, adjacent):
    """Each source supplies visible neighbors nearest first. Only open the displayed excerpts."""
    radius = 3
    limit = radius if direction == 'around' else 2 * radius
    before = adjacent(True, limit + 1) if direction != 'later' else []
    after = adjacent(False, limit + 1) if direction != 'earlier' else []
    middle = [anchor] if direction == 'around' else []
    items = before[:limit][::-1] + middle + after[:limit]
    fill(db, items, preview=True)
    # On a one-sided page the original itself lies beyond the opposite edge.
    return dict(message_id=anchor['message_id'], direction=direction, items=items,
                has_earlier=len(before) > limit or direction == 'later',
                has_later=len(after) > limit or direction == 'earlier')


def message_detail(db, item, data, *, space=False):
    # Only scan the one authorized original, and only on a located read.
    if not (number := data.get('paragraph')) or faded(db, item['message_id']):
        return detail(db, item, space=space)
    for index, (start, end) in enumerate(paragraphs(db, item['message_id']), 1):
        if index == number:
            item.update(paragraph=number, body_bytes=end - start)
            return detail(db, item, start=start, space=space)
    raise Problem('not_found', 'check the paragraph on this message', 404)


def detail(db, item, *, ref='message_id', field='body', start=0, space=False, position=None):
    owner = ('space-message' if space else 'message') if ref == 'message_id' else None
    if owner:
        row = db.execute("SELECT result->>'respond_until' FROM events WHERE id=?",
                         (item[ref],)).fetchone()
        if roles := statements.work_roles(db, item[ref]):
            item['roles'] = roles
        if row and row[0] is not None:
            item['respond_until'] = row[0]
    item[field] = Span(item[ref], start, item.pop('body_bytes'), owner=owner, position=position)
    return item


def matching_page(rows, match, cursor='seq', *, limit=None):
    """Filter originals before counting a page; resume at its last visible row."""
    limit = limit or parameters.QUERY_PAGE_SIZE
    items = []
    for row in rows:
        if item := match(row):
            if len(items) == limit:
                return dict(items=items, next_before=items[-1][cursor])
            items.append(item)
    return dict(items=items, next_before=None)


def _first(db, event, source, keyword, margin):
    """Match text in characters; compare addresses in compact UTF-8 byte coordinates."""
    needle, checks = references.search_pattern(keyword)
    checks = [(delta, references.resolve(db, target)) for delta, target in checks]
    pattern = re.compile(re.escape(needle), re.I | re.ASCII)
    tail, offset, position = '', 0, 0
    for block in source:
        text = tail + block
        index = byte = 0
        addresses = None
        while hit := pattern.search(text, index):
            if not checks:
                return offset, position, hit
            if addresses is None:
                addresses = dict(references.positions(db, event, position, text.encode()))
            # Advance once, even for overlapping candidates in a dense object list.
            start = byte + len(text[index:hit.start()].encode())
            if all(references.matches(references.resolve(db, addresses.get(start + delta)), target) for delta, target in checks):
                return offset, position, hit
            index = hit.start() + 1
            byte = start + len(text[hit.start()].encode())
        cut = max(0, len(text) - len(needle) + 1 - margin)
        offset += cut
        position += len(text[:cut].encode())
        tail = text[cut:]
    return offset, position, None


def _window(db, event, source, offset, hit):
    text = hit.string
    start = max(0, hit.start() - LEFT_CONTEXT)
    end = start + max(SEARCH_WINDOW_CHARS, LEFT_CONTEXT + len(hit[0]))
    if len(text) <= end:
        text += next(source, '')
    if not offset and len(text) <= SEARCH_WINDOW_CHARS:
        return references.render(db, event, 0, text), False
    position = offset + len(text[:start].encode())
    return _render_window(db, event, position, text[start:end], left=bool(position), right=len(text) > end), True


def _render_window(db, event, position, text, *, left, right):
    rendered = references.render(db, event, position, text)
    return ('…' if left else '') + rendered + ('…' if right else '')


def find(db, event, keyword, *, excerpt=None, with_offset=False):
    """Return a position or an excerpt (optionally with its position) in one scan."""
    source = chunks(db, event)
    offset, position, hit = _first(db, event, source, keyword, LEFT_CONTEXT if excerpt else 0)
    if not excerpt:
        return offset + hit.start() if hit else -1
    if not hit:
        return None if keyword else {excerpt: ''}
    text, clipped = _window(db, event, source, position, hit)
    result = {excerpt + '_preview' if clipped else excerpt: text}
    if with_offset:
        result['match_offset'] = offset + hit.start()
    return result


def passage(db, event, keyword, index):
    """Locate the whole match in this edition's UTF-8 ranges, never just its first word."""
    source = chunks(db, event)
    _, offset, hit = _first(db, event, source, keyword, LEFT_CONTEXT)
    if hit:
        start = offset + len(hit.string[:hit.start()].encode())
        end = start + len(hit[0].encode())
        paragraph = index.containing(db, event, start, end)
        text, _ = _window(db, event, source, offset, hit)
        return dict(excerpt=text, matched_paragraph=paragraph.number if paragraph else None)
