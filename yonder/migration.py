"""Explicit offline v84 → v88 upgrade. Never migrate on connect or grant writer authority."""

from contextlib import closing
import sqlite3

from . import ownership, store

DISCUSSIONS = ('article_discussions', 'discussion_posts', 'discussion_watches', 'muted_article_authors',
               'discussion_notices', 'discussion_reads', 'article_relations', 'revision_notices', 'article_post_sources')


def definitions(db):
    return {(table, name): sql for table, name, sql in db.execute('''
        SELECT tbl_name,name,sql FROM sqlite_schema
        WHERE sql IS NOT NULL AND name NOT GLOB 'sqlite_*' ORDER BY rowid''')}


def reference_schema():
    # Use the same DDL (including partial indexes and immutable triggers) as init.
    with closing(sqlite3.connect(':memory:')) as fresh:
        fresh.executescript(store.schema_sql())
        store.install_guards(fresh)
        return definitions(fresh)


def migrate_v84(db, target):
    additions = {key for key in target if key[0] in DISCUSSIONS or key == ('articles', 'article_backlinks')}
    old = {key: sql for key, sql in target.items() if key not in additions}
    events = target['events', 'events']
    old['events', 'events'] = events.replace('"events"', 'events', 1).replace('0 AND 125', '0 AND 116')
    if definitions(db) != old:
        raise ValueError('unexpected v84 schema; keep isolated')

    # Widen the receipt CHECK for discussion and revision actions. Preserve rowid,
    # not just event ID: nested settlements may commit in a different order.
    db.execute(events.replace('"events"', 'new_events', 1))
    db.execute('''INSERT INTO new_events(rowid,id,actor,credential_id,action,request_key,request_hash,
                                         object_id,created_at,result)
                  SELECT rowid,* FROM events ORDER BY rowid''')
    db.execute('DROP VIEW invite_status')
    db.execute('DROP TABLE events')
    db.execute('ALTER TABLE new_events RENAME TO events')
    for (table, name), sql in target.items():
        if (table, name) in additions or table == 'invite_status' or (table == 'events' and name != 'events'):
            db.execute(sql)


def upgrade_guild(directory):
    with ownership.exclusive(directory):
        path = directory / store.DB_NAME
        if path.is_symlink() or path.stat().st_nlink != 1:
            raise ValueError('database symlinks and hard links are not supported')
        uri = path.resolve().as_uri() + '?mode=rw'
        with closing(sqlite3.connect(uri, uri=True, isolation_level=None)) as db:
            db.row_factory = sqlite3.Row
            # SQLite table rebuild protocol: suspend FK actions on this connection
            # only. check_snapshot runs foreign_key_check before and after the rebuild.
            db.execute('PRAGMA foreign_keys=OFF')
            db.execute('PRAGMA synchronous=FULL')
            db.execute('BEGIN IMMEDIATE')
            version = db.execute('PRAGMA user_version').fetchone()[0]
            if version not in (84, store.SCHEMA_VERSION):
                raise ValueError(f'unsupported schema v{version}; expected v84 or v{store.SCHEMA_VERSION}')
            store.check_rules(db)
            if ownership.read_state(directory) is not None:
                node, guild = db.execute('SELECT node_id,guild_id FROM genesis').fetchone()
                ownership.require_active(directory, dict(node_id=f'{node:016x}', guild_id=f'{guild:016x}'))
            target = reference_schema()
            issued = store.check_snapshot(db)
            if version == 84:
                migrate_v84(db, target)
                db.execute(f'PRAGMA user_version={store.SCHEMA_VERSION}')
                if store.check_snapshot(db) != issued:
                    raise ValueError('issuance changed during upgrade')
            if definitions(db) != target:
                raise ValueError(f'unexpected v{store.SCHEMA_VERSION} schema; keep isolated')
            db.commit()
