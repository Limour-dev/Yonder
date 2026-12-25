"""Offline only: stop the writer, back up the guild, then python -m yonder.upgrade DIRECTORY.

Freeze the ranges visible in v114. Lost temporary boundaries cannot be reconstructed.
"""
import argparse
import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path

from . import originals, ownership, store


def item_positions(db, mid):
    """Interpret v114 ordinals once, using the original v114 rules."""
    fence = ''
    table = previous = False
    for n, line in enumerate(originals.lines(originals.blocks(db, mid)), 1):
        text = line.strip()
        if text.startswith(('```', '~~~')) and (not fence or text.startswith(fence)):
            fence = '' if fence else text[:3]
            table = previous = False
            continue
        if fence:
            continue
        pipe = '|' in text
        divider = pipe and all(re.fullmatch(':?-+:?', cell.strip()) for cell in text.strip('|').split('|'))
        if re.match(r'^(?:[0-9]+[.、)]|[-+*])\s+', text) or (table and pipe and not divider):
            yield n
        table = pipe and (previous if divider else table)
        previous = pipe and not divider


def convert_references(db):
    rows = db.execute('''SELECT d.message_id,m.reply_to_id,d.header,d.attachment FROM letter_details d
                         JOIN messages m USING(message_id) WHERE json_type(d.header,'$.reply_items') IS NOT NULL
                         ORDER BY m.reply_to_id''')
    previous = None
    for mid, target, metadata, attachment in rows:
        header, details = json.loads(metadata), json.loads(attachment)
        numbers = details['reply_items'] = header.pop('reply_items')
        if previous != target:
            previous = target
            positions = list(item_positions(db, target))
        # A withdrawn source has no text. Preserve its submitted ordinals without inventing lines.
        if positions:
            header['reply_lines'] = [dict(first=positions[i-1], last=positions[i-1]) for i in numbers]
        db.execute('UPDATE letter_details SET header=?,attachment=? WHERE message_id=?',
                   (json.dumps(header), json.dumps(details), mid))


def upgrade(directory):
    with ownership.exclusive(directory):
        path = directory / store.DB_NAME
        uri = path.resolve().as_uri() + '?mode=rw'
        with closing(sqlite3.connect(uri, uri=True)) as db, db:
            db.execute('PRAGMA foreign_keys=ON')
            db.execute('BEGIN IMMEDIATE')
            if db.execute('PRAGMA user_version').fetchone()[0] != 114:
                raise ValueError('expected v114')
            node, guild = db.execute('SELECT node_id,guild_id FROM genesis').fetchone()
            ownership.require_active(directory, dict(node_id=f'{node:016x}', guild_id=f'{guild:016x}'))
            store.check_rules(db)
            store.check_database(db)
            db.execute('''ALTER TABLE resolutions ADD COLUMN after_seq INTEGER NOT NULL DEFAULT 0
                          CHECK (after_seq >= 0 AND after_seq < seq)''')
            db.execute('''UPDATE resolutions AS r SET after_seq=coalesce((
                          SELECT max(p.seq) FROM resolutions p WHERE p.room_id=r.room_id AND p.seq<r.seq),0)''')
            convert_references(db)
            store.check_database(db)
            db.execute('PRAGMA user_version=115')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    upgrade(parser.parse_args().directory)
