"""Explicit offline upgrade from the published v89 layout. Never grant writer authority."""

from contextlib import closing
import sqlite3

from . import ownership, snapshots, store


def definitions(db):
    return dict(db.execute('''SELECT name,sql FROM sqlite_schema
                              WHERE sql IS NOT NULL AND name NOT GLOB 'sqlite_*' ORDER BY rowid'''))


def upgrade_events(db, target):
    event_objects = {name for name, in db.execute("SELECT name FROM sqlite_schema WHERE tbl_name='events' AND name!='events'")}
    # Widen the action CHECK. Keep the append order (rowid), which can differ from event ID.
    db.execute(target['events'].replace('CREATE TABLE "events"', 'CREATE TABLE new_events', 1))
    db.execute('''INSERT INTO new_events(rowid,id,actor,credential_id,action,request_key,request_hash,
                                         object_id,created_at,result) SELECT rowid,* FROM events''')
    db.execute('DROP TABLE events')
    db.execute('ALTER TABLE new_events RENAME TO events')
    for name, sql in target.items():
        if name == 'guest_articles' or name in event_objects:
            db.execute(sql)  # Reinstall indexes and immutability triggers; guest_articles starts empty.


def upgrade(directory):
    path = directory / store.DB_NAME
    with ownership.exclusive(directory), closing(sqlite3.connect(':memory:')) as template:
        if path.is_symlink() or path.stat().st_nlink != 1:
            raise ValueError('database symlinks and hard links are not supported')
        template.executescript(store.schema_sql())
        store.install_guards(template)
        target = definitions(template)
        original = target.copy()
        del original['guest_articles']
        original['events'] = target['events'].replace('action BETWEEN 0 AND 126', 'action BETWEEN 0 AND 125')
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
            if version not in (89, 90) or definitions(db) != (original if version == 89 else target):
                raise ValueError('expected published v89 or upgraded v90 layout')
            store.check_rules(db)
            if ownership.read_state(directory) is not None:
                node, guild = db.execute('SELECT node_id,guild_id FROM genesis').fetchone()
                ownership.require_active(directory, dict(node_id=f'{node:016x}', guild_id=f'{guild:016x}'))
            issued = snapshots.check_snapshot(db)
            if version == 89:
                upgrade_events(db, target)
                db.execute('PRAGMA user_version=90')
                if definitions(db) != target or snapshots.check_snapshot(db) != issued:
                    raise ValueError('upgrade verification failed')
            db.commit()
