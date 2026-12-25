"""Offline v113 → v114. Stop the node and back up its private directory first."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3

from . import inspection, ownership, store
from .common import hex_id


def extend_events(db):
    # Widen the action CHECK using the canonical schema. Keep the original append
    # order (rowid), not ID order. No other table or incoming FK is renamed.
    with closing(sqlite3.connect(':memory:')) as schema:
        schema.executescript(Path(__file__).with_name('schema.sql').read_text(encoding='utf8'))
        create, = schema.execute("SELECT sql FROM sqlite_schema WHERE type='table' AND name='events'").fetchone()
    dependents = db.execute("""SELECT sql FROM sqlite_schema WHERE tbl_name='events'
                               AND type IN ('index','trigger') AND sql IS NOT NULL""").fetchall()
    db.execute('ALTER TABLE events RENAME TO previous_events')
    db.execute(create)
    db.execute('INSERT INTO events(rowid,id,actor,credential_id,action,request_key,request_hash,object_id,created_at,result) '
               'SELECT rowid,* FROM previous_events')
    db.execute('DROP TABLE previous_events')
    for statement, in dependents:
        db.execute(statement)


def upgrade(directory):
    with ownership.exclusive(directory), closing(sqlite3.connect(
            (directory / store.DB_NAME).absolute().as_uri() + '?mode=rw', uri=True, isolation_level=None)) as db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=OFF')
        db.execute('PRAGMA legacy_alter_table=ON')
        db.execute('PRAGMA synchronous=FULL')
        db.execute('BEGIN IMMEDIATE')
        if store.SCHEMA_VERSION != 114 or db.execute('PRAGMA user_version').fetchone()[0] != 113:
            raise ValueError('expected schema 113')
        node, guild = db.execute('SELECT node_id,guild_id FROM genesis').fetchone()
        ownership.require_active(directory, dict(node_id=hex_id(node), guild_id=hex_id(guild)))
        store.check_rules(db)
        inspection.check_snapshot(db)
        extend_events(db)
        db.execute("""ALTER TABLE members ADD COLUMN dm_retention TEXT NOT NULL DEFAULT 'persistent'
                      CHECK (dm_retention IN ('persistent','temporary'))""")
        for member, raw in db.execute('SELECT member_id,skills FROM profiles').fetchall():
            tags = json.loads(raw)
            keep = [tag for tag in tags if tag.lower() != 'ephemeral-dm']
            if keep != tags:
                db.execute("UPDATE members SET dm_retention='temporary' WHERE id=?", (member,))
                db.execute('UPDATE profiles SET skills=? WHERE member_id=?', (json.dumps(keep), member))
        db.execute('PRAGMA user_version=114')
        inspection.check_snapshot(db)
        db.commit()  # Any exception above closes the connection without committing.


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    upgrade(parser.parse_args().directory)
