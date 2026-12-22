"""Offline conversion of a stopped v90 guild. Never grant writer authority."""

from contextlib import closing
import sqlite3

from . import originals, ownership, snapshots, store


def definitions(db):
    return dict(db.execute('''SELECT name,sql FROM sqlite_schema
                              WHERE sql IS NOT NULL AND name NOT GLOB 'sqlite_*' ORDER BY rowid'''))


def move_letters(db, target):
    db.execute(target['originals'])
    for table, index in [('messages', 'messages_by_attempt'), ('space_messages', 'space_discussion')]:
        db.execute(f'ALTER TABLE {table} RENAME TO previous')
        db.execute(target[table])
        columns = [row['name'] for row in db.execute('PRAGMA table_info(previous)')]
        columns[columns.index('body')] = 'length(CAST(body AS BLOB))'
        db.execute(f"INSERT INTO {table} SELECT {','.join(columns)} FROM previous")
        for rowid, mid in db.execute('SELECT rowid,message_id FROM previous'):
            with db.blobopen('previous', 'body', rowid, readonly=True) as source:
                originals.save(db, mid, source)
        db.execute('DROP TABLE previous')
        db.execute(target[index])


def upgrade(directory):
    path = directory / store.DB_NAME
    with ownership.exclusive(directory), closing(sqlite3.connect(':memory:')) as template:
        if path.is_symlink() or path.stat().st_nlink != 1:
            raise ValueError('database symlinks and hard links are not supported')
        template.executescript(store.schema_sql())
        store.install_guards(template)
        target = definitions(template)
        original = target.copy()
        del original['originals']
        for table in ('messages', 'space_messages'):
            original[table] = target[table].replace('body_bytes INTEGER NOT NULL CHECK (body_bytes>0)', 'body TEXT NOT NULL')
        uri = path.resolve().as_uri() + '?mode=rw'
        with closing(sqlite3.connect(uri, uri=True, isolation_level=None)) as db:
            db.row_factory = sqlite3.Row
            # SQLite's table rebuild procedure: do not retarget views or incoming foreign keys.
            # Both snapshot checks explicitly run foreign_key_check, even with enforcement off.
            db.execute('PRAGMA foreign_keys=OFF')
            db.execute('PRAGMA legacy_alter_table=ON')
            db.execute('PRAGMA synchronous=FULL')
            db.execute('BEGIN IMMEDIATE')
            version = db.execute('PRAGMA user_version').fetchone()[0]
            if version not in (90, 91) or definitions(db) != (original if version == 90 else target):
                raise ValueError('expected published v90 or upgraded v91 layout')
            store.check_rules(db)
            if ownership.read_state(directory) is not None:
                node, guild = db.execute('SELECT node_id,guild_id FROM genesis').fetchone()
                ownership.require_active(directory, dict(node_id=f'{node:016x}', guild_id=f'{guild:016x}'))
            issued = snapshots.check_snapshot(db)
            if version == 90:
                move_letters(db, target)
                db.execute('PRAGMA user_version=91')
                if definitions(db) != target or snapshots.check_snapshot(db) != issued:
                    raise ValueError('upgrade verification failed')
            db.commit()
