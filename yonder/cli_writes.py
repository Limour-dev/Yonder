"""Local write intents. Persist before dispatch; never persist bodies or receipts."""
from base64 import b64encode
from codecs import getincrementaldecoder
import hashlib
from http.client import HTTPException
import secrets
from io import BytesIO

from .brief import private_database
from .cli_request import InvalidRequest
from .common import COMMUNICATION, ORIGINAL_WRITES, MAX_BODY, encode, original_field, valid_id


CACHE_ERROR = dict(error='write_state_unavailable', hint='check private writes.sqlite3; verify any receipt before retrying')
GUARDS = ('version', 'revision', 'base_revision')


class ReadMarkError(OSError):
    result = dict(error='read_mark_unconfirmed', hint='originals already output; check inbox or unread --peek')


def mark_after_output(send, member, room, page, after_output):
    """Freeze only the displayed prefix, before presentation replaces IDs with short codes."""
    items = page['items']
    if not items:
        return
    if page['room']['room_id'] != room or not all(isinstance(m.get('body'), str) for m in items):
        raise ValueError('invalid unread page')
    ids = [m['message_id'] for m in items]

    def mark():
        pending = ids
        try:
            for attempt in range(2):
                data = dict(room_id=room, message_ids=pending)
                key = 'read:' + hashlib.sha256(encode(data)).hexdigest()
                status, result = send(member, 'read-chat', data, key)
                if status == 200:
                    return
                if attempt or status != 409 or result.get('error') != 'unread_changed':
                    break
                # Another device may already have read part or all of our page.
                # Never adopt any ID from this fresh response as a new target.
                status, fresh = send(member, 'unread', dict(room_id=room), '')
                if status != 200:
                    break
                current = [m['message_id'] for m in fresh['items']]
                if not current or current[0] not in ids:
                    return
                pending = ids[ids.index(current[0]):]
                if current[:len(pending)] != pending:
                    break
        except (OSError, HTTPException, EOFError, ValueError, KeyError, TypeError):
            raise ReadMarkError from None
        raise ReadMarkError

    if after_output is None:
        mark()
    else:
        after_output.append(mark)


def index(scope, action, target):
    return hashlib.sha256(scope + encode([action, target])).digest()


def observe(home, scope, action, result, after_output):
    """Capture the exact object displayed, not a list, notification or fresh preflight."""
    sources = {'show': 'task_id', 'space': 'space_id', 'work-item': 'work_id', 'space-brief': 'space_id'}
    if action not in sources:
        return
    target = result[sources[action]]
    rows = [(index(scope, action, target), result['version'], result.get('revision'))]
    if action == 'space' and result.get('backup'):
        rows.append((index(scope, 'backup', result['backup']['offer_id']), result['version'], None))

    def save():
        with private_database(home / 'writes.sqlite3') as db:
            schema(db)
            db.executemany('INSERT OR REPLACE INTO observed VALUES (?,?,?)', rows)

    if after_output is None:
        save()
    else:
        after_output.append(save)


def schema(db):
    db.execute('CREATE TABLE IF NOT EXISTS observed (target BLOB PRIMARY KEY, version INTEGER, revision INTEGER)')
    db.execute('''CREATE TABLE IF NOT EXISTS pending (intent BLOB PRIMARY KEY, token TEXT NOT NULL,
                  version INTEGER, revision INTEGER, base_revision INTEGER, shared INTEGER DEFAULT 0)''')


def observed(db, scope, action, data):
    if 'task_id' in data:
        source, target = 'show', data['task_id']
    elif 'work_id' in data and 'revision' in data:
        source, target = 'work-item', data['work_id']
    elif action == 'use-backup':
        source, target = 'backup', data['offer_id']
    else:
        source = 'space-brief' if action in ('watch-brief', 'publish-brief') else 'space'
        target = data['space_id']
    row = db.execute('SELECT version,revision FROM observed WHERE target=?', (index(scope, source, target),)).fetchone()
    if not row:
        command = {'show': '--detail show', 'backup': 'space'}.get(source, source)
        raise InvalidRequest('observation_required', f'inspect {command} on this device first; nothing sent')
    return dict(version=row[0], revision=row[1], base_revision=row[1])


def reserve(path, scope, action, data, intent, missing):
    # Serialize only the lookup and reservation, not network I/O. Concurrent duplicates
    # get the same server receipt; a late completion must not clear a newer intent.
    with private_database(path) as db:
        db.execute('BEGIN IMMEDIATE')
        schema(db)
        row = db.execute('SELECT token,version,revision,base_revision FROM pending WHERE intent=?', (intent,)).fetchone()
        if row:
            db.execute('UPDATE pending SET shared=1 WHERE intent=?', (intent,))
            token, *values = row
            guards = dict(zip(GUARDS, values))
        else:
            token = 'auto:' + secrets.token_hex(16)
            guards = observed(db, scope, action, data) if missing else {}
            db.execute('INSERT INTO pending VALUES (?,?,?,?,?,0)', (intent, token, *(guards.get(k) for k in GUARDS)))
        if any(type(guards[k]) is not int for k in missing):
            raise OSError('missing guard')
        return token, data | {k: guards[k] for k in missing}, bool(row)


def append_text(source, digest, raw, reader):
    decoder = getincrementaldecoder('utf-8')()
    nonblank = False
    try:
        while raw:
            text = decoder.decode(raw)
            if '\x00' in text:
                raise ValueError
            nonblank = nonblank or bool(text.strip())
            digest.update(raw)
            source.write(raw)
            raw = reader.read(MAX_BODY)
        decoder.decode(b'', final=True)
        if not nonblank:
            raise ValueError
    except ValueError:
        raise InvalidRequest('invalid_text', 'expected nonblank UTF-8 without NUL; nothing sent') from None


def spool_terms(source, data):
    digest = hashlib.sha256()
    notes = {}
    for field in [*sorted(COMMUNICATION), 'criteria']:
        start = source.tell()
        if field in data:
            reader = BytesIO(data.pop(field).encode())
            append_text(source, digest, reader.read(MAX_BODY), reader)
        elif field + '_file' in data:
            with open(data.pop(field + '_file'), 'rb') as reader:
                append_text(source, digest, reader.read(MAX_BODY), reader)
        else:
            continue
        if field != 'criteria':
            notes[field] = source.tell() - start
    if notes:
        data['communication'] = notes
    data['criteria'] = dict(bytes=source.tell(), sha256=digest.hexdigest())


def spool(source, first, stream, data, cover=None):
    """Bind the complete input, including the exact disclosure boundary, to one intent."""
    digest = hashlib.sha256()
    if cover is not None:
        with open(cover, 'rb') as note:
            append_text(source, digest, note.read(MAX_BODY), note)
        data['cover_bytes'] = source.tell()
    append_text(source, digest, first, stream)
    data['body'] = dict(bytes=source.tell(), sha256=digest.hexdigest())


def deliver(send, member, action, data, key, source=None):
    field = original_field(action)
    if source is None:
        if 'body' not in data or len(encode(data)) <= MAX_BODY:
            return send(member, action, data, key)
        if action not in ORIGINAL_WRITES:
            raise InvalidRequest('invalid_size', 'JSON exceeds one request; nothing sent')
        raw = data['body'].encode()
        source = BytesIO(raw)
        data = data | {'body': dict(bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())}
    offset = 0
    while True:
        source.seek(offset)
        part = b64encode(source.read(45 * 1024)).decode()
        payload = data | {field: data[field] | dict(offset=offset, part=part)}
        status, result = send(member, action, payload, key)
        if status != 200 or 'body_offset' not in result:
            return status, result
        next_offset = result['body_offset']
        if type(next_offset) is not int or not offset < next_offset < data[field]['bytes']:
            raise ValueError('interrupted upload; retry original input')
        offset = next_offset


def submit(home, scope, send, member, action, data, key, after_output, source=None):
    missing = [k for k in GUARDS if k in data and data[k] is None]
    if key is not None:
        if missing:
            raise InvalidRequest('missing_version', 'supply the original version fields with an explicit --retry')
        return deliver(send, member, action, data, key, source)

    path = home / 'writes.sqlite3'
    intent = index(scope, action, data)
    try:
        token, payload, resumed = reserve(path, scope, action, data, intent, missing)
    except OSError:
        return 1, CACHE_ERROR.copy()

    def clear(*, exclusive=False):
        with private_database(path) as db:
            db.execute('DELETE FROM pending WHERE intent=? AND token=? AND (shared=0 OR ?)',
                       (intent, token, not exclusive))

    try:
        status, result = deliver(send, member, action, payload, token, source)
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
    elif 400 <= status < 500:
        # A re-authentication failure cannot rule out an earlier commit. A stale
        # version rejected after server receipt lookup can release the old guard.
        stale = missing and result.get('error') in ('state_changed', 'space_changed', 'work_changed', 'brief_changed')
        clear(exclusive=not stale)
    else:
        if status == 200:
            status, result = 1, dict(error='invalid_receipt')
        result['hint'] = 'outcome uncertain; repeat identical command and input in the same member home'
    return status, result
