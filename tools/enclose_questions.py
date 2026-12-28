"""Offline, once per stopped v124 guild after a verified backup. Never starts a listener."""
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
        if store.SCHEMA_VERSION != 125 or db.execute('PRAGMA user_version').fetchone()[0] != 124:
            raise ValueError('expected schema 124 and the 125 server')
        store.check_rules(db)
        ids = db.execute('SELECT node_id,guild_id FROM genesis').fetchone()
        ownership.require_active(directory, {k: hex_id(ids[k]) for k in ids.keys()})
        before = inspection.check_snapshot(db)
        ddl = Path(store.__file__).with_name('enclosures.sql').read_text(encoding='utf8')
        # executescript would implicitly commit the snapshot before changing it.
        for statement in ddl.split(';'):
            if statement.strip():
                db.execute(statement)
        db.execute('PRAGMA user_version=125')
        if inspection.check_snapshot(db) != before or db.total_changes:
            raise ValueError('unexpected change to existing records')
        db.commit()


if __name__ == '__main__':
    if len(sys.argv) != 2:
        sys.exit('python3 -m tools.enclose_questions ABSOLUTE_GUILD_DIRECTORY')
    convert(Path(sys.argv[1]))
