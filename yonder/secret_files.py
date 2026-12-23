"""Private node files, bootstrap invitations and bounded local reads."""

import os
from pathlib import Path
import secrets

from .common import INVITE_ALPHABET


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


def create_invite(path: Path):
    value = invite_code()
    with private_file(path) as f:
        f.write(value + '\n')
        f.flush()
        os.fsync(f.fileno())
    return value
