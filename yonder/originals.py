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


def save(db, mid, body):
    source = BytesIO(body.encode()) if isinstance(body, str) else body
    size = 0
    while raw := source.read(BLOCK):
        db.execute('INSERT INTO originals VALUES (?,?,?)', (mid, size, raw))
        size += len(raw)
    return size


def portion(db, item, offset, count):
    size = item['body_bytes']
    if offset >= size:
        raise Problem('invalid_offset', 'offset outside the original')
    end = min(size, offset + count)
    start = offset - offset % BLOCK
    rows = db.execute('''SELECT offset,content FROM originals WHERE message_id=? AND offset>=? AND offset<?
                         ORDER BY offset''', (item['message_id'], start, end))
    raw = b''.join(block[max(0, offset-pos):end-pos] for pos, block in rows)
    if len(raw) != end - offset:
        raise Problem('storage_error', 'incomplete original', 503)
    try:
        return utf_8_decode(raw, 'strict', end == size)[0]
    except UnicodeDecodeError:
        raise Problem('invalid_offset', 'start at a UTF-8 character boundary') from None


def preview(db, item, characters):
    text = portion(db, item, 0, 4 * (characters + 1))
    del item['body_bytes']
    item.update(preview=text[:characters], truncated=len(text) > characters)


def fill(db, items, budget=INLINE_BYTES):
    """Return the length of the whole prefix. Only byte counts travel for the rest."""
    count = 0
    for item in items:
        if item['body_bytes'] > budget:
            break
        text = portion(db, item, 0, budget)
        budget -= len(encode(text))
        if budget < 0:
            break
        del item['body_bytes']
        item['body'] = text
        count += 1
    return count


def detail(db, item, offset):
    if offset is None:
        fill(db, [item])
        return item
    # A byte can cost six in JSON. Leave incomplete characters for the next read.
    text = portion(db, item, offset, (INLINE_BYTES - 2) // 6)
    return dict(message_id=item['message_id'], body_bytes=item['body_bytes'], body_offset=offset, body_part=text)


def find(db, mid, keyword):
    """Same ASCII folding and character offsets as SQLite lower/instr, across block edges."""
    needle = keyword.encode().lower()
    tail, offset = b'', 0
    decoder = getincrementaldecoder('utf-8')()
    for raw, in db.execute('SELECT content FROM originals WHERE message_id=? ORDER BY offset', (mid,)):
        block = tail + raw
        index = block.lower().find(needle)
        if index >= 0:
            return offset + len(decoder.decode(block[:index], final=True))
        cut = max(0, len(block) - len(needle) + 1)
        offset += len(decoder.decode(block[:cut]))
        tail = block[cut:]
    return -1
