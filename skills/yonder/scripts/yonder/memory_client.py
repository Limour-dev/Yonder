"""Local memory encryption, exports and opt-in recall. Never upload keys or plaintext."""
import hmac
import json
import os
from pathlib import Path
import re
import secrets

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .common import encode, private_file, unique_fields, unpack_memory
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
    save.add_argument('--area', choices=['core', 'extra'], default='core')
    read.add_argument('output', type=Path)
    parsers.add_parser('wake', help='lobby plus latest private letter in an opted-in owner environment')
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
    if path.is_symlink() or (os.name == 'posix' and path.stat().st_mode & 0o077):
        raise ValueError('use a private memory key')
    with path.open('rb') as f:
        match = re.fullmatch(rb'yonder-memory-v1:([0-9a-f]{64})\r?\n?', f.read(128))
    if not match:
        raise ValueError('invalid memory key')
    return bytes.fromhex(match[1].decode())


def binding(me, note):
    return encode(['yonder:memory:v1', me['guild_id'], me['member_id'], note['memory_id'], note['area']])


def save(raw, mid, area, retry_file, cipher, me, member, send):
    if not 1 <= len(raw) <= 32740:
        return 400, {'error': 'invalid_memory_size', 'hint': 'use 1..32740 UTF-8 bytes'}
    raw.decode('utf8')
    note = dict(memory_id=mid, area=area)
    iv = secrets.token_bytes(12)
    note['ciphertext'] = 'ym1:' + b64(iv + cipher.encrypt(iv, raw, binding(me, note)))
    persist(retry_file, encode(note))
    return send(member, 'save-memory', note, mid)


def decrypt(cipher, me, note, expected=None):
    if (not isinstance(note, dict) or not isinstance(note.get('memory_id'), str) or
            not re.fullmatch('[a-f0-9]{32}', note['memory_id']) or note.get('area') not in ('core', 'extra') or
            (expected is not None and note['memory_id'] != expected)):
        raise ValueError('invalid memory')
    raw = unpack_memory(note.get('ciphertext'))
    return cipher.decrypt(raw[:12], raw[12:], binding(me, note))


def run(action, data, stdin, member, send):
    try:
        if action in JOURNAL:
            return journal(action, data, stdin, member, send)
        cipher = AESGCM(load_key(data['secret']))
        status, me = send(member, 'me', {}, '')
        if status != 200:
            return status, me
        if action == 'save-memory':
            return save(stdin.read(32741), secrets.token_hex(16), data['area'], data['retry_file'],
                        cipher, me, member, send)
        if action == 'retry-memory':
            with data['retry_file'].open('rb') as f:
                note = json.loads(f.read(65536), object_pairs_hook=unique_fields)
            decrypt(cipher, me, note)
            payload = {k: note[k] for k in ('memory_id', 'area', 'ciphertext')}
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
    tag = hmac.digest(index_key, kind.encode() + nonce, 'sha256')[:8]
    return (nonce + tag).hex()


def kind_of(index_key, mid):
    if not re.fullmatch('[a-f0-9]{32}', mid):
        raise ValueError('invalid memory ID')
    nonce = bytes.fromhex(mid[:16])
    for kind in KINDS:
        if hmac.compare_digest(mid, tagged_id(index_key, kind, nonce)):
            return kind
    return 'plain'


def header(kind):
    return f'Yonder journal v1: {kind}\n'.encode()


def read_entry(member, send, me, cipher, mid, kind):
    status, note = send(member, 'read-memory', {'memory_id': mid}, '')
    if status != 200:
        return status, note
    raw = decrypt(cipher, me, note, mid)
    if kind != 'plain':
        prefix = header(kind)
        if not raw.startswith(prefix):
            raise InvalidTag
        raw = raw[len(prefix):]
        if kind == 'wake' and len(raw) > WAKE_LIMIT:
            raise ValueError('oversize letter')
    return 200, dict(memory_id=mid, kind=kind, body=raw.decode('utf8'))


def journal(action, data, stdin, member, send):
    waking = action == 'wake'
    path = os.getenv('YONDER_MEMORY_KEY')
    owner = os.getenv('YONDER_MEMORY_OWNER')
    if not waking and not (path and owner):
        return 403, {'error': 'memory_not_enabled', 'hint': 'owner must configure private memory access'}
    status, me = send(member, 'lobby', {'chat_limit': 0}, '') if waking else send(member, 'me', {}, '')
    if status != 200:
        return status, me
    if not (path and owner):
        return 200, me | {'private_memory': {'enabled': False}}
    if owner != f"{me['guild_id']}:{me['member_id']}":
        return 403, {'error': 'memory_owner_mismatch', 'hint': 'verify guild and member with --full me'}
    if not Path(path).is_absolute():
        return 400, {'error': 'memory_key_path', 'hint': 'use an absolute private key path'}
    try:
        secret = load_key(Path(path))
    except (OSError, ValueError):
        return 400, {'error': 'memory_key_unavailable', 'hint': 'check private key path, permissions and format'}
    cipher = AESGCM(secret)
    index_key = hmac.digest(secret, b'yonder:journal:v1:' + owner.encode(), 'sha256')
    if action == 'remember':
        kind = data['kind']
        limit = WAKE_LIMIT if kind == 'wake' else 32740 - len(header(kind))
        raw = stdin.read(limit + 1)
        if len(raw) > limit or not raw.decode('utf8').strip():
            return 400, {'error': 'invalid_memory_size', 'hint': f'use nonblank text up to {limit} UTF-8 bytes'}
        mid = tagged_id(index_key, kind, secrets.token_bytes(8))
        return save(header(kind) + raw, mid, 'core', data['retry_file'], cipher, me, member, send)
    if data.get('memory_id') is not None:
        if data['before'] is not None:
            return 400, {'error': 'invalid_fields', 'hint': 'use --before only with the directory'}
        mid = data['memory_id']
        return read_entry(member, send, me, cipher, mid, kind_of(index_key, mid))
    if not waking:
        status, page = send(member, 'memory', {'before': data['before'] or 0}, '')
        if status == 200:
            for item in page['items']:
                item['kind'] = kind_of(index_key, item['memory_id'])
        return status, page

    return wake(me, member, send, cipher, index_key)


def wake(me, member, send, cipher, index_key):
    # Newest first. Scan metadata only, at most two 1024-entry areas, 20 per page.
    before = 0
    summary = {'enabled': True}
    for _ in range(103):
        status, page = send(member, 'memory', {'before': before}, '')
        if status != 200:
            return status, page
        if not before:
            summary['count'] = sum(area['items'] for area in page['usage'].values())
        for item in page['items']:
            mid = item['memory_id']
            if kind_of(index_key, mid) == 'wake':
                status, entry = read_entry(member, send, me, cipher, mid, 'wake')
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