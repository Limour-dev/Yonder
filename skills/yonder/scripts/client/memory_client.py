"""Self-addressed envelopes and local, authenticated reference indexes."""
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
from .cli_writes import deliver, submit
from .client_paths import journal_key
from .common import encode, hex_id, valid_id, unique_fields, unpack_memory
from .secret_files import private_file, read_input
from .identity import b64


KINDS = ('wake', 'core', 'story', 'pin')
ROUTES = KINDS + tuple('tags:' + kind for kind in KINDS)


def commands(parsers, *, skill):
    keygen = parsers.add_parser('memory-keygen', help='create a new independent private memory key')
    parsers.add_parser('wake', help='show desk and incoming letters without opening them')
    if skill:
        return
    save = parsers.add_parser('save-memory', help='encrypt UTF-8 stdin locally, persist retry file, then upload')
    retry = parsers.add_parser('retry-memory', help='verify and resend the exact saved ciphertext')
    read = parsers.add_parser('read-memory', help='decrypt one entry into a NEW private file, not stdout')
    read.add_argument('memory_id')
    for parser in (keygen, save, retry, read):
        parser.add_argument('secret', type=Path, help='private memory key file (not member.key)')
    for parser in (save, retry):
        parser.add_argument('retry_file', type=Path, help='encrypted retry file; must not exist on first save')
    read.add_argument('output', type=Path)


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
        cipher = AESGCM(load_key(data['secret'] if 'secret' in data else home / 'memory.key'))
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


def keys(home, me):
    path = journal_key(home)
    if path is None:
        raise ValueError('missing memory.key')
    secret = load_key(path)
    owner = f"{me['guild_id']}:{me['member_id']}"
    return AESGCM(secret), hmac.digest(secret, b'yonder:journal:v1:' + owner.encode(), 'sha256')


def post(home, scope, member, send, me, data, key, literal, stdin, after_output):
    try:
        cipher, index = keys(home, me)
    except (ValueError, OSError):
        return 403, dict(error='memory_not_enabled', hint='请核对本公会的 memory.key，切勿覆盖旧钥匙。')
    body = text_refs.expand(read_input(stdin).decode(), private=True, verbatim=literal)
    if not body.strip():
        return 400, dict(error='invalid_text')
    path = home / 'writes.sqlite3'
    intent = hmac.digest(index, b'letter:' + scope + encode([key, data, body]), 'sha256')
    try:
        note, _ = pending(path, index, intent, seal(body.encode(), cipher, me))
    except InvalidTag:
        return 400, dict(error='memory_auth_failed')
    payload = data | dict(memory_id=note['memory_id'], body=note['ciphertext'])
    status, result = submit(home, scope, send, member, 'dm', payload, key, after_output)
    if status == 200 and key is None:
        def clear():
            with private_database(path) as db:
                db.execute('DELETE FROM sealed WHERE intent=? AND note=?', (intent, encode(note)))
        if after_output is None:
            clear()
        else:
            after_output.append(clear)
    return status, result


def open_letter(home, item, paragraph=None, *, me=None, material=None):
    me = me or dict(guild_id=item['guild_id'], member_id=item['sender'])
    try:
        cipher, index = material or keys(home, me)
        note = dict(ciphertext=item['body'], memory_id=item['memory_id'])
        entry = unpack_entry(me, cipher, note, note['memory_id'], index)
    except (OSError, ValueError, InvalidTag):
        return 403, dict(error='memory_auth_failed', hint='请核对本公会的 memory.key。')
    body = entry['body']
    if paragraph:
        paragraphs = re.split(r'\n[ \t\r]*\n(?:[ \t\r]*\n)*', body.strip('\r\n'))
        if not 1 <= paragraph <= len(paragraphs):
            return 404, dict(error='not_found')
        body = paragraphs[paragraph - 1]
        item['paragraph'] = paragraph
    del item['memory_id']
    item.update(body=body, sealed=True)
    return 200, item


def mail(home, scope, member, send, options):
    query = options.copy()
    preview = query.pop('preview', False)
    term = query.pop('keyword', None)
    headers = query.pop('headers_only', False)
    if headers and not term:
        query['headers_only'] = True
    matches, unreadable = [], 0
    limit = query.get('page_size', 20)
    material = None
    while True:
        query['page_size'] = limit - len(matches)
        status, page = send(member, 'messages', query, '')
        if status != 200:
            return status, page
        cache = None
        links = {}
        if term and text_refs.FRAME.fullmatch(term):
            envelopes = [(i['message_id'], i['memory_id'], i['body']) for i in page['items'] if 'memory_id' in i]
            if envelopes:
                try:
                    material = keys(home, page)
                    cache = SelectionCache(home, material[1], scope, envelopes)
                    links = cache.load() or {}
                except (OSError, ValueError):
                    material = False
        changed = False
        for item in page['items']:
            if 'memory_id' in item:
                if 'body' in item:
                    mid = item['message_id']
                    if mid in links and not any(text_refs.contains(ref, term) for ref in links[mid]):
                        continue
                    if material is None:
                        try:
                            material = keys(home, page)
                        except (OSError, ValueError):
                            material = False
                    if not material or open_letter(home, item, me=page, material=material)[0] != 200:
                        unreadable += 1
                        item.pop('body')
                        item['locked'] = True
                    elif cache and mid not in links:
                        links[mid] = sorted({ref[0] for ref in text_refs.FRAME.finditer(item['body'])})
                        changed = True
                item.pop('memory_id', None)
                item['sealed'] = True
            if term and not text_refs.contains(item.get('body', ''), term):
                continue
            if headers:
                item.pop('body', None)
            elif preview and 'body' in item:
                body = item.pop('body')
                excerpt = text_refs.clip(body, 160)
                item['body_preview'] = excerpt + ('…' if len(excerpt) < len(body) else '')
            matches.append(item)
        if changed:
            cache.store(links)
        if not term or not page['next_before'] or len(matches) >= limit:
            return 200, page | dict(items=matches, unreadable=unreadable, filtered=bool(term), headers_only=headers)
        query['before'] = page['next_before']

class SelectionCache:
    """Encrypted page of private backlinks, keyed by the exact visible envelopes."""
    def __init__(self, home, index_key, scope, query):
        self.path = home / 'memory-cache.sqlite3'
        self.slot = hmac.digest(index_key, b'backlinks:v1:' + (scope or b'') + encode(query), 'sha256')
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
