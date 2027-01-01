"""Portable member v1. Private keys stay local; each signature binds one request."""

import base64
from dataclasses import dataclass, field
from getpass import GetPassWarning, getpass
import hashlib
import json
import os
import re
import stat
import warnings

from cryptography.exceptions import InvalidSignature, InvalidTag
from cryptography.hazmat.primitives.asymmetric import mldsa, mlkem
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .api_generated import CANDIDATE_PREFIX, CHALLENGE_PATTERN, KEY_CHANGES, PROOF_SCHEME, SIGNATURE_DOMAIN
from .common import encode, unique_fields
from .secret_files import private_file

MAX_FILE = 32768
LOCK = b'yonder-member:locked:v1'


def b64(raw):
    return base64.b64encode(raw).decode('ascii')


def unpack(text, size):
    raw = base64.b64decode(text, validate=True)
    if len(raw) != size or b64(raw) != text:
        raise ValueError('invalid key material')
    return raw


def fingerprint(public):
    return hashlib.sha256(public.public_bytes_raw()).hexdigest()


def message(challenge, action, data, key):
    if not isinstance(challenge, str) or not re.fullmatch(CHALLENGE_PATTERN, challenge):
        raise ValueError('invalid challenge')
    return encode([SIGNATURE_DOMAIN, challenge, action, key, data])


def signed_data(member, challenge, action, data, key):
    if action not in KEY_CHANGES:
        return data
    # The candidate signs a distinct domain, not a reusable login request.
    candidate = data['candidate']
    fields = {k: v for k, v in data.items() if k != 'candidate'}
    proof = candidate.authorize(challenge, CANDIDATE_PREFIX + action, [member.handle, fields], key)
    return fields | {'candidate_proof': proof}


def password(confirm=False):
    # getpass uses the controlling terminal even if a delivery is piped on stdin.
    # Never fall back to echoing a password or reading the delivery as a password.
    with warnings.catch_warnings():
        warnings.simplefilter('error', GetPassWarning)
        try:
            value = getpass('Member file passphrase: ')
            if confirm and value != getpass('Confirm passphrase: '):
                raise ValueError('passphrase mismatch')
        except GetPassWarning:
            raise ValueError('unlock requires a terminal') from None
    if not value:
        raise ValueError('missing or mismatched passphrase')
    return value


def cipher(passphrase, salt):
    return AESGCM(hashlib.pbkdf2_hmac('sha256', passphrase.encode(), salt, 600000, 32))


def parse(raw):
    return json.loads(raw.decode(), object_pairs_hook=unique_fields)


def read_file(path):
    mode = path.lstat().st_mode
    if not stat.S_ISREG(mode) or (os.name == 'posix' and mode & 0o077):
        raise ValueError('use a private regular member file (0600)')
    with path.open('rb') as stream:
        raw = stream.read(MAX_FILE + 1)
    if len(raw) > MAX_FILE:
        raise ValueError('member file too large')
    return raw


@dataclass(repr=False)
class Member:
    signing: mldsa.MLDSA65PrivateKey
    recipient: mlkem.MLKEM768PrivateKey
    extensions: dict = field(default_factory=dict)
    passphrase: str | None = None
    file_digest: bytes | None = field(default=None, init=False)

    def rotated(self):
        return Member(mldsa.MLDSA65PrivateKey.generate(), self.recipient, self.extensions, self.passphrase)

    def unchanged(self, path):
        return self.file_digest == hashlib.sha256(read_file(path)).digest()

    @classmethod
    def generate(cls, extensions=None, passphrase=None):
        return cls(mldsa.MLDSA65PrivateKey.generate(), mlkem.MLKEM768PrivateKey.generate(),
                   extensions or {}, passphrase)

    @property
    def public(self):
        return self.signing.public_key().public_bytes_raw()

    @property
    def handle(self):
        return fingerprint(self.signing.public_key())

    @property
    def connection(self):
        # The route can travel on an invitation. The local identity cannot.
        config = self.extensions.get('connection', {})
        return {k: v for k, v in config.items() if k != 'membership'}

    @property
    def membership(self):
        return self.extensions.get('connection', {}).get('membership')

    def authorize(self, challenge, action, data, key):
        sig = self.signing.sign(message(challenge, action, data, key))
        return f'{PROOF_SCHEME} {challenge} {b64(self.public)} {b64(sig)}'

    def binding(self):
        # Detect corruption of either seed or connection settings. Not protection
        # against a malicious writer with access to the private keys.
        return encode(['yonder:member:v1', b64(self.recipient.private_bytes_raw()), self.extensions.get('connection', {})])

    def save(self, path):
        raw = encode({'format': 'yonder-member', 'version': 1,
                      'identity': {'algorithm': 'ML-DSA-65', 'private_key': b64(self.signing.private_bytes_raw())},
                      'encryption': {'algorithm': 'ML-KEM-768', 'private_key': b64(self.recipient.private_bytes_raw())},
                      'extensions': self.extensions, 'binding': b64(self.signing.sign(self.binding()))})
        if self.passphrase:
            salt, nonce = os.urandom(16), os.urandom(12)
            encrypted = cipher(self.passphrase, salt).encrypt(nonce, raw, LOCK)
            raw = encode({'format': 'yonder-member-locked', 'version': 1, 'salt': b64(salt),
                          'nonce': b64(nonce), 'ciphertext': b64(encrypted)})
        if len(raw) >= MAX_FILE:
            raise ValueError('member file too large')
        with private_file(path) as stream:
            stream.write(raw.decode('utf-8') + '\n')
            stream.flush()
            os.fsync(stream.fileno())

    @classmethod
    def load(cls, path, passphrase=None):
        raw = read_file(path)
        try:
            doc = parse(raw)
            if doc['format'] == 'yonder-member-locked' and doc['version'] == 1:
                passphrase = passphrase or password()
                aes = cipher(passphrase, unpack(doc['salt'], 16))
                doc = parse(aes.decrypt(unpack(doc['nonce'], 12), base64.b64decode(doc['ciphertext'], validate=True), LOCK))
            elif passphrase:
                raise ValueError('expected locked member file')
            if (doc['format'] != 'yonder-member' or type(doc['version']) is not int or doc['version'] != 1
                    or doc['identity']['algorithm'] != 'ML-DSA-65' or doc['encryption']['algorithm'] != 'ML-KEM-768'):
                raise ValueError('unsupported member format')
            signing = mldsa.MLDSA65PrivateKey.from_seed_bytes(unpack(doc['identity']['private_key'], 32))
            recipient = mlkem.MLKEM768PrivateKey.from_seed_bytes(unpack(doc['encryption']['private_key'], 64))
            member = cls(signing, recipient, doc.get('extensions', {}), passphrase)
            if not isinstance(member.extensions, dict) or not isinstance(member.extensions.get('connection', {}), dict):
                raise ValueError('invalid extensions')
            signing.public_key().verify(unpack(doc['binding'], 3309), member.binding())
            member.file_digest = hashlib.sha256(raw).digest()
            return member
        except (KeyError, TypeError, InvalidSignature, InvalidTag, RecursionError, ValueError):
            raise ValueError('invalid member file or passphrase') from None
