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

from . import text_refs
from .api_generated import MEMORY_PREFIX
from .brief import private_database
from .cli_writes import deliver
from .client_paths import journal_key
from .common import encode, hex_id, valid_id, unique_fields, unpack_memory
from .secret_files import private_file, read_input
from .identity import b64


JOURNAL = ('wake', 'remember', 'recall')
KINDS = ('wake', 'core', 'story', 'pin')
ROUTES = KINDS + tuple('tags:' + kind for kind in KINDS)
PREFETCH = {'wake': 4096, 'pin': 1024}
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
    mode = waking.add_mutually_exclusive_group()
    mode.add_argument('--context', action='store_true',
                      help='include one DM authorized by YONDER_WAKE_CONTEXT=GUILD_ID:MEMBER_ID:ROOM_ID')
    mode.add_argument('--check', action='store_true', help='verify a preloaded resident wake without reopening memory')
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
    cursor.add_argument('--before', help='directory cursor from previous page')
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
    note['ciphertext'] = MEMORY_PREFIX + b64(iv + cipher.encrypt(iv, raw, binding(me, note)))
    return note


def save(raw, retry_file, cipher, me, member, send, *, index_key=None, route=None):
    if not raw:
        return 400, {'error': 'invalid_memory_size', 'hint': 'expected nonempty UTF-8'}
    raw.decode('utf8')
    note = seal(raw, cipher, me, index_key, route)
    persist(retry_file, encode(note))
    return deliver(send, member, 'save-memory', note, note['memory_id'])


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
            return save(read_input(stdin), data['retry_file'], cipher, me, member, send)
        if action == 'retry-memory':
            with data['retry_file'].open('rb') as f:
                note = json.loads(read_input(f), object_pairs_hook=unique_fields)
            decrypt(cipher, me, note)
            payload = {k: note[k] for k in ('memory_id', 'ciphertext')}
            return deliver(send, member, 'save-memory', payload, note['memory_id'])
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
    return (isinstance(tags, list) and
            all(isinstance(t, str) and t.strip() and t.isprintable() for t in tags) and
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
        path = journal_key(home) if owner != '' else None
    except (OSError, ValueError):
        return 400, unavailable
    if not waking and path is None:
        return 403, {'error': 'memory_not_enabled', 'hint': 'owner must configure private memory access'}
    desk = {}
    if waking and data.get('context'):
        grant = os.getenv('YONDER_WAKE_CONTEXT', '').split(':')
        if len(grant) != 3 or not all(map(valid_id, grant)):
            return 403, {'error': 'context_not_enabled', 'hint': 'owner must authorize one DM for wake --context'}
        desk.update(context_guild_id=grant[0], context_member_id=grant[1], context_room_id=grant[2])
        if os.getenv('YONDER_PREFETCH') == '1':
            desk['context_prefetch'] = True
    status, me = send(member, 'desk', desk, '') if waking else send(member, 'me', {}, '')
    if status != 200:
        return status, me
    if 'context_room_id' in desk and grant != [me['guild_id'], me['member_id'], me['context']['room']['room_id']]:
        return 403, {'error': 'context_owner_mismatch', 'hint': 'verify guild, member and room before opting in'}
    if path is None:
        return 200, me | {'private_memory': {'enabled': False}}
    if owner is None:
        owner = f"{me['guild_id']}:{me['member_id']}"
    if owner != f"{me['guild_id']}:{me['member_id']}":
        return 403, {'error': 'memory_owner_mismatch', 'hint': 'verify guild and member with me'}
    if not path.is_absolute():
        return 400, {'error': 'memory_key_path', 'hint': 'use an absolute private key path'}
    try:
        secret = load_key(path)
    except (OSError, ValueError):
        return 400, unavailable
    cipher = AESGCM(secret)
    index_key = hmac.digest(secret, b'yonder:journal:v1:' + owner.encode(), 'sha256')
    if waking:
        return selection(None, member, send, me, cipher, index_key, home, scope)
    if action == 'remember':
        return remember(data, stdin, member, send, me, cipher, index_key, home, scope, after_output)
    if data.get('memory_id') is not None:
        if data['before'] is not None or data.get('continue_page') or data['tag'] or data['find'] is not None:
            return 400, {'error': 'invalid_fields', 'hint': 'use filters only with the directory'}
        status, result = read_entry(member, send, me, cipher, data['memory_id'], index_key)
        if status == 200:
            result.update(node_id=me['node_id'], guild_id=me['guild_id'])
        return status, result
    return selection(data, member, send, me, cipher, index_key, home, scope)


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
        return 400, {'error': 'invalid_memory_tags', 'hint': 'use distinct printable labels'}
    body = text_refs.expand(read_input(stdin).decode(), private=True, verbatim=data.pop('literal', False)).encode()
    if not body.decode('utf8').strip():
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
    status, result = deliver(send, member, 'save-memory', note, mid)
    if status == 200:
        if result.get('memory_id') != mid or not valid_id(result.get('event_id')):
            return 1, {'error': 'invalid_receipt'}
        if after_output is None:
            clear()
        else:
            after_output.append(clear)
        if resumed:
            result['resumed'] = True
    elif status in (400, 404) and result.get('error') in ('memory_missing', 'invalid_fields'):
        clear()
    return status, result


class SelectionCache:
    """Only encrypted first-page matches, never bodies, filters or memory keys."""
    def __init__(self, home, index_key, scope, query):
        self.path = home / 'memory-cache.sqlite3'
        self.slot = hmac.digest(index_key, b'selection:v3:' + (scope or b'') + encode(query), 'sha256')
        self.cipher = AESGCM(hmac.digest(index_key, b'selection-cache:v1', 'sha256'))

    def load(self):
        try:
            with private_database(self.path) as db:
                db.execute('CREATE TABLE IF NOT EXISTS pages (slot BLOB UNIQUE, value BLOB)')
                row = db.execute('SELECT value FROM pages WHERE slot=?', (self.slot,)).fetchone()
            if row:
                raw = row[0]
                return json.loads(self.cipher.decrypt(raw[:12], raw[12:], self.slot))
        except (OSError, ValueError, InvalidTag, TypeError):
            pass  # Disposable: a cold scan is authoritative.

    def store(self, value):
        try:
            iv = secrets.token_bytes(12)
            raw = iv + self.cipher.encrypt(iv, encode(value), self.slot)
            with private_database(self.path) as db:
                db.execute('INSERT OR REPLACE INTO pages VALUES (?,?)', (self.slot, raw))
                db.execute('DELETE FROM pages WHERE rowid NOT IN (SELECT rowid FROM pages ORDER BY rowid DESC LIMIT 32)')
        except (OSError, OverflowError, MemoryError):
            pass


def selection(data, member, send, me, cipher, index_key, home, scope):
    waking = data is None
    tags, text = ([], None) if waking else (data['tag'] or [], data['find'])
    if text:
        text = text_refs.expand(text, private=True)
    if not valid_tags(tags) or text == '':
        return 400, {'error': 'invalid_memory_filter'}
    before = None if waking else data['before']
    seen = {before}
    cache = None if before else SelectionCache(home, index_key, scope, [waking, tags, text])
    saved = cache and cache.load()
    matches, skipped = [], 0
    head = count = cursor = None
    limits = {'wake': 1, 'pin': PINS} if waking else {'all': 20}

    def add(item, unreadable):
        group = item['kind'] if waking else 'all'
        if limits.get(group):
            matches.append((item, unreadable))
            limits[group] -= 1
        return not any(limits.values())

    while True:
        query = {} if before is None else dict(before=before)
        if not waking:
            query['sealed'] = True
            # Stop only on a page boundary: a sequence number is not a continuation.
            if matches:
                query['page_size'] = limits['all']
        if saved:
            query['after'] = saved['seq']
        status, page = send(member, 'memory', query, '')
        if status != 200:
            return status, page
        # Entries are immutable and seq never reused. The anchor alone cannot
        # detect removal/revision of an older pin. Check the entire old count.
        # A changed directory needs fresh page boundaries for filtered recall.
        if saved and (page.pop('anchor_id', None) != saved['mid'] or page.pop('retained', None) != saved['count']
                      or (not waking and page['items'])):
            if count is not None:
                return 409, {'error': 'memory_directory_changed'}
            saved = None
            continue
        if count is None:
            count = page['usage']['items']
            if page['items']:
                first = page['items'][0]
                head = dict(seq=first['seq'], mid=first['memory_id'], count=count)
        elif count != page['usage']['items']:
            return 409, {'error': 'memory_directory_changed'}
        cursor = page['next_before']
        for item in page['items']:
            mid = item['memory_id']
            if waking:
                kind = kind_of(index_key, mid, bytes.fromhex(item['iv'])).removeprefix('tags:')
                if add(item | dict(kind=kind), 0):
                    break
                continue
            if 'ciphertext' not in item:
                status, note = send(member, 'read-memory', {'memory_id': mid}, '')
                if status != 200:
                    return status, note
                item['ciphertext'] = note['ciphertext']
            try:
                entry = unpack_entry(me, cipher, item, mid, index_key)
            except InvalidTag:
                skipped += 1
                if tags or text:
                    continue
                entry = dict(kind='unreadable', tags=[])
            if not all(t in entry['tags'] for t in tags) or (text and not text_refs.contains(entry['body'], text)):
                continue
            del item['ciphertext']
            if add(item | dict(kind=entry['kind'], tags=entry['tags']), skipped):
                break
        if not any(limits.values()):
            break
        if cursor is None:
            if saved:
                cursor = saved['cursor']
                for item, prior in saved['matches']:
                    if add(item, skipped + prior):
                        skipped += prior
                        break
                else:
                    skipped += saved['skipped']
            break
        if not isinstance(cursor, str) or not cursor or cursor in seen:
            return 400, {'error': 'memory_directory_incomplete'}
        seen.add(cursor)
        before = cursor
    if cache and head:
        cache.store(head | dict(matches=matches, cursor=cursor, skipped=skipped))
    if waking:
        return wake(me, member, send, cipher, index_key, count, matches)
    return 200, page | dict(items=[item for item, _ in matches], next_before=cursor, unreadable=skipped)


def wake(me, member, send, cipher, index_key, count, matches):
    summary = dict(enabled=True, count=count)
    for item, _ in matches:
        mid, kind = item['memory_id'], item['kind']
        if item['size_bytes'] > PREFETCH[kind] + len(header(kind)) + 28:
            entry = dict(memory_id=mid, kind=kind, deferred=True, size_bytes=item['size_bytes'])
        else:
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
    return 200, me | {'private_memory': summary}