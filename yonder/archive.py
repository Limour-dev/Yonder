"""Encrypted test-guild snapshots. Keep the recovery key and trusted receipts off the backup host."""

import argparse
import base64
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
from tempfile import TemporaryDirectory
import time

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.asymmetric.mlkem import MLKEM768PrivateKey
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from . import snapshots, store
from .common import iso_time
from .identity import fingerprint
from .sealed import suite, verified_public, write_new

MAGIC = b'Yonder archive v1\0'
WRAPPED = 1088 + 32 + 16  # ML-KEM-768 encapsulation, AES-256 key, HPKE tag
CHUNK = 1 << 20
MAX_SIZE = (1 << 36) - 32  # GCM plaintext limit in bytes
NAME = 'guild.yba'


def keygen(home):
    home.mkdir(mode=0o700)
    key = MLKEM768PrivateKey.generate()
    public = key.public_key()
    write_new(home / 'archive.key', key.private_bytes_raw().hex())
    write_new(home / 'archive.pub', base64.b64encode(public.public_bytes_raw()).decode('ascii'))
    store.sync_directory(home)
    store.sync_directory(home.parent)
    return fingerprint(public)


def recovery_key(home):
    path = home / 'archive.key'
    if path.is_symlink() or (os.name == 'posix' and path.stat().st_mode & 0o077):
        raise ValueError('unsafe recovery key')
    with path.open('rb') as f:
        seed = f.read(129)
    if not re.fullmatch(b'[0-9a-f]{128}', seed):
        raise ValueError('invalid recovery key')
    return MLKEM768PrivateKey.from_seed_bytes(bytes.fromhex(seed.decode('ascii')))


@contextmanager
def staging_file(path):
    with os.fdopen(os.open(path, os.O_CREAT | os.O_WRONLY | os.O_EXCL, 0o600), 'wb') as output:
        yield output
        output.flush()
        os.fsync(output.fileno())


def encrypt(source, output, public):
    # One fresh content key per file. HPKE only wraps that key, not the entire database.
    key, nonce = os.urandom(32), os.urandom(12)
    header = MAGIC + nonce + suite().encrypt(key, public, MAGIC)
    cipher = Cipher(algorithms.AES(key), modes.GCM(nonce)).encryptor()
    cipher.authenticate_additional_data(header)
    digest = sha256()

    def emit(data):
        digest.update(data)
        output.write(data)

    emit(header)
    while block := source.read(CHUNK):
        emit(cipher.update(block))
    emit(cipher.finalize())
    emit(cipher.tag)
    return digest.hexdigest()


def decrypt(source, output, private, expected):
    # No SQLite open or publication until BOTH the tag and the independent
    # receipt match. Anyone with the public key could encrypt a different DB.
    header = source.read(len(MAGIC) + 12 + WRAPPED)
    remaining = os.fstat(source.fileno()).st_size - len(header) - 16
    if not header.startswith(MAGIC) or not 0 < remaining <= MAX_SIZE:
        raise ValueError('invalid archive')
    digest = sha256(header)
    nonce = header[len(MAGIC):-WRAPPED]
    key = suite().decrypt(header[-WRAPPED:], private, MAGIC)
    cipher = Cipher(algorithms.AES(key), modes.GCM(nonce)).decryptor()
    cipher.authenticate_additional_data(header)
    while remaining:
        block = source.read(min(remaining, CHUNK))
        if not block:
            raise ValueError('truncated archive')
        remaining -= len(block)
        digest.update(block)
        output.write(cipher.update(block))
    tag = source.read(17)
    if len(tag) != 16:
        raise ValueError('invalid archive length')
    digest.update(tag)
    output.write(cipher.finalize_with_tag(tag))
    if digest.hexdigest() != expected:
        raise ValueError('archive receipt mismatch')


def save(directory, vault, public, pin):
    started = store.utc_now()
    recipient = verified_public({'public': public, 'fingerprint': pin})
    if vault.resolve().is_relative_to(directory.resolve()) or directory.resolve().is_relative_to(vault.resolve()):
        raise ValueError('use a separate archive directory')
    # Only encrypted bytes may enter the vault, including on interruption.
    with snapshots.audited_copy(directory, directory) as copy, TemporaryDirectory(dir=vault, prefix='.yonder-save-') as tmp:
        if copy.stat().st_size > MAX_SIZE:
            raise ValueError('snapshot too large for archive v1')
        path = Path(tmp) / 'pending.yba'
        with copy.open('rb') as source, staging_file(path) as output:
            digest = encrypt(source, output, recipient)
            size = output.tell()
        snapshots.publish_copy(path, vault / digest, NAME)
    return dict(sha256=digest, bytes=size, started_at=iso_time(started), completed_at=iso_time(store.utc_now()))


def restore(archive, target, home, expected):
    if target.exists() or target.is_symlink():
        raise FileExistsError('restore target already exists')
    private = recovery_key(home)
    with TemporaryDirectory(dir=target.parent, prefix='.yonder-restore-') as tmp:
        path = Path(tmp) / 'pending.sqlite3'
        with archive.open('rb') as source, staging_file(path) as output:
            decrypt(source, output, private, expected)
        snapshots.audit_file(path)
        snapshots.publish_copy(path, target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action', required=True)
    generate = commands.add_parser('keygen', help='create a NEW offline key directory')
    generate.add_argument('home', type=Path)
    backup = commands.add_parser('save', help='publish an audited encrypted snapshot')
    backup.add_argument('directory', type=Path)
    backup.add_argument('vault', type=Path, help='existing private directory outside the guild')
    backup.add_argument('--public', type=Path, required=True)
    backup.add_argument('--fingerprint', required=True, help='trusted offline keygen fingerprint')
    backup.add_argument('--interval', type=int, help='repeat after this many seconds between runs; stop on failure')
    recover = commands.add_parser('restore', help='decrypt and audit into a NEW isolated directory; never start service')
    recover.add_argument('archive', type=Path)
    recover.add_argument('target', type=Path)
    recover.add_argument('--home', type=Path, required=True, help='offline key directory')
    recover.add_argument('--sha256', required=True, help='digest from an independently saved successful receipt')
    args = parser.parse_args()
    try:
        if args.action == 'keygen':
            print(keygen(args.home))
        elif args.action == 'restore':
            restore(args.archive, args.target, args.home, args.sha256)
        else:
            if args.interval is not None and not 1 <= args.interval <= 86400:
                parser.error('--interval must be 1..86400 seconds')
            while True:
                receipt = save(args.directory, args.vault, args.public, args.fingerprint)
                print(json.dumps(receipt), flush=True)
                if not args.interval:
                    break
                time.sleep(args.interval)
    except KeyboardInterrupt:
        parser.exit(130, 'archive operation interrupted\n')
    except InvalidTag:
        parser.exit(1, 'error: archive authentication failed\n')
    except (OSError, ValueError, sqlite3.Error) as err:
        parser.exit(1, f'error: {err}\n')


if __name__ == '__main__':
    main()
