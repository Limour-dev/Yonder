"""Offline schema 120 → 121. Stop the node and back up the whole guild first.

With an output file, rehearse on a private SQLite copy without writer authority.
With --apply, require the original active directory and migrate in one transaction.
Never republish an old post or infer guest access from guild visibility.
"""
import argparse
from contextlib import closing
import os
from pathlib import Path
import sqlite3

from . import inspection, ownership, store


def convert(db):
    if db.execute('PRAGMA user_version').fetchone()[0] != 120 or store.SCHEMA_VERSION != 121:
        raise ValueError('expected a schema 120 backup and schema 121 software')
    db.row_factory = sqlite3.Row
    store.check_rules(db)
    db.execute('PRAGMA foreign_keys=OFF')
    db.execute('PRAGMA legacy_alter_table=ON')
    with db:
        db.execute('BEGIN EXCLUSIVE')
        issued = inspection.check_snapshot(db)
        # Widen the event code range. Keep all receipts, rowids, guards and indexes.
        schema = db.execute("SELECT sql FROM sqlite_schema WHERE name='events'").fetchone()[0]
        if schema.count('action BETWEEN 0 AND 115') != 1:
            raise ValueError('unexpected event table')
        dependents = db.execute("SELECT sql FROM sqlite_schema WHERE tbl_name='events' AND type IN ('trigger','index') AND sql IS NOT NULL").fetchall()
        db.execute('ALTER TABLE events RENAME TO old_events')
        db.execute(schema.replace('action BETWEEN 0 AND 115', 'action BETWEEN 0 AND 116'))
        db.execute('INSERT INTO events(rowid,id,actor,credential_id,action,request_key,request_hash,object_id,created_at,result) SELECT rowid,* FROM old_events')
        if db.execute('SELECT rowid,* FROM old_events EXCEPT SELECT rowid,* FROM events LIMIT 1').fetchone():
            raise ValueError('receipt mismatch')
        db.execute('DROP TABLE old_events')
        for sql, in dependents:
            db.execute(sql)
        db.execute('''CREATE TABLE revision_watches (
            member_id INTEGER NOT NULL REFERENCES members(id),
            article_id INTEGER NOT NULL REFERENCES articles(article_id) ON DELETE CASCADE,
            PRIMARY KEY(member_id,article_id)) STRICT, WITHOUT ROWID''')
        db.execute('DROP INDEX watched_sources')
        db.execute('CREATE INDEX watched_sources ON revision_watches(article_id)')
        db.execute('''INSERT INTO revision_watches SELECT member_id,article_id FROM discussion_watches
                      WHERE discussion_id IS NULL''')
        # Preserve explicit historical associations, without inventing mentions in signed text.
        db.execute("CREATE TABLE archived_responses AS SELECT * FROM article_relations WHERE relation='response'")
        db.execute('ALTER TABLE article_relations RENAME TO old_relations')
        db.execute('''CREATE TABLE article_relations (
            article_id INTEGER NOT NULL REFERENCES articles(article_id) ON DELETE CASCADE,
            position INTEGER NOT NULL,
            source_id INTEGER NOT NULL REFERENCES events(id) CHECK (source_id<article_id),
            relation TEXT NOT NULL CHECK (relation='revision'),
            PRIMARY KEY (article_id,position)) STRICT, WITHOUT ROWID''')
        db.execute("INSERT INTO article_relations SELECT * FROM old_relations WHERE relation='revision'")
        db.execute('DROP TABLE old_relations')
        db.execute('CREATE INDEX article_backlinks ON article_relations(source_id,article_id)')
        db.execute('''CREATE TABLE archived_replies AS
                      SELECT message_id,reply_to_id FROM messages WHERE reply_to_id IS NOT NULL
                      UNION ALL SELECT message_id,reply_to_id FROM space_messages WHERE reply_to_id IS NOT NULL''')
        db.execute('DROP INDEX messages_by_reply')
        db.execute('DROP INDEX letter_threads')
        db.execute('ALTER TABLE messages DROP COLUMN reply_to_id')
        db.execute('ALTER TABLE space_messages DROP COLUMN reply_to_id')
        db.execute('ALTER TABLE letter_details DROP COLUMN thread_id')
        db.execute('ALTER TABLE original_references ADD COLUMN selection TEXT CHECK(selection IS NULL OR paragraph IS NULL)')
        db.execute('DROP VIEW mentions')
        db.execute('''CREATE VIEW mentions AS SELECT event_id,offset,kind,node_id,guild_id,object_id,paragraph,note_number,selection
                      FROM original_references JOIN object_addresses ON id=address_id''')
        # Keep original bytes and authors with their historical audiences. No live
        # endpoint queries these tables. Renaming with FK propagation retains the
        # cyclic post/topic constraints and the immutable issue note triggers.
        db.execute('PRAGMA legacy_alter_table=OFF')
        for table in ('issue_notes', 'discussion_notices', 'discussion_reads', 'discussion_watches',
                      'muted_article_authors', 'discussion_posts', 'article_discussions'):
            db.execute(f'ALTER TABLE {table} RENAME TO archived_{table}')
        db.execute('PRAGMA user_version=121')
        if inspection.check_snapshot(db) != issued:
            raise ValueError('net issuance changed')


def copy_database(directory, output):
    source = (directory / store.DB_NAME).resolve().as_uri() + '?mode=ro'
    os.close(os.open(output, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    try:
        with closing(sqlite3.connect(source, uri=True)) as old, closing(sqlite3.connect(output)) as db:
            old.backup(db)
            convert(db)
    except BaseException:
        output.unlink(missing_ok=True)
        raise


def apply(directory):
    # Keep both inodes and writer.state intact. A copy must never acquire authority.
    uri = (directory / store.DB_NAME).resolve().as_uri() + '?mode=rw'
    with ownership.exclusive(directory), closing(sqlite3.connect(uri, uri=True)) as db:
        node, guild = db.execute('SELECT node_id,guild_id FROM genesis WHERE singleton=1').fetchone()
        ownership.require_active(directory, dict(node_id=f'{node:016x}', guild_id=f'{guild:016x}'))
        db.execute('PRAGMA synchronous=FULL')
        convert(db)

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source_directory', type=Path)
    parser.add_argument('new_database_file', type=Path, nargs='?')
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    if args.apply == bool(args.new_database_file):
        parser.error('choose an unused rehearsal output file OR --apply')
    if args.apply:
        apply(args.source_directory)
    else:
        with ownership.exclusive(args.source_directory):
            copy_database(args.source_directory, args.new_database_file)
