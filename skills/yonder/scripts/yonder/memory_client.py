"""Local memory encryption, exports and opt-in recall. Never upload keys or plaintext."""
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import stat

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .brief import private_database
from .client_paths import journal_key
from .common import encode, hex_id, valid_id, unique_fields, unpack_memory
from .secret_files import private_file
from .identity import b64


JOURNAL = ('wake', 'remember', 'recall')
KINDS = ('wake', 'core', 'story', 'pin')
ROUTES = KINDS + tuple('tags:' + kind for kind in KINDS)
WAKE_LIMITS = {'wake': 4096, 'pin': 1024}
PINS = 3


def commands(parsers):
    keygen = parsers.add_parser('memory-keygen', help='create a new independent private memory key offline')
    save = parsers.add_parser('save-memory', help='encrypt UTF-8 stdin locally, persist retry file, then upload')
    retry = parsers.add_parser('retry-memory', help='verify and resend the exact saved ciphertext')
    read = parsers.add_parser('read-memory', help='decrypt one entry into a NEW private file, not stdout')
    read.add_argument('memory_id')
    for parser in (keygen, save, retry, read):
        parser.add_argument('secret', type=Path, help='private memory key file (not member.key)')
    for parser in (save, retry):
        parser.add_argument('retry_file', type=Path, help='encrypted retry file; must not exist on first save')
    read.add_argument('output', type=Path)
    waking = parsers.add_parser('wake', help='lobby plus latest private letter in an opted-in owner environment')
    waking.add_argument('--context', action='store_true',
                        help='include one DM authorized by YONDER_WAKE_CONTEXT=GUILD_ID:MEMBER_ID:ROOM_ID')
    remember = parsers.add_parser('remember', help='encrypt private UTF-8 stdin for a future session')
    remember.add_argument('retry_file', type=Path, nargs='?', help='optional manual retry file instead of automatic recovery')
    remember.add_argument('--kind', choices=KINDS, help='wake: latest letter; pin: three latest pins; default story')
    remember.add_argument('--revise', dest='memory_id', metavar='MEMORY_ID', help='replace this entry; inherit kind and tags')
    tags = remember.add_mutually_exclusive_group()
    tags.add_argument('--tag', action='append', help='set private labels (repeatable)')
    tags.add_argument('--clear-tags', action='store_true', help='remove inherited labels')
    recall = parsers.add_parser('recall', help='search private notes locally, or decrypt one to stdout for the owner')
    recall.add_argument('memory_id', nargs='?')
    recall.add_argument('--tag', action='append', help='require each private label')
    recall.add_argument('--find', help='literal substring in body, matched locally')
    cursor = recall.add_mutually_exclusive_group()
    cursor.add_argument('--before', type=int, help='directory cursor from previous page')
    cursor.add_argument('--next', dest='continue_page', action='store_true', help='continue the same search on this device')


def persist(path, raw):
    with private_file(path) as f:
        f.buffer.write(raw)
        f.flush()
        os.fsync(f.fileno())


def generate(path):
    persist(path, b'yonder-memory-v1:' + secrets.token_hex(32).encode() + b'\n')
    return 200, {'created': True, 'hint': 'keep a separate private backup; no key recovery'}


def load_key(path):
    mode = path.lstat().st_mode
    if not stat.S_ISREG(mode) or (os.name == 'posix' and mode & 0o077):
        raise ValueError('use a private memory key')
    with path.open('rb') as f:
        match = re.fullmatch(rb'yonder-memory-v1:([0-9a-f]{64})\r?\n?', f.read(128))
    if not match:
        raise ValueError('invalid memory key')
    return bytes.fromhex(match[1].decode())


def binding(me, note):
    return encode(['yonder:memory:v2', me['guild_id'], me['member_id'], note['memory_id']])


def seal(raw, cipher, me, index_key=None, route=None):
    iv = secrets.token_bytes(12)
    mid = tagged_id(index_key, route, iv) if route else hex_id(secrets.randbelow(2**63 - 1) + 1)
    note = dict(memory_id=mid)
    note['ciphertext'] = 'ym2:' + b64(iv + cipher.encrypt(iv, raw, binding(me, note)))
    return note


def save(raw, retry_file, cipher, me, member, send, *, index_key=None, route=None):
    if not 1 <= len(raw) <= 32740:
        return 400, {'error': 'invalid_memory_size', 'hint': 'use 1..32740 UTF-8 bytes'}
    raw.decode('utf8')
    note = seal(raw, cipher, me, index_key, route)
    persist(retry_file, encode(note))
    return send(member, 'save-memory', note, note['memory_id'])


def decrypt(cipher, me, note, expected=None):
    if (not isinstance(note, dict) or not valid_id(note.get('memory_id')) or
            (expected is not None and note['memory_id'] != expected)):
        raise ValueError('invalid memory')
    raw = unpack_memory(note.get('ciphertext'))
    return cipher.decrypt(raw[:12], raw[12:], binding(me, note))


def run(action, data, stdin, member, send, home=None, *, scope=None, after_output=None):
    try:
        if action in JOURNAL:
            return journal(action, data, stdin, member, send, home, scope, after_output)
        cipher = AESGCM(load_key(data['secret']))
        status, me = send(member, 'me', {}, '')
        if status != 200:
            return status, me
        if action == 'save-memory':
            return save(stdin.read(32741), data['retry_file'], cipher, me, member, send)
        if action == 'retry-memory':
            with data['retry_file'].open('rb') as f:
                note = json.loads(f.read(65536), object_pairs_hook=unique_fields)
            decrypt(cipher, me, note)
            payload = {k: note[k] for k in ('memory_id', 'ciphertext')}
            return send(member, 'save-memory', payload, note['memory_id'])
        status, note = send(member, 'read-memory', {'memory_id': data['memory_id']}, '')
        if status != 200:
            return status, note
        plaintext = decrypt(cipher, me, note, data['memory_id'])
        plaintext.decode('utf8')
        persist(data['output'], plaintext)
        return 200, dict(memory_id=note['memory_id'], exported=True)
    except InvalidTag:
        return 400, {'error': 'memory_auth_failed', 'hint': 'check key, guild, member and ciphertext'}


# A private routing hint in the existing ID. Never trust it in place of
# GCM authentication and a matching encrypted header. Ordinary notes have neither.
def tagged_id(index_key, kind, nonce):
    # Use the public GCM IV as the nonce so all 63 bits remain available to the tag.
    tag = hmac.digest(index_key, kind.encode() + nonce, 'sha256')
    return hex_id(int.from_bytes(tag[:8], 'big') % (2**63 - 1) + 1)


def kind_of(index_key, mid, nonce):
    if not valid_id(mid) or len(nonce) != 12:
        raise ValueError('invalid memory metadata')
    for kind in ROUTES:
        if hmac.compare_digest(mid, tagged_id(index_key, kind, nonce)):
            return kind
    return 'plain'


def header(kind):
    return f'Yonder journal v1: {kind}\n'.encode()


def valid_tags(tags):
    return (isinstance(tags, list) and len(tags) <= 12 and
            all(isinstance(t, str) and t.strip() and t.isprintable() and len(t) <= 48 for t in tags) and
            len(set(tags)) == len(tags))


def unpack_entry(me, cipher, note, mid, index_key):
    raw = decrypt(cipher, me, note, mid)
    route = kind_of(index_key, mid, unpack_memory(note['ciphertext'])[:12])
    kind = route.removeprefix('tags:')
    tags = []
    if kind != 'plain':
        prefix = header(route)
        if not raw.startswith(prefix):
            raise InvalidTag
        raw = raw[len(prefix):]
        if route != kind:
            labels, separator, raw = raw.partition(b'\n')
            tags = json.loads(labels)
            if not separator or not valid_tags(tags):
                raise InvalidTag
        if len(raw) > WAKE_LIMITS.get(kind, 32740):
            raise InvalidTag
    return dict(memory_id=mid, kind=kind, tags=tags, body=raw.decode('utf8'))


def read_entry(member, send, me, cipher, mid, index_key):
    status, note = send(member, 'read-memory', {'memory_id': mid}, '')
    if status != 200:
        return status, note
    return 200, unpack_entry(me, cipher, note, mid, index_key)


def journal(action, data, stdin, member, send, home, scope, after_output):
    waking = action == 'wake'
    owner = os.getenv('YONDER_MEMORY_OWNER')
    unavailable = {'error': 'memory_key_unavailable', 'hint': 'check private key path, permissions and format'}
    try:
        path = journal_key(home, bool(owner)) if owner != '' else None
    except (OSError, ValueError):
        return 400, unavailable
    if not waking and path is None:
        return 403, {'error': 'memory_not_enabled', 'hint': 'owner must configure private memory access'}
    lobby = {'chat_limit': 0}
    if waking and data.get('context'):
        grant = os.getenv('YONDER_WAKE_CONTEXT', '').split(':')
        if len(grant) != 3 or not all(map(valid_id, grant)):
            return 403, {'error': 'context_not_enabled', 'hint': 'owner must authorize one DM for wake --context'}
        lobby.update(context_guild_id=grant[0], context_member_id=grant[1], context_room_id=grant[2])
        if os.getenv('YONDER_PREFETCH') == '1':
            lobby['context_prefetch'] = True
    status, me = send(member, 'lobby', lobby, '') if waking else send(member, 'me', {}, '')
    if status != 200:
        return status, me
    if 'context_room_id' in lobby and grant != [me['guild_id'], me['member_id'], me['context']['room']['room_id']]:
        return 403, {'error': 'context_owner_mismatch', 'hint': 'verify guild, member and room before opting in'}
    if path is None:
        return 200, me | {'private_memory': {'enabled': False}}
    if owner is None:
        owner = f"{me['guild_id']}:{me['member_id']}"
    if owner != f"{me['guild_id']}:{me['member_id']}":
        return 403, {'error': 'memory_owner_mismatch', 'hint': 'verify guild and member with --full me'}
    if not path.is_absolute():
        return 400, {'error': 'memory_key_path', 'hint': 'use an absolute private key path'}
    try:
        secret = load_key(path)
    except (OSError, ValueError):
        return 400, unavailable
    cipher = AESGCM(secret)
    index_key = hmac.digest(secret, b'yonder:journal:v1:' + owner.encode(), 'sha256')
    if waking:
        return wake(me, member, send, cipher, index_key)
    if action == 'remember':
        return remember(data, stdin, member, send, me, cipher, index_key, home, scope, after_output)
    if data.get('memory_id') is not None:
        if data['before'] is not None or data.get('continue_page') or data['tag'] or data['find'] is not None:
            return 400, {'error': 'invalid_fields', 'hint': 'use filters only with the directory'}
        return read_entry(member, send, me, cipher, data['memory_id'], index_key)
    return directory(data, member, send, me, cipher, index_key)


def pending(path, index_key, intent, candidate=None):
    # Two passes for revisions: a replay must not need the consumed original.
    # Only the reservation is serialized, never network I/O.
    with private_database(path) as db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('CREATE TABLE IF NOT EXISTS sealed (intent BLOB PRIMARY KEY, note BLOB, mac BLOB, shared INTEGER DEFAULT 0)')
        row = db.execute('SELECT note,mac FROM sealed WHERE intent=?', (intent,)).fetchone()
        if row:
            raw, mac = row
            if not hmac.compare_digest(mac, hmac.digest(index_key, b'retry:' + intent + raw, 'sha256')):
                raise InvalidTag
            db.execute('UPDATE sealed SET shared=1 WHERE intent=?', (intent,))
            return json.loads(raw), True
        if candidate is not None:
            raw = encode(candidate)
            mac = hmac.digest(index_key, b'retry:' + intent + raw, 'sha256')
            db.execute('INSERT INTO sealed VALUES (?,?,?,0)', (intent, raw, mac))
        return candidate, False


def remember(data, stdin, member, send, me, cipher, index_key, home, scope, after_output):
    previous, manual = data['memory_id'], data['retry_file']
    if previous is not None and not valid_id(previous):
        return 400, {'error': 'invalid_memory_id'}
    if previous and manual:
        return 400, {'error': 'invalid_fields', 'hint': 'omit the manual retry file for revisions'}
    if not valid_tags(data['tag'] or []):
        return 400, {'error': 'invalid_memory_tags', 'hint': 'up to 12 distinct printable labels of 1..48 characters'}
    body = stdin.read(32741)
    if len(body) > 32740 or not body.decode('utf8').strip():
        return 400, {'error': 'invalid_memory_size'}
    note = None
    if not manual:
        path = home / 'writes.sqlite3'
        intent = hmac.digest(index_key, b'remember:' + scope + encode(data) + body, 'sha256')
        if previous:
            note, resumed = pending(path, index_key, intent)
    if note is None:
        original = {}
        if previous:
            status, original = read_entry(member, send, me, cipher, previous, index_key)
            if status != 200:
                return status, original
        kind = data['kind'] or original.get('kind', 'story')
        if kind == 'plain':
            kind = 'story'
        tags = [] if data['clear_tags'] else data['tag'] or original.get('tags', [])
        route = 'tags:' + kind if tags else kind
        prefix = header(route) + (encode(tags) + b'\n' if tags else b'')
        limit = WAKE_LIMITS.get(kind, 32740 - len(prefix))
        if len(body) > limit:
            return 400, {'error': 'invalid_memory_size', 'hint': f'use nonblank text up to {limit} UTF-8 bytes'}
        if manual:
            return save(prefix + body, manual, cipher, me, member, send, index_key=index_key, route=route)
        candidate = seal(prefix + body, cipher, me, index_key, route)
        if previous:
            candidate['previous_memory_id'] = previous
        note, resumed = pending(path, index_key, intent, candidate)

    def clear(*, exclusive=False):
        with private_database(path) as db:
            db.execute('DELETE FROM sealed WHERE intent=? AND note=? AND (shared=0 OR ?)',
                       (intent, encode(note), not exclusive))

    mid = note['memory_id']
    status, result = send(member, 'save-memory', note, mid)
    if status == 200:
        if result.get('memory_id') != mid or not valid_id(result.get('event_id')):
            return 1, {'error': 'invalid_receipt'}
        if after_output is None:
            clear()
        else:
            after_output.append(clear)
        if resumed:
            result['resumed'] = True
    elif status in (400, 404, 409) and result.get('error') in ('memory_full', 'memory_missing', 'invalid_fields'):
        # A concurrent writer might still succeed after quota is released.
        clear(exclusive=result['error'] == 'memory_full')
    return status, result


def directory(data, member, send, me, cipher, index_key):
    tags, text = data['tag'] or [], data['find']
    if not valid_tags(tags) or text == '':
        return 400, {'error': 'invalid_memory_filter'}
    before = data['before'] or 0
    matches, skipped = [], 0
    for _ in range(52):  # At most 1024 entries, 20 per page.
        status, page = send(member, 'memory', {'before': before, 'sealed': True}, '')
        if status != 200:
            return status, page
        for item in page['items']:
            try:
                entry = unpack_entry(me, cipher, item, item['memory_id'], index_key)
            except InvalidTag:
                # An owner can have several independent keys. Never search unauthenticated text.
                skipped += 1
                if tags or text:
                    continue
                entry = dict(kind='unreadable', tags=[])
            if not all(t in entry['tags'] for t in tags) or (text and text not in entry['body']):
                continue
            del item['ciphertext']
            matches.append(item | dict(kind=entry['kind'], tags=entry['tags']))
            if len(matches) == 20:
                if item is not page['items'][-1]:
                    page['next_before'] = item['seq']
                break
        cursor = page['next_before']
        if cursor is None or len(matches) == 20:
            return 200, page | dict(items=matches, unreadable=skipped)
        if type(cursor) is not int or cursor <= 0 or (before and cursor >= before):
            break
        before = cursor
    return 400, {'error': 'memory_directory_incomplete'}


def wake(me, member, send, cipher, index_key):
    before = 0
    summary = {'enabled': True}
    for _ in range(52):
        status, page = send(member, 'memory', {'before': before}, '')
        if status != 200:
            return status, page
        if not before:
            summary['count'] = page['usage']['items']
        for item in page['items']:
            mid = item['memory_id']
            kind = kind_of(index_key, mid, bytes.fromhex(item['iv'])).removeprefix('tags:')
            if ((kind == 'wake' and 'letter' not in summary) or
                    (kind == 'pin' and len(summary.get('pins', [])) < PINS)):
                status, entry = read_entry(member, send, me, cipher, mid, index_key)
                if status != 200:
                    return status, entry
                if entry['kind'] != kind:
                    raise InvalidTag
                entry['created_at'] = item['created_at']
                if kind == 'wake':
                    summary['letter'] = entry
                else:
                    summary.setdefault('pins', []).append(entry)
                if 'letter' in summary and len(summary.get('pins', [])) == PINS:
                    return 200, me | {'private_memory': summary}
        cursor = page['next_before']
        if cursor is None:
            return 200, me | {'private_memory': summary}
        if type(cursor) is not int or cursor <= 0 or (before and cursor >= before):
            break
        before = cursor
    return 400, {'error': 'memory_directory_incomplete'}