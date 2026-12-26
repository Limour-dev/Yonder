"""Offline only: install empty reference tables on a stopped v118 guild. Back up first."""
import argparse
from contextlib import closing
from pathlib import Path
import sqlite3

from . import references, store


def upgrade(directory):
    uri = (directory / store.DB_NAME).resolve().as_uri() + '?mode=rw'
    with closing(sqlite3.connect(uri, uri=True, timeout=0, isolation_level=None)) as db:
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('PRAGMA locking_mode=EXCLUSIVE')
        db.execute('BEGIN EXCLUSIVE')
        if db.execute('PRAGMA user_version').fetchone()[0] != 118 or store.SCHEMA_VERSION != 119:
            raise ValueError('expected a stopped schema 118 guild')
        store.check_rules(db)
        store.check_database(db)
        # executescript may commit the pending transaction. Execute complete statements instead.
        statement = ''
        for line in references.schema('main').splitlines(True):
            statement += line
            if sqlite3.complete_statement(statement):
                db.execute(statement)
                statement = ''
        if statement.strip():
            raise ValueError('incomplete reference schema')
        db.execute('PRAGMA user_version=119')
        store.check_database(db)
        db.commit()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    upgrade(parser.parse_args().directory)
