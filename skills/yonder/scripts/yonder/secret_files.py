"""Private local files for member tools and node initialization. No network operations."""

import os
from pathlib import Path
import secrets

from .common import INVITE_ALPHABET, parse_invite


def read_input(stream, first=b''):
    """Local one-shot codecs need the entire value plus space for copies."""
    from io import BytesIO
    data = BytesIO()
    data.write(first)
    try:
        while block := stream.read(65536):
            data.write(block)
            if hasattr(os, 'sysconf') and 'SC_AVPHYS_PAGES' in os.sysconf_names:
                free = os.sysconf('SC_AVPHYS_PAGES') * os.sysconf('SC_PAGE_SIZE')
                if free > 0 and data.tell() * 8 > free:
                    raise OSError('insufficient memory for local operation')
        return data.getvalue()
    except MemoryError:
        raise OSError('insufficient memory for local operation') from None

def invite_code():
    return '-'.join(''.join(secrets.choice(INVITE_ALPHABET) for _ in range(4)) for _ in range(5))


def private_file(path: Path):
    return os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), 'w')


def invite_file(path: Path, *, create=False):
    # Persist before the network call: retries after a lost response use the same secret.
    if create and not path.exists():
        with private_file(path) as f:
            value = invite_code()
            f.write(value + '\n')
            f.flush()
            os.fsync(f.fileno())
    if path.is_symlink() or (os.name == 'posix' and path.stat().st_mode & 0o077):
        raise ValueError('use a private, non-symlink file (chmod 600)')
    with path.open(encoding='ascii') as f:
        secret = f.read(129)
    if len(secret) > 128:
        raise ValueError('invalid invitation file')
    return parse_invite(secret)
