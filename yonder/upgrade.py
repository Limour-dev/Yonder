"""Offline v112 → v113. Stop the writer and secure a verified backup first."""
import argparse
from contextlib import closing
from pathlib import Path
import sqlite3

from . import ownership, store
from .common import hex_id


def upgrade(directory):
    uri = (directory / store.DB_NAME).resolve().as_uri() + '?mode=rw'
    with ownership.exclusive(directory), closing(sqlite3.connect(uri, uri=True, isolation_level=None)) as db:
        # Rebuild just the event table to extend its action CHECK. Never renumber append positions.
        db.execute('PRAGMA foreign_keys=OFF')
        db.execute('PRAGMA legacy_alter_table=ON')
        db.execute('BEGIN IMMEDIATE')
        if store.SCHEMA_VERSION != 113 or db.execute('PRAGMA user_version').fetchone() != (112,):
            raise ValueError('requires an offline v112 guild')
        node, guild = db.execute('SELECT node_id,guild_id FROM genesis').fetchone()
        ownership.require_active(directory, dict(node_id=hex_id(node), guild_id=hex_id(guild)))
        store.check_database(db)
        schema = Path(__file__).with_name('schema.sql').read_text(encoding='utf8')
        start = schema.index('CREATE TABLE "events"')
        ddl = schema[start:schema.index(') STRICT;', start) + len(') STRICT;')]
        indexes = db.execute('''SELECT sql FROM sqlite_schema WHERE tbl_name='events'
                                AND type IN ('index','trigger') AND sql IS NOT NULL''').fetchall()
        db.execute('ALTER TABLE events RENAME TO old_events')
        db.execute(ddl)
        db.execute('INSERT INTO events SELECT * FROM old_events ORDER BY rowid')
        if db.execute('SELECT rowid,* FROM old_events EXCEPT SELECT rowid,* FROM events').fetchone():
            raise ValueError('event positions changed')
        db.execute('DROP TABLE old_events')
        for sql, in indexes:
            db.execute(sql)
        for statement in schema[schema.index('ALTER TABLE profiles'):].split(';'):
            if statement.strip():
                db.execute(statement)
        db.execute('PRAGMA user_version=113')
        store.check_database(db)
        db.commit()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    upgrade(parser.parse_args().directory)
