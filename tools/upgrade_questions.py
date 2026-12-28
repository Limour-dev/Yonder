"""Offline only: python3 -m tools.upgrade_questions DIRECTORY (v123 → v124)."""
from argparse import ArgumentParser
from contextlib import closing
from pathlib import Path
import sqlite3

from yonder import inspection, ownership, store
from yonder.common import hex_id


def upgrade(directory):
    path = directory / store.DB_NAME
    sql = Path(store.__file__).with_name('question_aliases.sql').read_text(encoding='utf8')
    with ownership.exclusive(directory), closing(sqlite3.connect(path.resolve().as_uri() + '?mode=rw',
                                                               uri=True, isolation_level=None)) as db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('PRAGMA synchronous=FULL')
        if db.execute('PRAGMA user_version').fetchone()[0] != 123:
            raise ValueError('expected a v123 guild')
        node, guild = db.execute('SELECT node_id,guild_id FROM genesis').fetchone()
        ownership.require_active(directory, dict(node_id=hex_id(node), guild_id=hex_id(guild)))
        store.check_rules(db)
        db.execute('BEGIN')
        issued = inspection.check_snapshot(db)
        db.commit()
        db.executescript('BEGIN IMMEDIATE;\nDROP TRIGGER retain_question;\n' + sql)
        db.execute('PRAGMA user_version=124')
        if inspection.check_snapshot(db) != issued:
            raise ValueError('unexpected change in issuance')
        db.commit()


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    upgrade(parser.parse_args().directory)
