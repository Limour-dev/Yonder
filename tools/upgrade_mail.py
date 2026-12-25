"""Convert a stopped v115/v116 guild to v117 in one transaction.

Run only offline: python3 -m tools.upgrade_mail PATH_TO_STOPPED_GUILD
"""
import argparse
from contextlib import closing
from pathlib import Path
import sqlite3

from yonder import inspection, ownership, store


def upgrade(directory):
    uri = (directory / store.DB_NAME).resolve().as_uri() + '?mode=rw'
    with ownership.exclusive(directory), closing(sqlite3.connect(uri, uri=True, isolation_level=None)) as db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('PRAGMA synchronous=FULL')
        db.execute('BEGIN IMMEDIATE')
        version = db.execute('PRAGMA user_version').fetchone()[0]
        if store.SCHEMA_VERSION != 117 or version not in (115, 116):
            raise ValueError('expected schema 115 or 116 and target 117')
        node, guild = db.execute('SELECT node_id,guild_id FROM genesis').fetchone()
        ownership.require_active(directory, dict(node_id=f'{node:016x}', guild_id=f'{guild:016x}'))
        store.check_rules(db)
        issued = inspection.check_snapshot(db)
        if version == 115:
            db.execute('ALTER TABLE rooms ADD COLUMN round_floor INTEGER NOT NULL DEFAULT 0 CHECK (round_floor>=0)')
            if db.execute('''SELECT 1 FROM participants p JOIN rooms r ON r.id=p.room_id JOIN letters m USING(room_id)
                             JOIN chat_blocks b ON b.member_id=p.member_id AND b.sender=m.sender
                             WHERE r.kind=1 AND m.seq>p.read_seq LIMIT 1''').fetchone():
                raise ValueError('unresolved muted DMs; no changes made; review before upgrading')
        db.execute('DROP VIEW unread_mail')
        # Build the new objects from the same definitions used for fresh guilds.
        with closing(sqlite3.connect(':memory:')) as schema:
            schema.executescript(Path(store.__file__).with_name('schema.sql').read_text(encoding='utf-8'))
            for name in ('read_marks', 'unread_mail'):
                db.execute(schema.execute('SELECT sql FROM sqlite_schema WHERE name=?', (name,)).fetchone()[0])
        # Preserve old annotations as inert text, without rewriting signed originals.
        db.execute('''UPDATE letter_details SET header=json_remove(header,'$.evidence_count','$.reply_items')''')
        db.execute('''UPDATE letter_details SET header=json_set(header,'$.annotation',attachment)
                      WHERE attachment NOT IN ('{}','')''')
        db.execute('ALTER TABLE letter_details DROP COLUMN attachment')
        db.execute('PRAGMA user_version=117')
        if inspection.check_snapshot(db) != issued:
            raise ValueError('ledger changed')
        db.commit()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    upgrade(parser.parse_args().directory)
