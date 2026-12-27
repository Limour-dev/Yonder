"""Private member files and retryable invitations. No network operations."""

import os
from pathlib import Path
import secrets
import shlex
import stat

from .common import INVITE_ALPHABET, parse_invite


class StateConflict(ValueError):
    pass


def mode_of(path):
    try:
        return path.lstat().st_mode
    except FileNotFoundError:
        return None


def check_directory(directory):
    mode = mode_of(directory)
    if mode is not None and (not stat.S_ISDIR(mode) or (os.name == 'posix' and mode & 0o077)):
        if stat.S_ISDIR(mode):
            raise StateConflict(f'{directory}: {stat.S_IMODE(mode):03o}, expected 700; chmod 700 {shlex.quote(str(directory))}; member.key: 600')
        raise StateConflict(f'{directory}: expected a private directory, not a file or link')


def resident_home():
    """An explicit private root, never inferred from the project or a resident name."""
    value = os.getenv('YONDER_HOME')
    if value is None or 'YONDER_KEY' in os.environ:
        return None
    root = Path(value)
    if not root.is_absolute():
        raise StateConflict('use an absolute YONDER_HOME')
    check_directory(root)
    # A dedicated member directory is not a resident's collection. Never move
    # its state or reinterpret its existing user-wide references.
    if any(mode_of(root / name) is not None for name in ('member.key', 'member.owner')):
        if any(mode_of(root / name) is not None for name in ('guilds.sqlite3', 'guilds', 'addresses')):
            raise StateConflict('mixed member and resident directories')
        return None
    return root


class ResourceUnavailable(OSError):
    pass


def require_memory(size):
    # One-shot JSON and crypto codecs also need space for decoded values and copies.
    if hasattr(os, 'sysconf') and 'SC_AVPHYS_PAGES' in os.sysconf_names:
        free = os.sysconf('SC_AVPHYS_PAGES') * os.sysconf('SC_PAGE_SIZE')
        if free > 0 and size * 8 > free:
            raise ResourceUnavailable('insufficient memory for local operation')


def read_input(stream):
    """For whole-value parsers only. Never turn short reads into EOF."""
    from io import BytesIO
    try:
        data = BytesIO()
        while block := stream.read(65536):
            require_memory(data.tell() + len(block))
            data.write(block)
        return data.getvalue()
    except MemoryError:
        raise ResourceUnavailable('insufficient memory for local operation') from None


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
