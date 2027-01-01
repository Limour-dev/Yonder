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
from . import cli_request, enclosures, text_refs
from .question import frames
from .cli_request import InvalidRequest
from .common import BLOCK, ORIGINAL_WRITES, SEALED_PREFIX, SEND_FORMS, encode, original_field, valid_id
from .receipts import CACHE_ERROR, Pending, finish, reservation
from .secret_files import read_input


@dataclass(frozen=True)
class Original:
    """Expanded once: inline text or the digest and open file of an upload."""
    body: str
    source: BinaryIO | None = None
    size: int | None = None
    references: frozenset = frozenset()


@contextmanager
def prepare(action, stream, *, literal, ciphertext=None, parcels=()):
    first = stream.read(BLOCK + 1) if action in ORIGINAL_WRITES else read_input(stream)
    if ciphertext is None and (action not in ORIGINAL_WRITES or len(first) <= BLOCK):
        yield Original(text_refs.expand(cli_request.body(action, first), verbatim=literal, parcels=parcels))
        return
    with TemporaryFile() as source:
        references = set()
        if ciphertext is None:
            digest = spool(source, first, stream, references, literal=literal, parcels=parcels)
        else:
            spool_sealed(source, first, stream, ciphertext)
            digest = ciphertext
        yield Original(digest, source, source.tell(), frozenset(references))


def write(session, action, data, key, literal, stdin, receipts):
    if not cli_request.needs_input(action, data):
        return submit(session, action, data, key, receipts)
    stream = BytesIO(data.pop('body').encode()) if 'body' in data else stdin
    with prepare(action, stream, literal=literal, ciphertext=data.pop('ciphertext_sha256', None)) as original:
        return submit(session, action, data, key, receipts, original)


def spool(source, first, stream, references, *, literal, parcels=()):
    digest = hashlib.sha256()
    nonblank = False
    try:
        chunks = chain([first], iter(lambda: stream.read(BLOCK), b''))
        for raw in text_refs.expand_chunks(chunks, verbatim=literal, parcels=parcels):
            # Expansion emits whole frames, even when a short code crossed input blocks.
            text = raw.decode()
            references.update(frames(text, 'QC'))
            nonblank = nonblank or bool(text.strip())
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


def dispatch(session, action, data, key, original=None, *, pending=None):
    if action == 'group':
        status, me = session.membership
        if status != 200:
            return status, me
        action = 'set-inlet'
        data = dict(data, member_ids=[me['member_id'], *data['member_ids']], history_policy='fixed',
                    sender_policy='reader', notification_policy='readers')
    action, data = delivery_fields(action, data)
    refs = set(frames(data, 'QC'))
    if original:
        refs.update(original.references)
    if refs:
        data = enclosures.prepare(session, action, data, refs, key, pending, original.size if original else None)
    send, member = session.send, session.member
    if action == 'send' and data.keys() & {'member_id', 'room_id'}:
        # Automatic, explicit and batch keys all pin the epoch before the first write.
        status, window = send(member, 'mail-window', {}, '')
        if status != 200:
            return status, window
        if 'member_id' in data and data['member_id'] == window.get('member_id') and 'memory_id' not in data:
            raise InvalidRequest('invalid_fields', '自寄请用 send me 单独加密。')
        path = session.paths.home / 'writes.sqlite3'
        data = dict(data, mail_epoch=delivery_window(path, key, window))
    return deliver(send, member, action, data, key, original.source if original else None)


def expand_fields(action, data, target):
    """Resolve attachments and prose after freezing the destination."""
    for link in data.get('relations', ()):
        target.expand(link, action)
    if drafts := data.pop('draft_sources', None):
        refs = [text_refs.parse_location(code) for code in drafts]
        ids = dict(draft_ids=[base for base, _ in refs])
        target.expand(ids)
        field = 'citations' if action == 'write-draft' else 'draft_sources'
        for draft, (_, suffix) in zip(ids['draft_ids'], refs, strict=True):
            source = dict(draft_id=draft)
            if suffix:
                source['paragraph'] = int(suffix[1:])
            elif action == 'write-draft':
                raise cli_request.InvalidRequest('invalid_reference', '请用 ⟬F3:2⟭ 这样的短码指明手稿出处的段落。')
            data.setdefault(field, []).append(source)
    if action in ('place-reference', 'take-reference'):
        data['reference'] = text_refs.expand(data.pop('display_ref'), references_only=True, placement=True)
    if 'keyword' in data:
        data['keyword'] = text_refs.expand(data['keyword'], private=bool(data.get('mailbox')), references_only=True)
    literal = data.pop('literal', False)
    if 'statement' in data:
        data['statement'] = text_refs.expand(data['statement'], verbatim=literal)
    return literal


def delivery_fields(action, data):
    if action == 'chat':
        data = dict(data, public=True)
    elif action == 'publish-profile':
        data = data.copy()
        data['describe'] = data.pop('object_id', 'self')
    return ('send' if action in SEND_FORMS else action), data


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
    size = None
    if original is not None:
        data = data | dict(body=original.body)
        size = original.size
    condition = session.marks.condition(action, data)
    if key is not None:
        # An explicit retry must carry the original condition, not a new observation.
        if condition is not None:
            raise InvalidRequest('missing_version', 'supply the original version fields with an explicit --retry')
        return dispatch(session, action, data, key, original)
    try:
        with reservation(session) as db:
            pending = Pending.reserve(db, session, action, data, upload_size=size, condition=condition)
            if condition:
                data = data | condition.fields(pending.version)
    except OSError:
        return 1, CACHE_ERROR.copy()
    return send_pending(session, action, data, pending, receipts, original)


def send_pending(session, action, data, pending, receipts, original=None):
    try:
        status, result = dispatch(session, action, data, pending.token, original, pending=pending)
    except InvalidRequest as err:
        status, result = 400, err.result
    except WrongOrigin:
        raise  # A changed guild cannot speak for the original one.
    except (OSError, HTTPException, ValueError, EOFError) as err:
        status, result = 1, dict(error='client_error', reason=getattr(err, 'reason', type(err).__name__))
    return finish(pending, status, result, receipts)
