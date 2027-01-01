"""Immutable UTF-8 originals. Each use has its own audience and download handle."""
from dataclasses import dataclass
from codecs import getincrementaldecoder, utf_8_decode
from hashlib import sha256
from io import BytesIO
from functools import lru_cache
import json
import re

from . import mailbox, parameters, references, statements
from .codes import ACTION
from .common import DAY_MS, encode, epoch_ms
from .store import Problem, connect, request_digest, utc_now

BLOCK = 64 * 1024  # Persisted offset alignment; independent of stream and response budgets.
INLINE_BYTES = 64 * 1024  # Total original bytes to embed in one response.
SEARCH_WINDOW_CHARS = 160
LEFT_CONTEXT = 48  # Characters before a match, including across storage blocks.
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


def parcel_proof(event, fingerprint, envelope, size):
    # Bind the custody-bearing part of the signed input independently of the prose.
    custody = {k: v for k, v in envelope.items() if k != 'enclosures'}
    return request_digest([event, fingerprint.hex(), custody, size])


def express(call, event, kind, destination, audience):
    source = call.data.get('original_id')
    original = root(call.db, source) if source else event
    call.db.execute('INSERT INTO expressions VALUES (?,?,?,?,?,?,?)',
                    (event, call.actor, original, source, kind, destination, audience))


def leave(call, event, destination, audience):
    save(call.db, event, call.data['body'])
    express(call, event, 'D', destination, audience)
    if title := call.data.get('title'):
        call.db.execute('INSERT INTO headings VALUES (?,?)', (event, title))


def record(call, event, digest, receipt):
    """Finish the original in the same transaction as its event and receipt."""
    db = call.db
    if db.schema != 'main' or receipt.get('sealed'):
        return
    signed = ACTION[call.action] in SIGNED
    if signed:
        field = 'body' if call.action == 'fulfil-promise' else 'statement'
        terms = call.data.copy()
        terms.pop(field, None)
        if 'original_id' not in terms:
            if field == 'body':
                size, = db.execute('SELECT delivery_bytes FROM promises WHERE promise_id=?', (terms['promise_id'],)).fetchone()
            else:
                size, = db.execute('SELECT statement_bytes FROM promises WHERE promise_id=?', (event,)).fetchone()
            terms[field] = size
        db.execute('INSERT INTO signature_proofs VALUES (?,?)',
                   (event, request_digest([event, digest.hex(), terms])))
    if 'original_id' not in call.data and (signed or 'body' in call.data or 'definitions' in call.data and call.action == 'register-question'):
        proof = None
        if receipt.get('object_ids'):
            header, size = db.execute('''SELECT header,body_bytes FROM letter_details JOIN messages USING(message_id)
                                         WHERE message_id=?''', (event,)).fetchone()
            proof = parcel_proof(event, digest, json.loads(header)['parcel'], size)
        db.execute('''INSERT INTO original_lives(root_id,born,size_bytes,parcel_proof)
                      SELECT ?,?,sum(length(content)),? FROM main.originals WHERE event_id=?''',
                   (event, call.now, proof, event))
    if signed or call.action in ('send', 'respond') and 'body' in call.data and 'describe' not in call.data:
        destination, = db.execute('SELECT object_id FROM events WHERE id=?', (event,)).fetchone()
        audience = 'terms' if signed else 'response' if call.action == 'respond' else 'channel'
        express(call, event, 'V' if signed else 'M', destination, audience)
    if roles := call.data.get('roles'):
        db.execute('INSERT INTO main.role_signatures VALUES (?,?,?)', (event, root(db, event), json.dumps(roles)))
    if call.action in ('publish-article', 'write-draft'):
        original = root(db, event)
        if not db.execute('SELECT 1 FROM paragraphs WHERE root_id=? LIMIT 1', (original,)).fetchone():
            db.executemany('INSERT INTO paragraphs VALUES (?,?,?,?)',
                           ((original, i, start, end) for i, (start, end) in enumerate(paragraphs(db, event), 1)))


def available(db, event, now, *, evidence=False):
    """Signing, forwarding and quoting do not extend the original's life."""
    original = root(db, event)
    row = db.execute('SELECT born,state FROM original_lives WHERE root_id=?', (original,)).fetchone()
    if not row:
        # Independent stores can serve their own readers, never supply reusable prose.
        if not evidence or original != event:
            return False
        if db.mailbox and db.execute('SELECT 1 FROM live.receipts WHERE id=?', (event,)).fetchone():
            return True
        return bool(db.execute('SELECT 1 FROM memories WHERE event_id=?', (event,)).fetchone())
    born, state = row
    if state in ('clearing', 'gone'):
        return False
    if now < expiry(born):
        return True
    return is_eternal(db, original)


def install(db):
    # Mailbox connections compose these views with their own shorter-lived store.
    if not db.mailbox and not hasattr(db, 'text_clock'):
        for name in ('text_blocks', 'mentions', 'text_claims'):
            db.execute(f'CREATE TEMP VIEW {name} AS SELECT * FROM main.{name} WHERE text_available(event_id)')
        db.execute('CREATE TEMP VIEW enclosures AS SELECT * FROM main.enclosures WHERE text_available(message_id)')


def bind(db, clock, now):
    """One snapshot for prose, search and relational inference. Never cache across calls."""
    if not hasattr(db, 'text_clock'):
        db.execute('CREATE TEMP VIEW definitions AS SELECT * FROM main.definitions WHERE text_available(root_id)')
        db.execute('''CREATE TEMP VIEW questions AS SELECT question_id,definition,roles FROM definitions d
                      WHERE NOT EXISTS(SELECT 1 FROM question_aliases WHERE alias_id=d.question_id) GROUP BY question_id''')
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
        WHERE state IN ('waiting','clearing') AND born<=? ORDER BY born,root_id LIMIT 1''',
                      (now - LIFETIME,)).fetchone()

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
                # A signed parcel duplicates private definitions. Retain only custody data.
                db.execute("""UPDATE letter_details SET header=json_remove(header,'$.parcel.enclosures')
                              WHERE message_id=? AND json_type(header,'$.parcel.enclosures') IS NOT NULL""", (event,))
            # Delete positions (and their claims) before block zero: its normal
            # cascade would otherwise remove an entire reference index at once.
            n = db.execute('''DELETE FROM original_references WHERE rowid IN
                (SELECT rowid FROM original_references WHERE event_id=? LIMIT ?)''', (event, budget)).rowcount
            if n < budget:
                n += db.execute('''DELETE FROM role_signatures WHERE event_id IN
                    (SELECT event_id FROM role_signatures WHERE root_id=? LIMIT ?)''', (event, budget - n)).rowcount
            if n < budget:
                n += db.execute('''DELETE FROM definitions WHERE root_id=? AND question_id IN
                    (SELECT question_id FROM definitions WHERE root_id=? LIMIT ?)''',
                                (event, event, budget - n)).rowcount
            if n < budget:
                n += db.execute('''DELETE FROM paragraphs WHERE root_id=? AND paragraph IN
                    (SELECT paragraph FROM paragraphs WHERE root_id=? LIMIT ?)''',
                                (event, event, budget - n)).rowcount
            if n < budget:
                n += db.execute('''DELETE FROM headings WHERE event_id IN (SELECT h.event_id FROM expressions x
                    JOIN headings h USING(event_id) WHERE x.root_id=? LIMIT ?)''', (event, budget - n)).rowcount
            if n < budget:
                n += db.execute('''DELETE FROM enclosures WHERE message_id=? AND question_id IN
                    (SELECT question_id FROM enclosures WHERE message_id=? LIMIT ?)''',
                                (event, event, budget - n)).rowcount
            if n < budget:
                n += db.execute('''DELETE FROM originals WHERE event_id=? AND offset IN
                    (SELECT offset FROM originals WHERE event_id=? ORDER BY offset DESC LIMIT ?)''',
                                (event, event, budget - n)).rowcount
            if n < budget:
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
    mailbox: str | None = None
    clock: object = utc_now
    guest: bool = False
    reader: int | None = None
    visibility: str | None = None

    def authorize(self, db):
        check_stream(db, self.span.event, self.clock)
        if self.guest and not db.execute('SELECT 1 FROM guest_shelf WHERE article_id=?', (self.span.event,)).fetchone():
            raise Problem(*UNAVAILABLE)
        if self.visibility and not self.mailbox:
            if db.execute('SELECT 1 FROM expressions WHERE event_id=?', (self.span.event,)).fetchone():
                if not db.execute(self.visibility, (self.reader, self.span.event, epoch_ms(self.clock()))).fetchone():
                    raise Problem(*UNAVAILABLE)

    def chunks(self, directory):
        position = 0
        if self.size == self.span.size:
            while position < self.size:
                raw = self._block(directory, position)
                position += len(raw)
                yield raw
            return
        # Materialize at most one bounded window; never pin a WAL snapshot across I/O.
        offset = self.span.start
        end = offset + self.span.size
        while offset < end:
            with connect(directory, readonly=True) as db:
                if self.mailbox:
                    db.execute('ATTACH DATABASE ? AS live', (self.mailbox,))
                    db.executescript(mailbox.VIEWS)
                    db.mailbox = self.mailbox
                mailbox.snapshot(db)
                self.authorize(db)
                if self.mailbox:
                    bind(db, self.clock, epoch_ms(self.clock()))
                raw = portion(db, self.span.event, end, offset, max(4, BLOCK // 16)).encode()
                expanded = references.expand(db, self.span.event, offset, raw)
            offset += len(raw)
            position += len(expanded)
            for index in range(0, len(expanded), parameters.STREAM_CHUNK_BYTES):
                yield expanded[index:index + parameters.STREAM_CHUNK_BYTES]
        if position != self.size:
            raise Problem('storage_error', 'incomplete original', 503)

    def read(self, directory, position):
        if self.size == self.span.size:
            return self._block(directory, position)
        for chunk in self.chunks(directory):
            if position < len(chunk):
                return chunk[position:]
            position -= len(chunk)
        raise Problem('invalid_offset', 'outside original')

    def _block(self, directory, position):
        # One short read per block: slow receivers cannot pin a WAL snapshot.
        offset = self.span.start + position
        with connect(directory, readonly=True) as db:
            db.execute('BEGIN')
            if not self.mailbox:  # Temporary blocks disappear with their live receipt.
                self.authorize(db)
            row = mailbox.original_block(db, self.mailbox, self.span.event, offset - offset % BLOCK)
        if row:
            length = min(self.size - position, parameters.STREAM_CHUNK_BYTES)
            part = row[0][offset % BLOCK:offset % BLOCK + length]
            if part:
                return part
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
                return Source(span, span.wire_size(db), mailbox.original_store(db, span.event), db.text_clock,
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


def wire_blocks(db, event):
    start = 0
    decoder = getincrementaldecoder('utf-8')()
    expected = 0
    for pos, block in db.execute('SELECT offset,content FROM text_blocks WHERE event_id=? ORDER BY offset', (event,)):
        if pos != expected:
            raise Problem('invalid_original', 'missing original bytes')
        expected += len(block)
        raw = decoder.decode(block).encode()
        if raw:
            yield references.expand(db, event, start, raw)
            start += len(raw)
    decoder.decode(b'', final=True)


def text_digest(db, event):
    digest = sha256()
    for block in wire_blocks(db, event):
        digest.update(block)
    return digest.hexdigest()


def stored_digest(db, event, data, field):
    size = Span(event, 0, data[field]).wire_size(db)
    return stream_digest(data, field, size, wire_blocks(db, event))




def is_eternal(db, event):
    """Internal fact for a root or use, never an access check. Recheck under the
    same BEGIN IMMEDIATE as reclamation, not when selecting candidates.
    """
    return db.execute(f"SELECT 1 FROM events WHERE action={ACTION['make-eternal']} AND object_id=?",
                      (root(db, event),)).fetchone() is not None


def complete(db, original, size):
    """Check every block boundary without loading the prose into the writer."""
    rows = db.execute('''SELECT offset,length(content) FROM main.originals
                         WHERE event_id=? ORDER BY offset''', (original,))
    end = 0
    for offset, length in rows:
        if offset != end or length != min(BLOCK, size - end) or not length:
            return False
        end += length
    return end == size > 0


def same_words(db, event, body):
    if isinstance(body, references.Stored):
        return root(db, event) == body.root
    if faded(db, event):
        return False
    source = BytesIO(body.encode()) if isinstance(body, str) else body
    try:
        for raw in wire_blocks(db, event):
            if source.read(len(raw)) != raw:
                return False
        return not source.read(1)
    finally:
        source.seek(0)


def compact(db, event, text):
    """Small inline originals use the same offset table as streamed originals."""
    if '\0' not in text:
        return text
    result = bytearray()
    references.save(db, event, BytesIO(text.encode()), BLOCK, lambda db, event, offset, raw: result.extend(raw))
    return result.decode()


def save(db, event, body):
    if isinstance(body, references.Stored):
        if db.schema != 'main':
            raise Problem('invalid_fields', 'reuse requires a complete persistent original')
        return body.size
    source = BytesIO(body.encode()) if isinstance(body, str) else body
    return references.save(db, event, source, BLOCK, mailbox.append_original)


def blocks(db, event):
    decoder = getincrementaldecoder('utf-8')()
    # Keep the ordering column in the projection so SQLite merges the indexed ranges.
    for _, raw in db.execute('SELECT offset,content FROM text_blocks WHERE event_id=? ORDER BY offset', (event,)):
        yield decoder.decode(raw)


def paragraphs(db, event):
    """Byte ranges of nonblank source lines, without buffering even one long line."""
    start = None
    line = pos = 0
    nonblank = after_cr = False
    for block in blocks(db, event):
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
    start = offset - offset % BLOCK
    rows = db.execute('''SELECT offset,content FROM text_blocks WHERE event_id=? AND offset>=? AND offset<?
                         ORDER BY offset''', (event, start, end))
    return b''.join(block[max(0, offset-pos):end-pos] for pos, block in rows)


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
        row = db.execute(f"SELECT result->>'respond_until' FROM {statements.receipts(db)} WHERE id=?",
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
    source = blocks(db, event)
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
    source = blocks(db, event)
    _, offset, hit = _first(db, event, source, keyword, LEFT_CONTEXT)
    if hit:
        start = offset + len(hit.string[:hit.start()].encode())
        end = start + len(hit[0].encode())
        paragraph = index.containing(db, event, start, end)
        text, _ = _window(db, event, source, offset, hit)
        return dict(excerpt=text, matched_paragraph=paragraph.number if paragraph else None)
