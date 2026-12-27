"""A home has an identity and choices. A clock, if installed, shares their transaction."""
from contextlib import closing, contextmanager
import json
import os
import secrets
import sqlite3
from tempfile import TemporaryDirectory
from pathlib import Path

from . import clock, settings

VERSION = 4


def initialize(db):
    db.execute('CREATE TABLE IF NOT EXISTS choices(name TEXT PRIMARY KEY, value TEXT NOT NULL) STRICT')
    db.execute('CREATE TABLE IF NOT EXISTS mailbox(id TEXT PRIMARY KEY) STRICT')
    if not db.execute('SELECT 1 FROM mailbox').fetchone():
        db.execute('INSERT INTO mailbox VALUES (?)', (secrets.token_hex(32),))
    db.execute(f'PRAGMA user_version={VERSION}')


def create(root, owner='standalone', workspace='', port=None):
    if os.path.lexists(root / 'clock.db'):
        raise ValueError('existing clock; see references/upgrade.md before continuing')
    text = settings.CONFIG.format(owner=json.dumps(owner), port=f'port = {port}' if port else '# port = 8787',
                                  workspace=f'workspace = {json.dumps(str(workspace), ensure_ascii=False)}'
                                  if workspace else '# workspace = ""')
    with (root / 'resident.toml').open('x', encoding='utf8') as stream:
        stream.write(text)
    path = root / 'resident.db'
    path.touch(mode=0o600, exist_ok=False)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        initialize(db)


def upgrade(root, *, guild):
    """Offline only. Publish once; never edit or replace the source database."""
    target = root / 'resident.db'
    old = root / 'clock.db'
    if os.path.lexists(target):
        raise ValueError('resident.db already exists; do not repeat upgrade')
    if not guild and not os.path.lexists(old) and not os.path.lexists(root / 'resident.toml'):
        settings.private(root.parent / 'bin/habitat')
        create(root)
        return
    settings.private(old)
    if guild != (settings.config(root)['owner'] != 'standalone'):
        raise ValueError('clock and selected home do not match')
    with TemporaryDirectory(dir=root) as tmp:
        path = Path(tmp) / 'resident.db'
        with closing(sqlite3.connect(old.as_uri() + '?mode=ro', uri=True)) as source, closing(sqlite3.connect(path)) as db:
            if source.execute('PRAGMA user_version').fetchone()[0] != 3:
                raise ValueError('expected clock.db v3')
            source.backup(db)
            db.row_factory = sqlite3.Row
            row = clock.state(db)
            if not row['paused'] or row['result'] in ('running', 'checking', 'stopping'):
                raise ValueError('pause and finish recovery with the original Skill first')
            with db:
                db.execute('BEGIN IMMEDIATE')
                initialize(db)
        os.link(path, target)


@contextmanager
def open_home(root, *, readonly=False):
    path = root / 'resident.db'
    settings.private(path)
    mode = 'ro' if readonly else 'rw'
    with closing(sqlite3.connect(path.as_uri() + '?mode=' + mode, uri=True)) as db:
        db.row_factory = sqlite3.Row
        if db.execute('PRAGMA user_version').fetchone()[0] != VERSION:
            raise ValueError('unsupported resident storage; keep the data and see references/upgrade.md')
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
