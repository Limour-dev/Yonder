"""Offline single-recipient envelopes for the existing private text fields."""

import base64
import hashlib
import json
import os
import re

from cryptography.exceptions import InvalidTag, UnsupportedAlgorithm
from cryptography.hazmat.primitives import hpke
from cryptography.hazmat.primitives.asymmetric.mlkem import MLKEM768PrivateKey, MLKEM768PublicKey

from .common import MAX_SEALED_TEXT, SEALED_PREFIX, decode_sealed, digest, encode, private_file, unique_fields


def suite():
    return hpke.Suite(hpke.KEM.MLKEM768, hpke.KDF.HKDF_SHA256, hpke.AEAD.AES_256_GCM)


def write_new(path, text):
    with private_file(path) as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())


def recipient(home, create=False):
    path = home / 'mlkem768.key'
    if create and not path.exists():
        home.mkdir(mode=0o700, parents=True, exist_ok=True)
        seed = MLKEM768PrivateKey.generate().private_bytes_raw()
        write_new(path, seed.hex())
    if path.is_symlink() or (os.name == 'posix' and path.stat().st_mode & 0o077):
        raise ValueError('unsafe private key')
    with path.open('rb') as f:
        seed = f.read(129)
    if not re.fullmatch(b'[0-9a-f]{128}', seed):
        raise ValueError('invalid private key')
    return MLKEM768PrivateKey.from_seed_bytes(bytes.fromhex(seed.decode()))


def fingerprint(public):
    return hashlib.sha256(public.public_bytes_raw()).hexdigest()


def context(public, purpose, attempt):
    return encode([SEALED_PREFIX, fingerprint(public), purpose, attempt])


def check_text(raw):
    text = raw.decode()
    if not text.strip() or '\x00' in text or len(raw) > MAX_SEALED_TEXT:
        raise ValueError('invalid text')
    return text


def read_public(path):
    with path.open('rb') as f:
        return MLKEM768PublicKey.from_public_bytes(base64.b64decode(f.read(1600), validate=True))


def verified_public(data):
    public = read_public(data['public'])
    if fingerprint(public) != data['fingerprint']:
        raise ValueError('public key fingerprint mismatch')
    return public


def seal(data, stream):
    public = verified_public(data)
    raw = stream.read(MAX_SEALED_TEXT + 1)
    check_text(raw)
    info = context(public, data['purpose'], data['attempt_id'])
    body = SEALED_PREFIX + base64.b64encode(suite().encrypt(raw, public, info)).decode()
    # Never re-encrypt on a network retry: the original file is the idempotent payload.
    write_new(data['output'], body)
    return {'ciphertext_sha256': digest(body)}


def extract(result, purpose, attempt):
    if purpose == 'abandon':
        [row] = [item for item in result['items'] if item['attempt_id'] == attempt]
    else:
        if result['attempt_id'] != attempt:
            raise ValueError('wrong attempt')
        row = result['submission' if purpose == 'submit' else 'dispute']
    return row['body']


def unseal(member_file, purpose, attempt, stream):
    from .identity import Member
    # One page of failures, including JSON escaping of legacy plain text.
    page = stream.read(2**21 + 1)
    if len(page) > 2**21:
        raise ValueError('page too large')
    body = extract(json.loads(page, object_pairs_hook=unique_fields), purpose, attempt)
    ciphertext = decode_sealed(body)
    private = Member.load(member_file).recipient
    info = context(private.public_key(), purpose, attempt)
    raw = suite().decrypt(ciphertext, private, info)
    return {'body': check_text(raw), 'ciphertext_sha256': digest(body)}


def local(home, action, data, stream, member_file, explicit):
    from .identity import Member
    try:
        if action in ('keygen', 'node-keygen'):
            if data['public'].resolve() in (member_file.resolve(), (home / 'mlkem768.key').resolve()):
                raise ValueError('reserved private key path')
            if action == 'node-keygen':
                if explicit or member_file.exists():
                    raise ValueError('use a separate node home')
                private = recipient(home, create=True)
            else:
                if not member_file.exists():
                    member_file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                    Member.generate().save(member_file)
                private = Member.load(member_file).recipient
            public = private.public_key()
            write_new(data['public'], base64.b64encode(public.public_bytes_raw()).decode())
            return 200, {'fingerprint': fingerprint(public)}
        if action == 'verify-key':
            public = verified_public(data)
            if data['private']:
                private = (Member.load(member_file).recipient if explicit or member_file.exists()
                           else recipient(home))
                if fingerprint(private.public_key()) != data['fingerprint']:
                    raise ValueError('private key mismatch')
            return 200, {'fingerprint': fingerprint(public), 'private_checked': data['private']}
        if not re.fullmatch('[0-9a-f]{32}', data['attempt_id']):
            raise ValueError('invalid attempt')
        if action == 'seal':
            return 200, seal(data, stream)
        return 200, unseal(member_file, data['purpose'], data['attempt_id'], stream)
    except UnsupportedAlgorithm:
        return 400, {'error': 'crypto_unavailable', 'hint': 'check ML-KEM-768 and HPKE support'}
    except (OSError, ValueError, InvalidTag, KeyError, TypeError, RecursionError):
        return 400, {'error': 'crypto_error',
                     'hint': 'check keys, permissions, output path, input and attempt; never send plaintext'}
