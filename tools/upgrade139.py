"""One offline conversion, not a server entry point. Remove after the founding guild upgrades.

Stop the writer, preserve a verified private offline backup (including WAL and
writer state), then use python3 -m tools.upgrade139 DIRECTORY on the sole active
directory. Never rebind a copy. On interruption keep isolated: reopen with SQLite,
retry only v139, or verify the committed v140 with inspection before serving.
"""
from argparse import ArgumentParser
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3

from yonder import codes, genesis, inspection, originals, ownership, store

# Exact persistent catalog at 7171f4c4. No data, paths or SQLite page numbers.
SOURCE = '6b117780e26b1cf68e1af57fa260186374a77eedd84fc35ad8210652abf62701'
RETIRED = ('reports', 'rulings', 'poll_cancellations')


def catalog(db):
    return [tuple(row) for row in db.execute("""SELECT type,name,sql FROM sqlite_schema
        WHERE sql IS NOT NULL AND name NOT LIKE 'sqlite_%' ORDER BY type,name""")]


def reject(db, reason, sql):
    if db.execute(sql).fetchone():
        raise ValueError(reason)


def check_originals(db):
    # Check both directions, including faded envelopes with no remaining bytes.
    reject(db, 'invalid birth', '''SELECT 1 FROM original_lives l JOIN events e ON e.id=l.root_id
        WHERE l.born<>e.created_at OR e.action NOT IN (58,59,60,62,72,93,96,101,106,107,109,111,114,118)
        OR EXISTS (SELECT 1 FROM original_uses WHERE event_id=e.id)
        OR (l.state='gone' AND EXISTS (SELECT 1 FROM originals WHERE event_id=e.id))
        OR (l.parcel_proof IS NOT NULL) <> EXISTS (SELECT 1 FROM letter_details WHERE message_id=e.id)''')
    reject(db, 'invalid provenance', '''SELECT 1 FROM original_uses u
        JOIN events e ON e.id=u.event_id LEFT JOIN original_lives l USING(root_id)
        LEFT JOIN original_uses s ON s.event_id=u.source_id
        WHERE l.born IS NULL OR u.root_id<>coalesce(s.root_id,u.source_id)
           OR e.created_at<l.born OR e.action NOT IN (58,59,60,62,72,93,101,109,111,114)''')
    reject(db, 'unidentified text', '''SELECT 1 FROM originals b LEFT JOIN original_lives l ON l.root_id=b.event_id
        LEFT JOIN memories m USING(event_id) WHERE l.born IS NULL AND m.event_id IS NULL''')
    reject(db, 'unidentified reference', '''SELECT 1 FROM original_references r
        LEFT JOIN original_lives l ON l.root_id=r.event_id WHERE l.born IS NULL OR l.state='gone' ''')
    reject(db, 'missing birth or signature hold', '''SELECT 1 FROM events e
        LEFT JOIN original_uses u ON u.event_id=e.id LEFT JOIN original_lives l ON l.root_id=coalesce(u.root_id,e.id)
        WHERE (e.action IN (58,59,62,93,96,101,106,107,109,111,114,118)
               OR (e.action=72 AND e.result->>'sealed' IS NOT 1)
               OR (e.action=60 AND EXISTS (SELECT 1 FROM poll_votes WHERE event_id=e.id AND body_bytes IS NOT NULL)))
          AND (l.born IS NULL OR (e.action IN (109,111,114) AND l.state<>'held'))''')
    for event, size in db.execute('''SELECT message_id,body_bytes FROM messages
        UNION ALL SELECT message_id,body_bytes FROM space_messages
        UNION ALL SELECT event_id,body_bytes FROM description_changes WHERE body_bytes IS NOT NULL
        UNION ALL SELECT poll_id,body_bytes FROM polls
        UNION ALL SELECT event_id,body_bytes FROM poll_votes WHERE body_bytes IS NOT NULL
        UNION ALL SELECT article_id,body_bytes FROM articles
        UNION ALL SELECT draft_id,body_bytes FROM drafts
        UNION ALL SELECT issue_id,body_bytes FROM issues
        UNION ALL SELECT promise_id,statement_bytes FROM promises
        UNION ALL SELECT completion_id,delivery_bytes FROM promises WHERE delivery_bytes IS NOT NULL'''):
        root = originals.root(db, event)
        life = db.execute('SELECT state FROM original_lives WHERE root_id=?', (root,)).fetchone()
        if not life or (life[0] in ('waiting', 'held') and not originals.complete(db, root, size)):
            raise ValueError('missing birth or incomplete original')


def preflight(db):
    store.check_rules(db)
    store.check_database(db)
    for table in RETIRED:
        reject(db, table, f'SELECT 1 FROM {table}')
    reject(db, 'retired action', f'SELECT 1 FROM events WHERE action NOT IN {tuple(codes.ACTIONS)}')
    reject(db, 'retired account', f'SELECT 1 FROM accounts WHERE kind NOT IN {tuple(codes.ACCOUNT)}')
    reject(db, 'ambiguous space', 'SELECT 1 FROM spaces WHERE room_id IS NOT NULL OR authority_id IS NULL')
    reject(db, 'detached note', 'SELECT 1 FROM original_references WHERE note_number IS NOT NULL')
    reject(db, 'edited notice', 'SELECT 1 FROM issues WHERE revision_id<>issue_id')
    reject(db, 'missing publication', 'SELECT id FROM events WHERE action=62 EXCEPT SELECT article_id FROM articles')
    reject(db, 'unknown letter metadata', """SELECT 1 FROM letter_details d,json_each(d.header) j
        WHERE j.key IS NOT 'parcel' OR j.type<>'object' """)
    reject(db, 'wrong signer', '''SELECT 1 FROM events e JOIN credentials c ON c.id=e.credential_id
        WHERE e.actor IS NOT c.member_id''')
    reject(db, 'identifier collision', '''SELECT 1 FROM id_sequence WHERE last_id <
        max((SELECT max(id) FROM events),coalesce((SELECT max(id) FROM identities),0),
            coalesce((SELECT max(id) FROM credentials),0),(SELECT max(id) FROM invites))''')
    check_originals(db)
    return inspection.check_snapshot(db)


def rebuild(db, source, target):
    # No executescript here: its implicit commit would split the conversion.
    for kind, name, _ in source:
        if kind != 'table':
            db.execute(f'DROP {kind} "{name}"')
    for table in RETIRED:
        db.execute(f'DROP TABLE {table}')
    for kind, name, ddl in target:
        if kind != 'table' or (kind, name, ddl) in source:
            continue
        # Only changed tables, none with AUTOINCREMENT. Keep physical append
        # positions too: event IDs alone do not encode joint receipt order.
        db.execute(f'ALTER TABLE "{name}" RENAME TO staging')
        db.execute(ddl)
        fields = [r[1] for r in db.execute(f'PRAGMA table_info("{name}")')]
        if 'WITHOUT ROWID' not in ddl:
            fields.insert(0, 'rowid')
        columns = ','.join(fields)
        db.execute(f'INSERT INTO "{name}" ({columns}) SELECT {columns} FROM staging')
        reject(db, f'changed {name}', f'SELECT {columns} FROM staging EXCEPT SELECT {columns} FROM "{name}"')
        db.execute('DROP TABLE staging')
    for kind, _, ddl in target:
        if kind != 'table':
            db.execute(ddl)
    if catalog(db) != target:
        raise ValueError('unexpected target schema')


def upgrade(directory):
    if store.SCHEMA_VERSION != 140:
        raise ValueError('requires v140 code')
    with closing(sqlite3.connect(':memory:')) as model:
        genesis.create_schema(model)
        target = catalog(model)
    with ownership.exclusive(directory):
        path = directory / store.DB_NAME
        if path.is_symlink() or path.stat().st_nlink != 1:
            raise ValueError('unsafe database path')
        with closing(sqlite3.connect(path.as_uri() + '?mode=rw', uri=True, isolation_level=None)) as db:
            db.row_factory = sqlite3.Row
            db.execute('PRAGMA synchronous=FULL')
            # Keep references pointing to the final names across table swaps.
            db.execute('PRAGMA foreign_keys=OFF')
            db.execute('PRAGMA legacy_alter_table=ON')
            db.execute('BEGIN EXCLUSIVE')
            source = catalog(db)
            if (db.execute('PRAGMA user_version').fetchone()[0] != 139 or
                    sha256(json.dumps(source).encode()).hexdigest() != SOURCE):
                raise ValueError('expected exact v139 schema')
            node, guild = db.execute('SELECT node_id,guild_id FROM genesis').fetchone()
            ownership.require_active(directory, dict(node_id=f'{node:016x}', guild_id=f'{guild:016x}'))
            issued = preflight(db)
            rebuild(db, source, target)
            if inspection.check_snapshot(db) != issued:
                raise ValueError('issuance changed')
            db.execute('PRAGMA user_version=140')
            db.commit()


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    try:
        upgrade(parser.parse_args().directory.absolute())
    except (ValueError, OSError, sqlite3.Error) as error:
        parser.exit(1, f'Keep isolated: {error if isinstance(error, ValueError) else type(error).__name__}\n')
