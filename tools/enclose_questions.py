"""Offline, once per stopped v124/125 guild after a verified backup. Never starts a listener."""
from contextlib import closing
from pathlib import Path
import sqlite3
import sys

from yonder import inspection, ownership, store
from yonder.common import hex_id


def convert(directory):
    uri = (directory / store.DB_NAME).as_uri() + '?mode=rw'
    with ownership.exclusive(directory), closing(sqlite3.connect(uri, uri=True, isolation_level=None)) as db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=OFF')  # Rebuild two parent tables; validate all references before commit.
        db.execute('PRAGMA synchronous=FULL')
        db.execute('BEGIN IMMEDIATE')
        version = db.execute('PRAGMA user_version').fetchone()[0]
        if store.SCHEMA_VERSION != 126 or version not in (124, 125):
            raise ValueError('expected schema 124 or 125 and the 126 server')
        store.check_rules(db)
        ids = db.execute('SELECT node_id,guild_id FROM genesis').fetchone()
        ownership.require_active(directory, {k: hex_id(ids[k]) for k in ids.keys()})
        before = inspection.check_snapshot(db)
        schema = Path(store.__file__).with_name('schema.sql').read_text(encoding='utf8')
        if version == 124:
            for ddl in Path(store.__file__).with_name('enclosures.sql').read_text(encoding='utf8').split(';'):
                if ddl.strip():
                    db.execute(ddl)
        def rebuild():
            db.execute('DROP VIEW invite_status')
            db.execute('ALTER TABLE members RENAME TO identities')
            db.execute('PRAGMA legacy_alter_table=ON')
            db.execute('ALTER TABLE identities RENAME TO previous_identities')
            db.execute('ALTER TABLE events RENAME TO previous_events')
            for start, end in [('CREATE TABLE identities', 'CREATE TABLE credentials'),
                               ('CREATE TABLE "events"', '-- Seek in append order')]:
                statements = schema[schema.index(start):schema.index(end)]
                for sql in statements.split(';'):
                    if sql.strip():
                        db.execute(sql)
            db.execute('INSERT INTO identities SELECT * FROM previous_identities')
            db.execute('INSERT INTO events SELECT * FROM previous_events ORDER BY rowid')
            db.execute('DROP TABLE previous_identities')
            db.execute('DROP TABLE previous_events')
            for start in ('CREATE INDEX duty_changes', 'CREATE UNIQUE INDEX invitation_events',
                          'CREATE UNIQUE INDEX one_restriction_action', 'CREATE UNIQUE INDEX close_budget_once',
                          'CREATE UNIQUE INDEX revoke_invite_once', 'CREATE VIEW invite_status'):
                db.execute(schema[schema.index(start):].split(';', 1)[0])
        rebuild()
        db.execute('PRAGMA user_version=126')
        store.check_database(db)
        if inspection.check_snapshot(db) != before:
            raise ValueError('unexpected change to existing records')
        db.commit()


if __name__ == '__main__':
    if len(sys.argv) != 2:
        sys.exit('python3 -m tools.enclose_questions ABSOLUTE_GUILD_DIRECTORY')
    convert(Path(sys.argv[1]))
