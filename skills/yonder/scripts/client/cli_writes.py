"""Local write intents. Persist before dispatch; never persist bodies or receipts."""
from base64 import b64decode, b64encode
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from itertools import chain
import hashlib
from http.client import HTTPException
import secrets
from io import BytesIO
from tempfile import TemporaryFile
from typing import BinaryIO

from .brief import private_database
from . import cli_pages, cli_request, text_refs
from .cli_request import InvalidRequest
from .common import BLOCK, ORIGINAL_WRITES, SEALED_PREFIX, encode, original_field, valid_id
from .secret_files import read_input


CACHE_ERROR = dict(error='write_state_unavailable', hint='check private writes.sqlite3; verify any receipt before retrying')


class ReadMarkError(OSError):
    result = dict(error='read_mark_unconfirmed', hint='originals already output; recheck unread counts before acknowledging')


def mark_after_output(send, member, room, page, after_output):
    """Freeze only displayed letters, before presentation replaces IDs with short codes."""
    items = page['items']
    if not items:
        return
    if page['room']['room_id'] != room or not all(isinstance(m.get('body'), str) for m in items):
        raise ValueError('invalid unread page')
    ids = [m['message_id'] for m in items]

    def mark():
        try:
            status, _ = send(member, 'read-chat', dict(room_id=room, message_ids=ids), 'read:' + secrets.token_hex(16))
        except (OSError, HTTPException, EOFError, ValueError, KeyError, TypeError):
            raise ReadMarkError from None
        if status != 200:
            raise ReadMarkError

    if after_output is None:
        mark()
    else:
        after_output.append(mark)


def index(scope, action, target):
    return hashlib.sha256(scope + encode([action, target])).digest()


def observe(home, scope, action, result, after_output, *, compact=False):
    """Capture the exact object displayed, not a list, notification or fresh preflight."""
    if action in ('issue', 'clause') and valid_id(result.get('revision_id')):
        target = result[action + '_id']
        reader = cli_pages.reader(home)
        rows = [(index(scope, action, [reader, target]), int(result['revision_id'], 16))]
    elif action == 'space':
        rows = [(index(scope, action, result['space_id']), result['version'])]
    else:
        return
    if action == 'space' and result.get('backup'):
        rows.append((index(scope, 'backup', result['backup']['offer_id']), result['version']))

    def save():
        with private_database(home / 'writes.sqlite3') as db:
            schema(db)
            if action != 'space' and not reader:
                # Without a turn, a different observed version might belong to a
                # parallel reader. Require an explicit revision rather than guess.
                db.executemany('''INSERT INTO observed VALUES (?,?) ON CONFLICT(target)
                                  DO UPDATE SET version=NULL WHERE version IS NOT excluded.version''', rows)
            else:
                db.executemany('INSERT OR REPLACE INTO observed(target,version) VALUES (?,?)', rows)

    if after_output is None:
        save()
    else:
        after_output.append(save)


def schema(db):
    db.execute('CREATE TABLE IF NOT EXISTS observed (target BLOB PRIMARY KEY, version INTEGER)')
    db.execute('''CREATE TABLE IF NOT EXISTS pending (intent BLOB PRIMARY KEY, token TEXT NOT NULL,
                  version INTEGER, shared INTEGER DEFAULT 0)''')


def revision(home, scope, action, data):
    if action not in ('edit-issue', 'edit-clause', 'fill-clause', 'delete-clause') or 'revision_id' in data:
        return
    kind = action.split('-')[1]
    key = index(scope, kind, [cli_pages.reader(home), data[kind + '_id']])
    with private_database(home / 'writes.sqlite3') as db:
        schema(db)
        row = db.execute('SELECT version FROM observed WHERE target=?', (key,)).fetchone()
    if not row or not row[0]:
        raise InvalidRequest('observation_required', '请先打开原件核对。读过不同版本时，请在原件后写明选定的版本短码。')
    data['revision_id'] = f'{row[0]:016x}'


def observed(db, scope, action, data):
    if action == 'use-backup':
        source, target = 'backup', data['offer_id']
    else:
        source, target = 'space', data['space_id']
    row = db.execute('SELECT version FROM observed WHERE target=?', (index(scope, source, target),)).fetchone()
    if not row:
        command = 'space' if source == 'backup' else source
        raise InvalidRequest('observation_required', f'inspect {command} on this device first; nothing sent')
    return row[0]


def reserve(path, scope, action, data, intent, missing):
    # Serialize only the lookup and reservation, not network I/O. Concurrent duplicates
    # get the same server receipt; a late completion must not clear a newer intent.
    with private_database(path) as db:
        db.execute('BEGIN IMMEDIATE')
        schema(db)
        row = db.execute('SELECT token,version FROM pending WHERE intent=?', (intent,)).fetchone()
        if row:
            db.execute('UPDATE pending SET shared=1 WHERE intent=?', (intent,))
            token, version = row
        else:
            token = 'auto:' + secrets.token_hex(16)
            version = observed(db, scope, action, data) if missing else None
            db.execute('INSERT INTO pending(intent,token,version) VALUES (?,?,?)', (intent, token, version))
        if missing and type(version) is not int:
            raise OSError('missing guard')
        return token, data | {'version': version} if missing else data, bool(row)


@dataclass(frozen=True)
class Original:
    """Expanded once: inline text or the digest and open file of an upload."""
    body: str
    source: BinaryIO | None = None


def input_stream(data, stdin):
    # A filled command supplies its own text, never a continuation on stdin.
    return BytesIO(data.pop('body').encode()) if 'body' in data else stdin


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
        yield Original(digest, source)


def write(session, action, data, key, literal, stdin, after_output):
    home, scope, send, member = session.paths.home, session.scope, session.send, session.member
    if not cli_request.needs_input(action, data):
        return submit(home, scope, send, member, action, data, key, after_output)
    if isinstance(data.get('body'), Original):
        prepared = nullcontext(data.pop('body'))  # Validated before making first contact.
    else:
        stream = input_stream(data, stdin)
        prepared = prepare(action, stream, literal=literal, ciphertext=data.pop('ciphertext_sha256', None))
    with prepared as original:
        return submit(home, scope, send, member, action, data | dict(body=original.body), key, after_output, original.source)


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


def dispatch(path, send, member, action, data, key, source=None):
    if action == 'chat':
        action, data = 'send', dict(data, public=True)
    elif action in ('dm', 'send'):
        # Automatic, explicit and batch keys all pin the epoch before the first write.
        status, window = send(member, 'mail-window', {}, '')
        if status != 200:
            return status, window
        if 'member_id' in data and data['member_id'] == window.get('member_id') and 'memory_id' not in data:
            raise InvalidRequest('invalid_fields', '自寄请用 send me 单独加密。')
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


def submit(home, scope, send, member, action, data, key, after_output, source=None):
    path = home / 'writes.sqlite3'
    missing = 'version' in data and data['version'] is None
    if key is not None:
        if missing:
            raise InvalidRequest('missing_version', 'supply the original version fields with an explicit --retry')
        return dispatch(path, send, member, action, data, key, source)

    # A literal message that looks like a digest must not reuse an upload's pending key.
    # Index the command *before* resolving an omitted version. Only a fresh reservation
    # may consult a later observation; a retry reuses both the guard and the token.
    intent = index(scope, action, data if source is None else [data, source.tell()])
    try:
        token, payload, resumed = reserve(path, scope, action, data, intent, missing)
    except OSError:
        return 1, CACHE_ERROR.copy()

    def clear(*, exclusive=False):
        with private_database(path) as db:
            db.execute('DELETE FROM pending WHERE intent=? AND token=? AND (shared=0 OR ?)',
                       (intent, token, not exclusive))

    try:
        status, result = dispatch(path, send, member, action, payload, token, source)
    except InvalidRequest:
        clear(exclusive=True)
        raise
    except (OSError, HTTPException, ValueError, EOFError) as err:
        status, result = 1, dict(error='client_error', reason=getattr(err, 'reason', type(err).__name__))
    result.pop('retry', None)
    if status == 200 and valid_id(result.get('event_id')):
        if after_output is None:
            clear()
        else:
            after_output.append(clear)
        if resumed:
            result['resumed'] = True
    elif result.get('error') == 'receipt_lost':
        return status, result | dict(hint='回执已不可核实，未重新投递。先与对方核对，不要换操作号补发。')
    elif result.get('recovery') == 'key_conflict':
        # Never turn a conflicting key into a second independent write.
        return status, result
    elif (400 <= status < 500 and status != 408 and result.get('outcome') != 'unknown'
          and result.get('recovery') not in ('retry', 'unavailable')):
        # A re-authentication failure cannot rule out an earlier commit. A stale
        # version rejected after server receipt lookup can release the old guard.
        stale = missing and result.get('recovery') == 'refresh' and result.get('error') in ('state_changed', 'space_changed')
        clear(exclusive=not stale)
    else:
        if status == 200:
            status, result = 1, dict(error='invalid_receipt')
        result['hint'] = '仍不能确认结果，请先核对原件或流水，不要另发。'
    return status, result
