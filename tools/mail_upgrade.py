"""Once, offline: python3 -m tools.mail_upgrade GUILD_DIRECTORY (v101 → v102)."""
from contextlib import closing
from pathlib import Path
import sqlite3
import sys

from yonder import audit, genesis, ownership, store


def upgrade(directory):
    uri = (directory / store.DB_NAME).resolve().as_uri() + '?mode=rw'
    with ownership.exclusive(directory), closing(sqlite3.connect(uri, uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=OFF')  # Rebuild the referenced events table inside one transaction.
        db.execute('BEGIN IMMEDIATE')
        if store.SCHEMA_VERSION != 102 or db.execute('PRAGMA user_version').fetchone()[0] != 101:
            raise ValueError('expected v101 guild and v102 code')
        node, guild = db.execute('SELECT node_id,guild_id FROM genesis').fetchone()
        ownership.require_active(directory, dict(node_id=f'{node:016x}', guild_id=f'{guild:016x}'))
        store.check_rules(db)
        store.check_database(db)
        with closing(sqlite3.connect(':memory:')) as schema:
            schema.executescript(Path(genesis.__file__).with_name('schema.sql').read_text(encoding='utf8'))
            genesis.install_guards(schema)
            # Preserve append order as well as the externally visible event IDs.
            db.execute('CREATE TEMP TABLE receipts AS SELECT rowid,* FROM events')
            db.execute('DROP TABLE events')
            for sql, in schema.execute('''SELECT sql FROM sqlite_schema WHERE sql IS NOT NULL AND
                    tbl_name IN ('events','letters','chat_blocks','unread_mail') ORDER BY rowid'''):
                db.execute(sql)
            db.execute('''INSERT INTO events(rowid,id,actor,credential_id,action,request_key,request_hash,
                                              object_id,created_at,result) SELECT * FROM receipts''')
        store.check_database(db)
        audit.verify(db)
        db.execute('PRAGMA user_version=102')
        db.commit()


if __name__ == '__main__':
    upgrade(Path(sys.argv[1]))
