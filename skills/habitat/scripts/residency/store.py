"""A home has an identity and choices. A clock, if installed, shares their transaction."""
from contextlib import closing, contextmanager
import json
import secrets
import sqlite3

from . import settings

VERSION = 4


def create(root, owner='standalone', workspace='', port=None):
    text = settings.CONFIG.format(owner=json.dumps(owner), port=f'port = {port}' if port else '# port = 8787',
                                  workspace=f'workspace = {json.dumps(str(workspace), ensure_ascii=False)}'
                                  if workspace else '# workspace = ""')
    with (root / 'resident.toml').open('x', encoding='utf8') as stream:
        stream.write(text)
    path = root / 'resident.db'
    path.touch(mode=0o600, exist_ok=False)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('CREATE TABLE choices(name TEXT PRIMARY KEY, value TEXT NOT NULL) STRICT')
        db.execute('CREATE TABLE mailbox(id TEXT PRIMARY KEY) STRICT')
        db.execute('INSERT INTO mailbox VALUES (?)', (secrets.token_hex(32),))
        db.execute(f'PRAGMA user_version={VERSION}')


@contextmanager
def open_home(root, *, readonly=False):
    path = root / 'resident.db'
    settings.private(path)
    mode = 'ro' if readonly else 'rw'
    with closing(sqlite3.connect(path.as_uri() + '?mode=' + mode, uri=True)) as db:
        db.row_factory = sqlite3.Row
        if db.execute('PRAGMA user_version').fetchone()[0] != VERSION:
            raise ValueError('unsupported resident.db format')
        yield db


def identity(db):
    row = db.execute('SELECT id FROM mailbox').fetchone()
    if not row:
        raise ValueError('missing resident identity')
    return row[0]


def get(db, key, default=None):
    row = db.execute('SELECT value FROM choices WHERE name=?', (key,)).fetchone()
    return json.loads(row[0]) if row else default


def put(db, key, value):
    db.execute('INSERT OR REPLACE INTO choices VALUES (?,?)', (key, json.dumps(value)))
