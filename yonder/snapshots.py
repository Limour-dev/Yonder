"""Audit a read snapshot before inspection, publication or writer handover."""

from contextlib import closing, contextmanager
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

from . import audit, store
from .secret_files import private_file


def check_snapshot(db):
    """Check structure and money on the caller's read snapshot, without exposing raw records."""
    store.check_database(db)
    try:
        return audit.verify(db)
    except audit.AuditError as err:
        raise ValueError(f'ledger audit failed: {err}') from None
    except Exception:
        # SQLite decoding errors and projection exceptions may contain private data.
        raise ValueError('ledger audit could not complete') from None


def audit_file(path):
    with store.connect_file(path, readonly=True) as snapshot:
        snapshot.execute('BEGIN')
        check_snapshot(snapshot)


@contextmanager
def audited_copy(directory, parent):
    # Neither inspect nor serve should recognize an abandoned staging file.
    with TemporaryDirectory(dir=parent, prefix='.yonder-backup-') as staging:
        path = Path(staging) / 'pending.sqlite3'
        with store.connect(directory, readonly=True) as db:
            private_file(path).close()
            with closing(sqlite3.connect(path)) as snapshot:
                db.backup(snapshot)
        # Audit the completed file, not the live database, which may already be newer.
        audit_file(path)
        yield path


def publish_copy(path, target, name=store.DB_NAME):
    """Move an already synced file to a fresh directory on the same filesystem."""
    # Reserve the name exclusively even if another backup raced the copy.
    # Renaming a directory directly could replace an existing empty one.
    target.mkdir(mode=0o700)
    try:
        path.rename(target / name)
    except OSError:
        target.rmdir()
        raise
    store.sync_directory(target)
    store.sync_directory(target.parent)


def backup(directory: Path, target: Path):
    if target.exists() or target.is_symlink():
        raise FileExistsError(f'backup target already exists: {target}')
    with audited_copy(directory, target.parent) as path:
        with path.open('rb+') as f:
            os.fsync(f.fileno())
        publish_copy(path, target)
