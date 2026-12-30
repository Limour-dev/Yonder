"""Offline v127 → v128, once per stopped guild after a verified backup."""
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
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('PRAGMA synchronous=FULL')
        db.execute('BEGIN IMMEDIATE')
        if store.SCHEMA_VERSION != 128 or db.execute('PRAGMA user_version').fetchone()[0] != 127:
            raise ValueError('expected schema 127 and the 128 server')
        store.check_rules(db)
        ids = db.execute('SELECT node_id,guild_id FROM genesis').fetchone()
        ownership.require_active(directory, {k: hex_id(ids[k]) for k in ids.keys()})
        store.check_database(db)
        # No previous letter held an object. No originals or existing custody change.
        db.execute('''ALTER TABLE objects ADD COLUMN message_id INTEGER REFERENCES messages(message_id)
                      CHECK (message_id IS NULL OR (holder IS NULL AND deposit IS NULL))''')
        inspection.check_snapshot(db)
        db.execute('PRAGMA user_version=128')
        db.commit()


if __name__ == '__main__':
    if len(sys.argv) != 2:
        sys.exit('python3 -m tools.letter_custody ABSOLUTE_GUILD_DIRECTORY')
    convert(Path(sys.argv[1]))
