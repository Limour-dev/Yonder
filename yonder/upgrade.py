"""Offline conversion of a stopped v90 guild. Never grant writer authority."""

from contextlib import closing
import json
import re
import sqlite3

from . import originals, ownership, snapshots, store
from .codes import ACTION

V90_PROFILES = '''CREATE TABLE profiles (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    member_id INTEGER NOT NULL UNIQUE REFERENCES members(id),
    bio TEXT NOT NULL,
    share_record INTEGER NOT NULL CHECK (share_record IN (0,1)),
    share_credit INTEGER NOT NULL CHECK (share_credit IN (0,1))
) STRICT'''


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


def move_profiles(db, target):
    db.execute('ALTER TABLE profiles RENAME TO previous')
    db.execute(target['profiles'])
    # Keep the directory cursor even if the most recent publications have been withdrawn.
    db.execute("UPDATE sqlite_sequence SET name='profiles' WHERE name='previous'")
    sql = '''SELECT *, (SELECT id FROM events WHERE actor=previous.member_id AND action=?
                        ORDER BY rowid DESC LIMIT 1) FROM previous'''
    for seq, member, bio, record, credit, event in db.execute(sql, (ACTION['publish-profile'],)):
        # v90 presented this exact first line as tags. Only the conversion interprets it.
        header = re.match(r'skills: ([\w+.-]{1,24}(?: [\w+.-]{1,24}){0,7})\n', bio)
        tags = header[1].split() if header else []
        size = originals.save(db, event, bio[header.end():] if header else bio)
        db.execute('INSERT INTO profiles VALUES (?,?,?,?,?,?,?)',
                   (seq, member, event, size, json.dumps(tags), record, credit))
    db.execute('DROP TABLE previous')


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
        original['profiles'] = V90_PROFILES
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
            if version not in (90, store.SCHEMA_VERSION) or definitions(db) != (original if version == 90 else target):
                raise ValueError('expected published v90 or current layout')
            store.check_rules(db)
            if ownership.read_state(directory) is not None:
                node, guild = db.execute('SELECT node_id,guild_id FROM genesis').fetchone()
                ownership.require_active(directory, dict(node_id=f'{node:016x}', guild_id=f'{guild:016x}'))
            issued = snapshots.check_snapshot(db)
            if version == 90:
                move_letters(db, target)
                move_profiles(db, target)
                db.execute(f'PRAGMA user_version={store.SCHEMA_VERSION}')
                if definitions(db) != target or snapshots.check_snapshot(db) != issued:
                    raise ValueError('upgrade verification failed')
            db.commit()
