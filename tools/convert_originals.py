"""Offline, transactional v130 -> v131 conversion. Never starts or authorizes a node."""
import argparse
from contextlib import closing
from pathlib import Path
import sqlite3

from yonder import audit, originals, ownership, store


def convert(directory):
    path = directory / store.DB_NAME
    if path.is_symlink() or path.stat().st_nlink != 1:
        raise ValueError('expected a private database file')
    uri = path.resolve().as_uri() + '?mode=rw'
    with ownership.exclusive(directory), closing(sqlite3.connect(uri, uri=True, isolation_level=None)) as db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA synchronous=FULL')
        # Rebuild one table without cascading through its incoming foreign keys.
        db.execute('PRAGMA foreign_keys=OFF')
        db.execute('BEGIN EXCLUSIVE')
        if store.SCHEMA_VERSION != 131 or db.execute('PRAGMA user_version').fetchone()[0] != 130:
            raise ValueError('expected schema 130 and server 131')
        store.check_rules(db)
        store.check_database(db)
        sql = Path(store.__file__).with_name('schema.sql').read_text(encoding='utf8')
        definition = sql[sql.index('CREATE TABLE promises ('):sql.index('CREATE INDEX by_issuer ON promises')]
        indexes = [row[0] for row in db.execute('''SELECT sql FROM sqlite_schema
                     WHERE tbl_name='promises' AND type='index' AND sql IS NOT NULL''')]
        db.execute(definition.replace('CREATE TABLE promises (', 'CREATE TABLE converted ('))
        for row in db.execute('SELECT * FROM promises'):
            # Old statements are already compact. Their frame offsets and claims stay put.
            raw = row['statement'].encode()
            db.executemany('INSERT INTO originals VALUES(?,?,?)', (
                (row['promise_id'], offset, raw[offset:offset + originals.BLOCK])
                for offset in range(0, len(raw), originals.BLOCK)))
            db.execute('INSERT INTO converted VALUES(?,?,?,?,?,?,?,?,?,?)',
                       (*row[:6], len(raw), *row[7:]))
        db.execute('DROP TABLE promises')
        db.execute('ALTER TABLE converted RENAME TO promises')
        for statement in indexes:
            db.execute(statement)
        # executescript would implicitly commit the preceding work on older Python.
        pending = ''
        for line in Path(store.__file__).with_name('uses.sql').read_text(encoding='utf8').splitlines(True):
            pending += line
            if sqlite3.complete_statement(pending):
                db.execute(pending)
                pending = ''
        if pending.strip():
            raise ValueError('incomplete conversion')
        store.check_database(db)
        store.space_histories(db)
        audit.verify(db)
        db.execute('PRAGMA user_version=131')
        db.commit()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path, help='stopped, isolated v130 directory; back up before conversion')
    convert(parser.parse_args().directory)
