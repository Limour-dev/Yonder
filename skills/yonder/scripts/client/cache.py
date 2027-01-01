"""Only for disposable SQLite files, never credentials or originals."""
from contextlib import closing, contextmanager
import os
import sqlite3
import stat

from .secret_files import private_file


def private(path, *, directory=False):
    info = path.lstat()
    valid = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_nlink == 1
    if not valid or os.name == 'posix' and (info.st_uid != os.geteuid() or info.st_mode & 0o077):
        raise PermissionError('expected private cache')
    return info


@contextmanager
def directory_lock(folder, *, exclusive=False):
    if os.name != 'posix':
        if exclusive:
            raise OSError('exclusive access unavailable')
        yield
        return
    import fcntl
    fd = os.open(folder, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB if exclusive else fcntl.LOCK_SH)
        yield
    finally:
        os.close(fd)


def damaged(exc):
    return getattr(exc, 'sqlite_errorcode', 0) & 255 in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB)


@contextmanager
def private_database(path):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    private(path.parent, directory=True)
    # All clients share the directory lock. Only replacement needs exclusion;
    # never replay a caller's transaction, or discard a hot rollback journal.
    for attempt in range(2):
        with directory_lock(path.parent):
            try:
                private_file(path).close()
            except FileExistsError:
                pass
            info = private(path)
            if os.name == 'posix' and info.st_mode & 0o600 != 0o600:
                raise PermissionError('expected writable private cache')
            siblings = [path.with_name(path.name + suffix) for suffix in ('-journal', '-wal', '-shm')]
            for other in siblings:
                try:
                    private(other)
                except FileNotFoundError:
                    pass
            started = False
            try:
                with closing(sqlite3.connect(path)) as db, db:
                    db.execute('PRAGMA trusted_schema=OFF')
                    # An unrelated, readable SQLite file is not ours to replace.
                    app, = db.execute('PRAGMA application_id').fetchone()
                    if not app:
                        db.execute('BEGIN IMMEDIATE')
                        app, = db.execute('PRAGMA application_id').fetchone()
                        if not app and not db.execute('SELECT 1 FROM sqlite_schema').fetchone():
                            db.execute('PRAGMA application_id=0x59434b45')
                            db.execute('PRAGMA user_version=1')
                            app = 0x59434b45
                        db.commit()
                    if app != 0x59434b45:
                        raise OSError('unexpected file at cache path')
                    db.execute('SELECT 1 FROM sqlite_schema').fetchone()
                    if db.execute('PRAGMA user_version').fetchone() == (1,):
                        started = True
                        yield db
                        return
            except sqlite3.Error as exc:
                if not damaged(exc):
                    raise OSError(getattr(exc, 'sqlite_errorname', 'private cache unavailable')) from exc
        with directory_lock(path.parent, exclusive=True):
            current = private(path)
            if os.path.samestat(info, current) and info.st_ctime_ns == current.st_ctime_ns:
                if any(os.path.lexists(other) for other in siblings):
                    raise OSError('cache in use')
                path.unlink()
        if started or attempt:
            raise OSError('cache changed during operation')
