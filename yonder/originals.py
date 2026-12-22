"""One immutable UTF-8 original per event. Wire and storage boundaries are independent."""
from base64 import b64decode
from codecs import getincrementaldecoder, utf_8_decode
from hashlib import sha256
from io import BytesIO
import os
import re

from .common import MAX_REPLY, encode
from .store import Problem, utc_now

BLOCK = 64 * 1024
INLINE_BYTES = MAX_REPLY // 2  # Reserve space for context, metadata and the encrypted envelope.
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


def receive(directory, call, stack):
    """Under the single writer. Only the signed sender can advance this exact input."""
    body = call.data['body']
    try:
        part = b64decode(body['part'], validate=True)
    except ValueError:
        part = b''
    if not part or len(part) + body['offset'] > body['bytes']:
        raise Problem('invalid_size', 'check original bytes')
    manifest = dict(bytes=body['bytes'], sha256=body['sha256'])
    scope = [call.credential, call.action, call.key, call.data | {'body': manifest}]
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
    call.data['body'] = source
    return None


def sweep(directory, *, connection, clock=utc_now):
    folder = directory / 'incoming'
    if folder.exists():
        cutoff = clock() / 1000 - 3600
        with os.scandir(folder) as files:
            for entry in files:
                if re.fullmatch('[0-9a-f]{64}', entry.name) and entry.stat().st_mtime < cutoff:
                    os.unlink(entry.path)


def verified_digest(data, expected):
    """Hash exactly encode(parsed_input), even for a retry sent with different framing."""
    source = data['body']
    prefix, suffix = encode(data | {'body': ''}).split(b'"body":""', 1)
    request = sha256(prefix + b'"body":"')
    content = sha256()
    decoder = getincrementaldecoder('utf-8')()
    nonblank = False
    try:
        while raw := source.read(BLOCK):
            content.update(raw)
            text = decoder.decode(raw)
            if '\x00' in text:
                raise Problem(*INVALID)
            nonblank = nonblank or bool(text.strip())
            request.update(encode(text)[1:-1])
        decoder.decode(b'', final=True)
    except UnicodeDecodeError:
        raise Problem(*INVALID) from None
    if not nonblank:
        raise Problem(*INVALID)
    if content.hexdigest() != expected:
        raise Problem('invalid_original', 'retry with the complete original')
    request.update(b'"' + suffix)
    source.seek(0)
    return request.digest()


def save(db, event, body):
    source = BytesIO(body.encode()) if isinstance(body, str) else body
    size = 0
    while raw := source.read(BLOCK):
        db.execute('INSERT INTO originals VALUES (?,?,?)', (event, size, raw))
        size += len(raw)
    return size


def blocks(db, event):
    decoder = getincrementaldecoder('utf-8')()
    for raw, in db.execute('SELECT content FROM originals WHERE event_id=? ORDER BY offset', (event,)):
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


def index_paragraphs(db, article):
    db.executemany('INSERT INTO article_paragraphs VALUES (?,?,?,?)',
                   ((article, i, start, end) for i, (start, end) in enumerate(paragraphs(db, article), 1)))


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


def preview(db, item, characters):
    text = portion(db, item['message_id'], item.pop('body_bytes'), 0, 4 * (characters + 1))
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


def find(db, event, keyword, *, excerpt=None):
    """First literal match as a character offset, or a window for the requested field."""
    pattern = re.compile(re.escape(keyword), re.I | re.ASCII)
    source = blocks(db, event)
    tail, offset = '', 0
    margin = 48 if excerpt else 0
    for block in source:
        text = tail + block
        if hit := pattern.search(text):
            if not excerpt:
                return offset + hit.start()
            start = max(0, hit.start() - margin)
            end = start + max(160, margin + len(keyword))
            if len(text) <= end:
                text += next(source, '')
            if not offset and len(text) <= 160:
                return {excerpt: text}
            left = '…' if offset + start else ''
            right = '…' if len(text) > end else ''
            return {excerpt + '_preview': left + text[start:end] + right}
        cut = max(0, len(text) - len(keyword) + 1 - margin)
        offset += cut
        tail = text[cut:]
    if excerpt:
        return None if keyword else {excerpt: ''}
    return -1
