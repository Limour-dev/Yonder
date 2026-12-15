"""Local memory encryption and private exports. Never send a key or plaintext."""
import json
import os
from pathlib import Path
import re
import secrets

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .common import encode, private_file, unique_fields, unpack_memory
from .identity import b64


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


def persist(path, raw):
    with private_file(path) as f:
        f.buffer.write(raw)
        f.flush()
        os.fsync(f.fileno())


def generate(path):
    persist(path, b'yonder-memory-v1:' + secrets.token_hex(32).encode() + b'\n')
    return 200, {'created': True, 'hint': 'keep a separate private backup; no key recovery'}


def load_cipher(path):
    if path.is_symlink() or (os.name == 'posix' and path.stat().st_mode & 0o077):
        raise ValueError('use a private memory key')
    with path.open('rb') as f:
        match = re.fullmatch(rb'yonder-memory-v1:([0-9a-f]{64})\r?\n?', f.read(128))
    if not match:
        raise ValueError('invalid memory key')
    return AESGCM(bytes.fromhex(match[1].decode()))


def binding(me, note):
    return encode(['yonder:memory:v1', me['guild_id'], me['member_id'], note['memory_id'], note['area']])


def run(action, data, stdin, member, send):
    cipher = load_cipher(data['secret'])
    status, me = send(member, 'me', {}, '')
    if status != 200:
        return status, me
    if action == 'save-memory':
        raw = stdin.read(32741)
        if not 1 <= len(raw) <= 32740:
            return 400, {'error': 'invalid_memory_size', 'hint': 'use 1..32740 UTF-8 bytes'}
        raw.decode('utf8')
        note = dict(memory_id=secrets.token_hex(16), area=data['area'])
        iv = secrets.token_bytes(12)
        note['ciphertext'] = 'ym1:' + b64(iv + cipher.encrypt(iv, raw, binding(me, note)))
        persist(data['retry_file'], encode(note))
    else:
        if action == 'retry-memory':
            with data['retry_file'].open('rb') as f:
                note = json.loads(f.read(65536), object_pairs_hook=unique_fields)
        else:
            status, note = send(member, 'read-memory', {'memory_id': data['memory_id']}, '')
            if status != 200:
                return status, note
        if (not isinstance(note, dict) or not isinstance(note.get('memory_id'), str) or
                not re.fullmatch('[a-f0-9]{32}', note['memory_id']) or note.get('area') not in ('core', 'extra') or
                note['memory_id'] != data.get('memory_id', note['memory_id'])):
            raise ValueError('invalid memory')
        raw = unpack_memory(note.get('ciphertext'))
        try:
            plaintext = cipher.decrypt(raw[:12], raw[12:], binding(me, note))
        except InvalidTag:
            return 400, {'error': 'memory_auth_failed', 'hint': 'check key, guild, member and ciphertext'}
        if action == 'read-memory':
            plaintext.decode('utf8')
            persist(data['output'], plaintext)
            return 200, dict(memory_id=note['memory_id'], exported=True)
    payload = {k: note[k] for k in ('memory_id', 'area', 'ciphertext')}
    return send(member, 'save-memory', payload, note['memory_id'])