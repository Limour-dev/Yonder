"""One append-only short-code book per home, independent of the clock and Yonder."""
from contextlib import closing, contextmanager
import errno
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

from .settings import private, reference_number


def initialize(folder):
    # Publish a complete book. Never recreate a missing database inside an existing book.
    with TemporaryDirectory(dir=folder.parent) as tmp:
        path = Path(tmp) / 'codes.db'
        path.touch(mode=0o600)
        with closing(sqlite3.connect(path)) as db:
            db.execute('''CREATE TABLE refs(
                number INTEGER PRIMARY KEY AUTOINCREMENT, address TEXT NOT NULL UNIQUE)''')
        try:
            path.parent.rename(folder)
        except OSError as exc:
            if exc.errno not in (errno.ENOTEMPTY, errno.EEXIST):
                raise


@contextmanager
def book(root, *, writing=False):
    folder = root / 'references'
    try:
        private(folder, directory=True)
    except FileNotFoundError:
        if not writing:
            raise ValueError('unknown local code') from None
        initialize(folder)
        private(folder, directory=True)
    path = folder / 'codes.db'
    private(path)
    mode = 'rw' if writing else 'ro'
    with closing(sqlite3.connect(path.as_uri() + '?mode=' + mode, uri=True)) as db, db:
        if writing:
            db.execute('BEGIN IMMEDIATE')
        yield db


def intern(db, kind, *parts):
    address = json.dumps([kind, *parts])
    row = db.execute('SELECT number FROM refs WHERE address=?', (address,)).fetchone()
    number = row[0] if row else db.execute('INSERT INTO refs(address) VALUES (?)', (address,)).lastrowid
    # Stored address keys stay stable; A in the shared doorway means an assertion.
    label = 'P' if kind == 'A' else kind
    return f'⟬{label}{number}⟭'


def lookup(root, code, kind, *origin):
    number = reference_number(code, 'P' if kind == 'A' else kind)
    with book(root) as db:
        row = db.execute('SELECT address FROM refs WHERE number=?', (number,)).fetchone()
    prefix = [kind, *origin]
    if not row or (address := json.loads(row[0]))[:len(prefix)] != prefix:
        raise ValueError('unknown code or changed destination; list again')
    return address[len(prefix):]
