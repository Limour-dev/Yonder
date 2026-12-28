"""Offline only: python3 -m tools.upgrade_questions PATH (v122 -> v123)."""
from contextlib import closing
from pathlib import Path
import sqlite3
import sys

from yonder import inspection, ownership, store
from yonder.common import hex_id


def upgrade(directory, *, before_commit=None):
    with ownership.exclusive(directory), closing(sqlite3.connect(
            (directory / store.DB_NAME).resolve().as_uri() + '?mode=rw', uri=True, isolation_level=None)) as db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA synchronous=FULL')
        db.execute('PRAGMA foreign_keys=OFF')  # Rebuild the referenced table; verify all FKs before commit.
        db.execute('BEGIN EXCLUSIVE')
        if db.execute('PRAGMA user_version').fetchone()[0] != 122 or store.SCHEMA_VERSION != 123:
            raise ValueError('expected a v122 guild and v123 software')
        node, guild = db.execute('SELECT node_id,guild_id FROM genesis').fetchone()
        ownership.require_active(directory, dict(node_id=hex_id(node), guild_id=hex_id(guild)))
        store.check_rules(db)
        issued = inspection.check_snapshot(db)
        # Preserve append order, all signed bytes and the writer's inode. Use the actual
        # destination DDL, not an independently maintained copy of the receipt schema.
        with closing(sqlite3.connect(':memory:')) as model:
            model.executescript(Path(store.__file__).with_name('schema.sql').read_text(encoding='utf8'))
            ddl = model.execute("SELECT sql FROM sqlite_schema WHERE tbl_name='events' AND type='table'").fetchone()[0]
            old = db.execute("SELECT sql FROM sqlite_schema WHERE name='events'").fetchone()[0]
            if old.replace('BETWEEN 0 AND 119', 'BETWEEN 0 AND 120') != ddl:
                raise ValueError('unexpected receipt schema')
            indexes = [row[0] for row in db.execute("SELECT sql FROM sqlite_schema WHERE tbl_name='events' AND type!='table' AND sql IS NOT NULL")]
            db.execute('PRAGMA legacy_alter_table=ON')
            db.execute(ddl.replace('"events"', 'new_events', 1))
            db.execute('''INSERT INTO new_events(rowid,id,actor,credential_id,action,request_key,
                                                request_hash,object_id,created_at,result)
                          SELECT rowid,* FROM events ORDER BY rowid''')
            db.execute('DROP TABLE events')
            db.execute('ALTER TABLE new_events RENAME TO events')
            for sql in indexes:
                db.execute(sql)
            for sql, in model.execute("SELECT sql FROM sqlite_schema WHERE tbl_name='questions' AND sql IS NOT NULL ORDER BY rowid"):
                db.execute(sql)
        db.execute('PRAGMA user_version=123')
        if inspection.check_snapshot(db) != issued:
            raise ValueError('ledger changed')
        if before_commit:
            before_commit(db)
        db.commit()


if __name__ == '__main__':
    upgrade(Path(sys.argv[1]))
