"""Bind a single local writer to the guild's directory and database."""

from contextlib import contextmanager
import os
import re
import secrets
from pathlib import Path
from tempfile import TemporaryDirectory

from . import store
from .secret_files import private_file

STATE = 'writer.state'


@contextmanager
def exclusive(directory):
    # Lock the directory, not the replaceable state file or SQLite's lock domain.
    if os.name != 'posix':
        raise ValueError('writing requires local POSIX directory locks')
    import fcntl
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError('writer already running') from None
        yield
    finally:
        os.close(fd)


def binding(directory, node, guild):
    path = directory / store.DB_NAME
    info = path.stat()
    if path.is_symlink() or info.st_nlink != 1:
        raise ValueError('database symlinks and hard links are not supported')
    return f'{node}:{guild}:{directory.stat().st_ino}:{info.st_dev}:{info.st_ino}'


def read_state(directory):
    path = directory / STATE
    if path.is_symlink():
        raise ValueError('unsafe writer state')
    try:
        with path.open('rb') as f:
            return f.read(1024).decode('ascii')
    except FileNotFoundError:
        return None


def publish(directory, state):
    with TemporaryDirectory(dir=directory, prefix='.writer-') as tmp:
        path = Path(tmp) / STATE
        with private_file(path) as f:
            f.write(state)
            f.flush()
            os.fsync(f.fileno())
        path.replace(directory / STATE)
    store.sync_directory(directory)


def initialize(directory, node, guild):
    publish(directory, f'active {binding(directory, node, guild)} {secrets.token_hex(16)}')
    store.sync_directory(directory.parent)


def require_active(directory, report):
    identity = binding(directory, report['node_id'], report['guild_id'])
    if not re.fullmatch(fr'active {identity} [0-9a-f]{{32}}', read_state(directory) or ''):
        raise ValueError('no active writer authority; keep isolated')
