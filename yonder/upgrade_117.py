"""One-off offline transition for a v117 node with no commission history.

Run only on a stopped, isolated node with a separately verified backup. No new
identity, activation or clone is created. Existing writer authority is required.
"""
import argparse
from contextlib import closing
from pathlib import Path
import sqlite3

from . import genesis, inspection, ownership, store
from .common import hex_id


# Every obsolete fact table must be empty. Even historical records block the
# conversion; an operator must not erase a settled contract to satisfy this test.
EMPTY = ('tasks', 'contracts', 'attempts', 'submissions', 'open_keys', 'open_signatures',
         'delegations', 'delegation_ends', 'bounties', 'bounty_entries', 'bounty_timers',
         'subscriptions', 'opportunity_marks', 'failure_notes', 'disputes', 'offers',
         'jury_draws', 'arbitration_seats', 'ballots', 'seat_departures', 'initial_decisions',
         'appeals', 'extensions')
REBUILD = ('events', 'accounts', 'transfers', 'messages')


def convert(db, schema):
    store.check_database(db)
    store.check_rules(db)
    for table in EMPTY:
        if db.execute(f'SELECT 1 FROM {table} LIMIT 1').fetchone():
            raise ValueError(f'preserve existing {table}; conversion refused')
    if db.execute('SELECT 1 FROM messages WHERE attempt_id IS NOT NULL').fetchone():
        raise ValueError('preserve private references; conversion refused')
    # Rebuild only the changed SQLite CHECK/FK definitions. Preserve append order,
    # every original payload and the exact keys used for idempotency and replay.
    for view in ('effective_tasks', 'effective_attempts', 'official_tasks', 'dispute_deadlines',
                 'pending_releases', 'pending_seats'):
        db.execute(f'DROP VIEW {view}')
    for table in EMPTY:
        db.execute(f'DROP TABLE {table}')
    for name in REBUILD:
        db.execute(f'ALTER TABLE {name} RENAME TO prior_{name}')
    for name, sql in schema.execute("SELECT name,sql FROM sqlite_schema WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
        if not db.execute('SELECT 1 FROM sqlite_schema WHERE name=?', (name,)).fetchone():
            db.execute(sql)
    for name in REBUILD:
        columns = [r[1] for r in db.execute(f'PRAGMA table_info({name})')]
        prior = [r[1] for r in db.execute(f'PRAGMA table_info(prior_{name})')]
        if name == 'messages':
            prior.remove('attempt_id')  # verified NULL above
        if columns != prior:
            raise ValueError('unexpected column layout')
        # Keep rowid gaps as well as the replay order of the append-only log.
        fields = ','.join(['rowid', *columns] if name == 'events' else columns)
        db.execute(f'INSERT INTO {name}({fields}) SELECT {fields} FROM prior_{name} ORDER BY rowid')
        if db.execute(f'SELECT {fields} FROM prior_{name} EXCEPT SELECT {fields} FROM {name} LIMIT 1').fetchone():
            raise ValueError('record mismatch')
        db.execute(f'DROP TABLE prior_{name}')
    for name, sql in schema.execute("SELECT name,sql FROM sqlite_schema WHERE type IN ('index','trigger') AND sql IS NOT NULL"):
        if not db.execute('SELECT 1 FROM sqlite_schema WHERE name=?', (name,)).fetchone():
            db.execute(sql)
    inspection.check_snapshot(db)
    db.execute('PRAGMA user_version=118')


def upgrade(directory):
    uri = (directory / store.DB_NAME).resolve().as_uri() + '?mode=rw'
    with ownership.exclusive(directory), closing(sqlite3.connect(uri, uri=True, timeout=0)) as db, \
            closing(sqlite3.connect(':memory:')) as schema:
        schema.executescript(Path(__file__).with_name('schema.sql').read_text(encoding='utf8'))
        genesis.install_guards(schema)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA synchronous=FULL')
        db.execute('PRAGMA foreign_keys=OFF')
        db.execute('PRAGMA legacy_alter_table=ON')
        db.execute('BEGIN EXCLUSIVE')
        if store.SCHEMA_VERSION != 118 or db.execute('PRAGMA user_version').fetchone()[0] != 117:
            raise ValueError('expected v117 and the v118 converter')
        node, guild = db.execute('SELECT node_id,guild_id FROM genesis').fetchone()
        ownership.require_active(directory, dict(node_id=hex_id(node), guild_id=hex_id(guild)))
        convert(db, schema)
        db.commit()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    upgrade(parser.parse_args().directory)
