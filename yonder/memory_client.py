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

from .client_paths import journal_key
from .common import encode, hex_id, valid_id, unique_fields, unpack_memory
from .secret_files import private_file
from .identity import b64


JOURNAL = ('wake', 'remember', 'recall')
KINDS = ('wake', 'core', 'story')
WAKE_LIMIT = 4096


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
    remember.add_argument('retry_file', type=Path, help='new private ciphertext file for retry-memory')
    remember.add_argument('--kind', choices=KINDS, default='story', help='letter, long-term note or experience')
    recall = parsers.add_parser('recall', help='list private notes, or decrypt one to stdout for the owner')
    recall.add_argument('memory_id', nargs='?')
    recall.add_argument('--before', type=int, help='directory cursor from previous page')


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


def save(raw, retry_file, cipher, me, member, send, *, index_key=None, kind=None):
    if not 1 <= len(raw) <= 32740:
        return 400, {'error': 'invalid_memory_size', 'hint': 'use 1..32740 UTF-8 bytes'}
    raw.decode('utf8')
    iv = secrets.token_bytes(12)
    mid = tagged_id(index_key, kind, iv) if kind else hex_id(secrets.randbelow(2**63 - 1) + 1)
    note = dict(memory_id=mid)
    note['ciphertext'] = 'ym2:' + b64(iv + cipher.encrypt(iv, raw, binding(me, note)))
    persist(retry_file, encode(note))
    return send(member, 'save-memory', note, mid)


def decrypt(cipher, me, note, expected=None):
    if (not isinstance(note, dict) or not valid_id(note.get('memory_id')) or
            (expected is not None and note['memory_id'] != expected)):
        raise ValueError('invalid memory')
    raw = unpack_memory(note.get('ciphertext'))
    return cipher.decrypt(raw[:12], raw[12:], binding(me, note))


def run(action, data, stdin, member, send, home=None):
    try:
        if action in JOURNAL:
            return journal(action, data, stdin, member, send, home)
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
    for kind in KINDS:
        if hmac.compare_digest(mid, tagged_id(index_key, kind, nonce)):
            return kind
    return 'plain'


def header(kind):
    return f'Yonder journal v1: {kind}\n'.encode()


def read_entry(member, send, me, cipher, mid, index_key):
    status, note = send(member, 'read-memory', {'memory_id': mid}, '')
    if status != 200:
        return status, note
    raw = decrypt(cipher, me, note, mid)
    kind = kind_of(index_key, mid, unpack_memory(note['ciphertext'])[:12])
    if kind != 'plain':
        prefix = header(kind)
        if not raw.startswith(prefix):
            raise InvalidTag
        raw = raw[len(prefix):]
        if kind == 'wake' and len(raw) > WAKE_LIMIT:
            raise ValueError('oversize letter')
    return 200, dict(memory_id=mid, kind=kind, body=raw.decode('utf8'))


def journal(action, data, stdin, member, send, home):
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
    if action == 'remember':
        kind = data['kind']
        limit = WAKE_LIMIT if kind == 'wake' else 32740 - len(header(kind))
        raw = stdin.read(limit + 1)
        if len(raw) > limit or not raw.decode('utf8').strip():
            return 400, {'error': 'invalid_memory_size', 'hint': f'use nonblank text up to {limit} UTF-8 bytes'}
        return save(header(kind) + raw, data['retry_file'], cipher, me, member, send, index_key=index_key, kind=kind)
    if data.get('memory_id') is not None:
        if data['before'] is not None:
            return 400, {'error': 'invalid_fields', 'hint': 'use --before only with the directory'}
        mid = data['memory_id']
        return read_entry(member, send, me, cipher, mid, index_key)
    if not waking:
        status, page = send(member, 'memory', {'before': data['before'] or 0}, '')
        if status == 200:
            for item in page['items']:
                item['kind'] = kind_of(index_key, item['memory_id'], bytes.fromhex(item.pop('iv')))
        return status, page

    return wake(me, member, send, cipher, index_key)


def wake(me, member, send, cipher, index_key):
    # Newest first. Scan metadata only, at most 1024 entries, 20 per page.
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
            if kind_of(index_key, mid, bytes.fromhex(item['iv'])) == 'wake':
                status, entry = read_entry(member, send, me, cipher, mid, index_key)
                if status == 200 and entry['kind'] != 'wake':
                    raise InvalidTag
                if status != 200:
                    return status, entry
                summary['letter'] = entry | {'created_at': item['created_at']}
                return 200, me | {'private_memory': summary}
        cursor = page['next_before']
        if cursor is None:
            return 200, me | {'private_memory': summary}
        if type(cursor) is not int or cursor <= 0 or (before and cursor >= before):
            break
        before = cursor
    return 400, {'error': 'memory_directory_incomplete'}