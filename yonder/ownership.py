"""Local, cooperative service fencing. Backups carry data, never authority to serve."""

from contextlib import contextmanager
from hashlib import file_digest
import os
import re
import secrets
from pathlib import Path
from tempfile import TemporaryDirectory

from . import snapshots, store
from .secret_files import private_file

STATE = 'writer.state'


@contextmanager
def exclusive(directory):
    # Lock the directory, not the replaceable state file or SQLite's lock domain.
    if os.name != 'posix':
        raise ValueError('serving and handover require local POSIX directory locks')
    import fcntl
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError('writer already running or handover in progress') from None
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


def matches(state, role, identity):
    return re.fullmatch(fr'{role} {identity} ([0-9a-f]{{32}})', state or '')


def require_active(directory, report):
    identity = binding(directory, report['node_id'], report['guild_id'])
    if not matches(read_state(directory), 'active', identity):
        raise ValueError('no active writer authority; keep isolated and verify handover')


def evidence(directory):
    # Re-copy BOTH sides with the same SQLite backup API. This includes WAL commits
    # and normalizes the backup destination's page-one change counters.
    with snapshots.audited_copy(directory, directory) as copy, copy.open('rb') as f:
        digest = file_digest(f, 'sha256').hexdigest()
    with store.connect(directory, readonly=True) as db:
        node, guild = db.execute('SELECT node_id,guild_id FROM genesis').fetchone()
    return binding(directory, f'{node:016x}', f'{guild:016x}'), digest


def handover(source, target):
    """Stop both services first. An interrupted retirement can only finish to its prepared target."""
    with exclusive(source), exclusive(target):
        origin, before = evidence(source)
        destination, after = evidence(target)
        if before != after:
            raise ValueError('recovery point differs from original; keep isolated')
        old, new = read_state(source), read_state(target)
        active = matches(old, 'active', origin)
        if new is None and active:
            new = f'pending {destination} {secrets.token_hex(16)}'
            publish(target, new)
        pending = matches(new, 'pending', destination)
        attempt = pending or matches(new, 'active', destination)
        if not attempt:
            raise ValueError('no matching writer authority; keep isolated')
        nonce = attempt[1]
        retired = f'retired {origin} {destination} {before} {nonce}'
        if active and pending:
            # A manually copied target may not have been synced yet. Accept only
            # standalone snapshots, not a live DB with a separate WAL to preserve.
            wal = target / (store.DB_NAME + '-wal')
            if wal.exists() and wal.stat().st_size:
                raise ValueError('expected a standalone recovery snapshot')
            with (target / store.DB_NAME).open('rb+') as f:
                os.fsync(f.fileno())
            store.sync_directory(target)
            store.sync_directory(target.parent)
            publish(source, retired)
        elif old == retired:
            # A previous directory sync may have failed after either rename.
            store.sync_directory(source)
            if not pending:
                store.sync_directory(target)
                return
        else:
            raise ValueError('no matching writer authority; keep isolated')
        # Never grant authority until retirement is durable, even on different disks.
        publish(target, f'active {destination} {nonce}')
