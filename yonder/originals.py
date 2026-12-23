"""One immutable UTF-8 original per event. Wire and storage boundaries are independent."""
from base64 import b64decode
from codecs import getincrementaldecoder, utf_8_decode
from hashlib import sha256
from io import BytesIO
import os
import re

from .common import MAX_REPLY, encode
from .parameters import PAGE_SIZE
from .store import Problem, utc_now

BLOCK = 64 * 1024
INLINE_BYTES = MAX_REPLY // 2  # Reserve space for context, metadata and the encrypted envelope.
LEFT_CONTEXT = 48  # Characters before a match, including across storage blocks.
INVALID = ('invalid_text', 'expected nonblank UTF-8 without NUL')


def validate(body):
    if isinstance(body, str):
        if not body.strip() or '\x00' in body:
            raise Problem(*INVALID)
        return
    if (not isinstance(body, dict) or body.keys() != {'bytes', 'sha256', 'offset', 'part'} or
            type(body['bytes']) is not int or type(body['offset']) is not int or
            not 0 <= body['offset'] < body['bytes'] or not isinstance(body['part'], str) or
            not isinstance(body['sha256'], str) or not re.fullmatch('[0-9a-f]{64}', body['sha256'])):
        raise Problem('invalid_fields', 'check original size, digest and byte position')


def receive(directory, call, stack, field):
    """Under the single writer. Only the signed sender can advance this exact input."""
    return stage(directory, call.credential, call.action, call.key, call.data, stack, field)


def stage(directory, credential, action, key, data, stack, field):
    body = data[field]
    try:
        part = b64decode(body['part'], validate=True)
    except ValueError:
        part = b''
    if not part or len(part) + body['offset'] > body['bytes']:
        raise Problem('invalid_size', 'check original bytes')
    manifest = dict(bytes=body['bytes'], sha256=body['sha256'])
    scope = [credential, action, key, data | {field: manifest}]
    folder = directory / 'incoming'
    folder.mkdir(mode=0o700, exist_ok=True)
    path = folder / sha256(encode(scope)).hexdigest()
    source = stack.enter_context(open(path, 'a+b', opener=lambda name, flags: os.open(name, flags, 0o600)))
    if source.tell() == body['offset']:
        source.write(part)
        source.flush()
    if source.tell() < body['bytes']:
        return source.tell()
    # The open descriptor now owns the bytes. No completed or rejected draft to sweep.
    path.unlink()
    source.seek(0)
    data[field] = source
    return None


def sweep(directory, *, connection, clock=utc_now):
    folder = directory / 'incoming'
    if folder.exists():
        cutoff = clock() / 1000 - 3600
        with os.scandir(folder) as files:
            for entry in files:
                if re.fullmatch('[0-9a-f]{64}', entry.name) and entry.stat().st_mtime < cutoff:
                    os.unlink(entry.path)


def stream_digest(data, field, size, blocks, expected=None):
    """Hash encode(parsed_input) in key order. Sorted notes precede the main text."""
    request, content = sha256(), sha256()
    pending = b''

    def string(length):
        nonlocal pending
        request.update(b'"')
        decoder = getincrementaldecoder('utf-8')()
        nonblank = False
        while length > 0:
            if not pending:
                pending = next(blocks, b'')
                if not pending:
                    raise Problem('invalid_original', 'missing original bytes')
                content.update(pending)
            raw, pending = pending[:length], pending[length:]
            length -= len(raw)
            text = decoder.decode(raw, final=not length)
            if '\x00' in text:
                raise Problem(*INVALID)
            nonblank = nonblank or bool(text.strip())
            request.update(encode(text)[1:-1])
        if not nonblank:
            raise Problem(*INVALID)
        request.update(b'"')

    def mapping(values, notes=False):
        request.update(b'{')
        for i, key in enumerate(sorted(values)):
            request.update((b',' if i else b'') + encode(key) + b':')
            if notes:
                string(values[key])
            elif key == 'communication':
                mapping(values[key], True)
            elif key == field:
                string(size)
            else:
                request.update(encode(values[key]))
        request.update(b'}')

    try:
        mapping(data)
    except UnicodeDecodeError:
        raise Problem(*INVALID) from None
    if pending or next(blocks, None) is not None or (expected and content.hexdigest() != expected):
        raise Problem('invalid_original', 'retry with the complete original')
    return request.digest()


def verified_digest(data, field, manifest):
    source = data[field]
    size = manifest['bytes'] - sum(data.get('communication', {}).values())
    result = stream_digest(data, field, size, iter(lambda: source.read(BLOCK), b''), manifest['sha256'])
    source.seek(0)
    return result


def stored_digest(db, event, data, field):
    def source():
        pos = 0
        for offset, raw in db.execute('SELECT offset,content FROM originals WHERE event_id=? ORDER BY offset', (event,)):
            if offset != pos:
                raise Problem('invalid_original', 'missing original bytes')
            yield raw
            pos += len(raw)
    return stream_digest(data, field, data[field], source())


def save_terms(db, event, criteria, notes):
    if isinstance(criteria, str):
        criteria = ''.join(notes[k] for k in sorted(notes)) + criteria
        notes = {k: len(v.encode()) for k, v in notes.items()}
    total = save(db, event, criteria)
    return total - sum(notes.values()), notes


def save(db, event, body):
    source = BytesIO(body.encode()) if isinstance(body, str) else body
    size = 0
    while raw := source.read(BLOCK):
        db.execute('INSERT INTO originals VALUES (?,?,?)', (event, size, raw))
        size += len(raw)
    return size


def blocks(db, event, start=0):
    decoder = getincrementaldecoder('utf-8')()
    rows = db.execute('SELECT content FROM originals WHERE event_id=? AND offset>=? ORDER BY offset',
                      (event, start - start % BLOCK))
    skip = start % BLOCK
    for raw, in rows:
        yield decoder.decode(raw[skip:])
        skip = 0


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


def index_paragraphs(db, event, *, draft=False):
    table = 'draft_paragraphs' if draft else 'article_paragraphs'
    db.executemany(f'INSERT INTO {table} VALUES (?,?,?,?)',
                   ((event, i, start, end) for i, (start, end) in enumerate(paragraphs(db, event), 1)))


def portion(db, event, size, offset, count):
    if offset >= size:
        raise Problem('invalid_offset', 'offset outside the original')
    end = min(size, offset + count)
    start = offset - offset % BLOCK
    rows = db.execute('''SELECT offset,content FROM originals WHERE event_id=? AND offset>=? AND offset<?
                         ORDER BY offset''', (event, start, end))
    raw = b''.join(block[max(0, offset-pos):end-pos] for pos, block in rows)
    if len(raw) != end - offset:
        raise Problem('storage_error', 'incomplete original', 503)
    try:
        return utf_8_decode(raw, 'strict', end == size)[0]
    except UnicodeDecodeError:
        raise Problem('invalid_offset', 'start at a UTF-8 character boundary') from None


def preview(db, item, characters, *, ref='message_id'):
    text = portion(db, item[ref], item.pop('body_bytes'), 0, 4 * (characters + 1))
    item.update(preview=text[:characters], truncated=len(text) > characters)


def fill(db, items, budget=INLINE_BYTES, *, ref='message_id', field='body'):
    """Return the length of the whole prefix. Only byte counts travel for the rest."""
    return pack(db, ((item, ref, field) for item in items), budget)


def pack(db, fields, budget=INLINE_BYTES, *, start=0):
    """Inline a whole prefix of originals, sharing one budget across fields."""
    count = 0
    for item, ref, field in fields:
        size = item['body_bytes']
        if size > budget:
            break
        text = portion(db, item[ref], start + size, start, budget) if size else ''
        budget -= len(encode(text))
        if budget < 0:
            break
        del item['body_bytes']
        item[field] = text
        count += 1
    return count


def detail(db, item, offset, *, ref='message_id', field='body', start=0):
    if offset is None:
        pack(db, [(item, ref, field)], start=start)
        return item
    return chunk(db, ref, item[ref], offset, item[ref], start, start + item['body_bytes'])


def chunk(db, ref, target, offset, event, start, end):
    # A byte can cost six in JSON. Leave incomplete characters for the next read.
    text = portion(db, event, end, start + offset, (INLINE_BYTES - 2) // 6)
    return {ref: target, 'body_bytes': end - start, 'body_offset': offset, 'body_part': text}


def named(db, item, ref, data, fields):
    """Only the caller's visible fields, each an immutable (event, start, end) byte range."""
    if 'body_offset' in data:
        field, offset = data['body_field'], data['body_offset']
        if field not in fields:
            raise Problem('not_found', 'check current reading access', 404)
        return chunk(db, ref, item[ref], offset, *fields[field])
    budget = INLINE_BYTES
    for field, (event, start, end) in fields.items():
        if end - start <= budget:
            text = portion(db, event, end, start, budget)
            cost = len(encode(text))
            if cost <= budget:
                item[field] = text
                budget -= cost
                continue
        item.setdefault('deferred', {})[field] = end - start
    return item


def evidence_fields(page, action):
    # Enumerate only what the domain has disclosed in this snapshot.
    if action == 'show':
        court = page.get('arbitration', {})
        if 'appeal_bytes' in court:
            yield court, 'appeal_body', court['case_id'], court.pop('appeal_bytes')
        rows = [page.get('submission'), page.get('dispute'), *court.get('ballots', ()),
                *court.get('initial', {}).get('ballots', ())]
        for row in rows:
            if row and (size := row.pop('body_bytes', None)):
                yield row, 'body', row['event_id'], size
    else:
        for row in page['items']:
            if 'body_bytes' in row:
                ref = 'event_id' if action == 'failures' else 'report_id'
                yield row, 'body', row[ref], row.pop('body_bytes')
            if row.get('reason'):
                yield row, 'reason', row['ruling_id'], row.pop('reason')
            for name in ('appeal', 'lift_reason'):
                if name + '_bytes' in row:
                    yield row, name, row.pop(name + '_id'), row.pop(name + '_bytes')


def evidence(db, page, action, requested, query):
    budget = INLINE_BYTES // 2
    for row, field, event, size in evidence_fields(page, action):
        if requested:
            ref, offset = requested
            if ref == f'{event:016x}' and type(offset) is int and 0 <= offset < size:
                return chunk(db, 'evidence_id', event, offset, event, 0, size)
            continue
        row.pop(field, None)
        if query.get('preview'):
            row[field + '_bytes'] = size
            continue
        if size <= budget:
            text = portion(db, event, size, 0, size)
            cost = len(encode(text))
            if cost <= budget:
                row[field] = text
                budget -= cost
                continue
        row.setdefault('original_refs', {})[field] = dict(action=action, ref='evidence_id', size=size,
                                                         query=query | dict(evidence_id=event))
    if requested:
        raise Problem('not_found', 'check current evidence access', 404)
    return page


def matching_page(rows, match, cursor='seq'):
    """Filter originals before counting a page; resume at its last visible row."""
    items = []
    for row in rows:
        if item := match(row):
            if len(items) == PAGE_SIZE:
                return dict(items=items, next_before=items[-1][cursor])
            items.append(item)
    return dict(items=items, next_before=None)


def _first(source, keyword, margin, *, byte_offset=False):
    """Keep enough overlap for both a split match and its left context."""
    pattern = re.compile(re.escape(keyword), re.I | re.ASCII)
    tail, offset = '', 0
    for block in source:
        text = tail + block
        if hit := pattern.search(text):
            return offset, hit
        cut = max(0, len(text) - len(keyword) + 1 - margin)
        offset += len(text[:cut].encode()) if byte_offset else cut
        tail = text[cut:]
    return offset, None


def _window(source, offset, hit):
    text = hit.string
    start = max(0, hit.start() - LEFT_CONTEXT)
    end = start + max(160, LEFT_CONTEXT + len(hit[0]))
    if len(text) <= end:
        text += next(source, '')
    if not offset and len(text) <= 160:
        return text, False
    left = '…' if offset or start else ''
    right = '…' if len(text) > end else ''
    return left + text[start:end] + right, True


def find(db, event, keyword, *, excerpt=None):
    """First literal match as a character offset, or a window for the requested field."""
    source = blocks(db, event)
    offset, hit = _first(source, keyword, LEFT_CONTEXT if excerpt else 0)
    if not excerpt:
        return offset + hit.start() if hit else -1
    if not hit:
        return None if keyword else {excerpt: ''}
    text, clipped = _window(source, offset, hit)
    return {excerpt + '_preview' if clipped else excerpt: text}


def passage(db, event, keyword, *, draft=False):
    """Locate the whole match in this edition's UTF-8 ranges, never just its first word."""
    source = blocks(db, event)
    offset, hit = _first(source, keyword, LEFT_CONTEXT, byte_offset=True)
    if hit:
        start = offset + len(hit.string[:hit.start()].encode())
        end = start + len(hit[0].encode())
        kind = 'draft' if draft else 'article'
        row = db.execute(f'''SELECT paragraph FROM {kind}_paragraphs
                             WHERE {kind}_id=? AND start<=? AND end>=?''', (event, start, end)).fetchone()
        text, _ = _window(source, offset, hit)
        return dict(excerpt=text, matched_paragraph=row[0] if row else None)
