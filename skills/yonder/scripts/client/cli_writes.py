"""Prepare an original once. Dispatch only after its operation key is known."""
from base64 import b64decode, b64encode
from contextlib import contextmanager
from dataclasses import dataclass
from itertools import chain
import hashlib
from http.client import HTTPException
from io import BytesIO
from tempfile import TemporaryFile
from typing import BinaryIO

from .addresses import WrongOrigin
from .brief import private_database
from . import cli_request, text_refs
from .cli_request import InvalidRequest
from .common import BLOCK, ORIGINAL_WRITES, SEALED_PREFIX, encode, original_field, valid_id
from .receipts import CACHE_ERROR, Pending, finish, reservation
from .secret_files import read_input


@dataclass(frozen=True)
class Original:
    """Expanded once: inline text or the digest and open file of an upload."""
    body: str
    source: BinaryIO | None = None
    size: int | None = None


@contextmanager
def prepare(action, stream, *, literal, ciphertext=None):
    first = stream.read(BLOCK + 1) if action in ORIGINAL_WRITES else read_input(stream)
    if ciphertext is None and (action not in ORIGINAL_WRITES or len(first) <= BLOCK):
        yield Original(text_refs.expand(cli_request.body(action, first), verbatim=literal))
        return
    with TemporaryFile() as source:
        if ciphertext is None:
            digest = spool(source, first, stream, literal=literal)
        else:
            spool_sealed(source, first, stream, ciphertext)
            digest = ciphertext
        yield Original(digest, source, source.tell())


def write(session, action, data, key, literal, stdin, receipts):
    if not cli_request.needs_input(action, data):
        return submit(session, action, data, key, receipts)
    stream = BytesIO(data.pop('body').encode()) if 'body' in data else stdin
    with prepare(action, stream, literal=literal, ciphertext=data.pop('ciphertext_sha256', None)) as original:
        return submit(session, action, data, key, receipts, original)


def spool(source, first, stream, *, literal):
    digest = hashlib.sha256()
    nonblank = False
    try:
        chunks = chain([first], iter(lambda: stream.read(BLOCK), b''))
        for raw in text_refs.expand_chunks(chunks, verbatim=literal):
            nonblank = nonblank or bool(raw.decode().strip())
            digest.update(raw)
            source.write(raw)
    except UnicodeDecodeError:
        raise InvalidRequest('invalid_text', 'expected UTF-8; nothing sent') from None
    if not nonblank:
        raise InvalidRequest('invalid_text', 'use nonblank text; nothing sent')
    return digest.hexdigest()


def spool_sealed(source, first, stream, expected):
    """Validate the exact ciphertext before any challenge. Keep only a Base64 tail."""
    digest = hashlib.sha256()
    prefix = SEALED_PREFIX.encode()
    try:
        if not first.startswith(prefix):
            raise ValueError
        digest.update(prefix)
        source.write(prefix)
        block, tail, size = first[len(prefix):], b'', 0
        while block:
            digest.update(block)
            source.write(block)
            raw = tail + block
            cut = (len(raw) - 1) // 4 * 4
            chunk, tail = raw[:cut], raw[cut:]
            if b'=' in chunk:
                raise ValueError
            size += len(b64decode(chunk, validate=True))
            block = stream.read(BLOCK)
        end = b64decode(tail, validate=True)
        if b64encode(end) != tail or size + len(end) <= 1088 + 16 or digest.hexdigest() != expected:
            raise ValueError
    except ValueError:
        raise InvalidRequest('invalid_ciphertext', 'restore the original sealed file and SHA-256 from seal; nothing sent') from None


def delivery_window(path, key, window):
    # Follow the member, not a particular listener port or signing credential.
    guild, member = window['guild_id'], window['member_id']
    epoch = window['mail_epoch']
    if (not valid_id(guild) or not valid_id(member) or not isinstance(epoch, str)
            or len(epoch) != 64 or not all(c in '0123456789abcdef' for c in epoch)):
        raise ValueError('invalid mail window')
    intent = hashlib.sha256(encode([guild, member, key])).digest()
    with private_database(path) as db:
        db.execute('CREATE TABLE IF NOT EXISTS windows (intent BLOB PRIMARY KEY, epoch TEXT NOT NULL)')
        db.execute('INSERT OR IGNORE INTO windows VALUES (?,?)', (intent, epoch))
        return db.execute('SELECT epoch FROM windows WHERE intent=?', (intent,)).fetchone()[0]


def dispatch(session, action, data, key, source=None):
    send, member = session.send, session.member
    if action == 'chat':
        action, data = 'send', dict(data, public=True)
    elif action in ('dm', 'send'):
        # Automatic, explicit and batch keys all pin the epoch before the first write.
        status, window = send(member, 'mail-window', {}, '')
        if status != 200:
            return status, window
        if 'member_id' in data and data['member_id'] == window.get('member_id') and 'memory_id' not in data:
            raise InvalidRequest('invalid_fields', '自寄请用 send me 单独加密。')
        path = session.paths.home / 'writes.sqlite3'
        action, data = 'send', dict(data, mail_epoch=delivery_window(path, key, window))
    return deliver(send, member, action, data, key, source)


def deliver(send, member, action, data, key, source=None):
    field = original_field(action)
    if source is None:
        if field not in data:
            return send(member, action, data, key)
        raw = data[field].encode()
        if len(raw) <= BLOCK:
            return send(member, action, data, key)
        source = BytesIO(raw)
        data = data | {field: hashlib.sha256(raw).hexdigest()}
    return send(member, action, data, key, source=source)


def submit(session, action, data, key, receipts, original=None):
    source = size = None
    if original is not None:
        data = data | dict(body=original.body)
        source, size = original.source, original.size
    condition = session.marks.condition(action, data)
    if key is not None:
        # An explicit retry must carry the original condition, not a new observation.
        if condition is not None:
            raise InvalidRequest('missing_version', 'supply the original version fields with an explicit --retry')
        return dispatch(session, action, data, key, source)
    try:
        with reservation(session) as db:
            pending = Pending.reserve(db, session, action, data, upload_size=size, condition=condition)
            if condition:
                data = data | condition.fields(pending.version)
    except OSError:
        return 1, CACHE_ERROR.copy()
    return send_pending(session, action, data, pending, receipts, source)


def send_pending(session, action, data, pending, receipts, source=None):
    try:
        status, result = dispatch(session, action, data, pending.token, source)
    except InvalidRequest as err:
        status, result = 400, err.result
    except WrongOrigin:
        raise  # A changed guild cannot speak for the original one.
    except (OSError, HTTPException, ValueError, EOFError) as err:
        status, result = 1, dict(error='client_error', reason=getattr(err, 'reason', type(err).__name__))
    return finish(pending, status, result, receipts)
