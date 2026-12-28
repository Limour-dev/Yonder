"""One-off, offline v121 → v122 conversion. Stop the node and back up the guild first."""
import argparse
from contextlib import closing
from pathlib import Path
import sqlite3

from . import inspection, ownership, references, store


def upgrade(directory):
    if store.SCHEMA_VERSION != 122:
        raise ValueError('this conversion is for v122 only')
    uri = (directory / store.DB_NAME).resolve().as_uri() + '?mode=rw'
    with ownership.exclusive(directory), closing(sqlite3.connect(uri, uri=True, isolation_level=None)) as db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA synchronous=FULL')
        # SQLite rebuild: incoming references must keep the original name, not the staging name.
        db.execute('PRAGMA foreign_keys=OFF')
        db.execute('PRAGMA legacy_alter_table=ON')
        db.execute('BEGIN IMMEDIATE')
        if db.execute('PRAGMA user_version').fetchone()[0] != 121:
            raise ValueError('expected schema v121')
        store.check_rules(db)
        node, guild = db.execute('SELECT node_id,guild_id FROM genesis').fetchone()
        ownership.require_active(directory, dict(node_id=f'{node:016x}', guild_id=f'{guild:016x}'))
        total = inspection.check_snapshot(db)
        with closing(sqlite3.connect(':memory:')) as model:
            model.executescript(Path(__file__).with_name('schema.sql').read_text(encoding='utf8') + references.schema('main'))
            objects = dict(model.execute('SELECT name,sql FROM sqlite_schema WHERE sql IS NOT NULL'))
            # Only the action range changes. Preserve append order, all indexes and immutable guards.
            guards = db.execute("SELECT sql FROM sqlite_schema WHERE tbl_name='events' AND type IN ('index','trigger') AND sql IS NOT NULL").fetchall()
            db.execute('ALTER TABLE events RENAME TO old_events')
            db.execute(objects['events'])
            db.execute('''INSERT INTO events(rowid,id,actor,credential_id,action,request_key,request_hash,
                           object_id,created_at,result) SELECT rowid,* FROM old_events''')
            db.execute('DROP TABLE old_events')
            for sql, in guards:
                db.execute(sql)
            for name in ('articles_by_author', 'relations', 'fixed_relation', 'retain_relation', 'assertions', 'claims', 'by_relation'):
                db.execute(objects[name])
            db.executemany('INSERT INTO relations VALUES(?,?,?,?)', model.execute('SELECT * FROM relations'))
        if inspection.check_snapshot(db) != total:
            raise ValueError('ledger changed during conversion')
        db.execute('PRAGMA user_version=122')
        db.commit()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    upgrade(parser.parse_args().directory)
