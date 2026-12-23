"""Offline v110 → v111 export. Never replace the source or issue writer authority."""

import argparse
from contextlib import closing
from pathlib import Path
import sqlite3

from yonder import codes, genesis, inspection, originals, ownership, store
from yonder.secret_files import private_file


# v110 numbers in v111 codebook order. No names or aliases in the runtime.
SOURCE_CODES = (*range(40), 47, 52, 55, *range(57, 67), 69, 70, 72, 75, 77, 78, 79, 82, 83, 84,
                86, 87, 90, 91, 92, 94, *range(100, 106), 108, 109, 110, 113, 115, *range(117, 132))


def shared(db):
    # These texts were explicitly shared with all current and future space members.
    # Retain each author's original separately. A review is not a revision of someone else's work.
    db.execute('''CREATE TEMP TABLE manuscripts AS
        SELECT work_id id,space_id,body_bytes FROM src.space_work
        UNION ALL SELECT note_id,space_id,note_bytes FROM src.space_work WHERE note_id IS NOT NULL
        UNION ALL SELECT c.checkpoint_id,w.space_id,c.body_bytes FROM src.work_checkpoints c JOIN src.space_work w USING(work_id)
        UNION ALL SELECT review_id,w.space_id,r.body_bytes FROM src.work_reviews r JOIN src.space_work w USING(work_id)''')
    db.execute('INSERT INTO drafts SELECT id,space_id,NULL,body_bytes FROM manuscripts')
    db.execute("INSERT INTO space_drafts SELECT id,'read',id FROM manuscripts")

    # The roster version of the proposal also bounds access to its execution note.
    db.execute('''WITH texts(id,space,version,size,reply) AS (
        SELECT window_id,space_id,version,body_bytes,NULL FROM src.space_windows
        UNION ALL SELECT note_id,w.space_id,w.version,n.body_bytes,w.window_id
            FROM src.window_notes n JOIN src.space_windows w USING(window_id))
        INSERT INTO space_messages(message_id,space_id,version,sender,sent_at,body_bytes,reply_to_id)
        SELECT t.id,t.space,t.version,e.actor,e.created_at/1000,t.size,t.reply
        FROM texts t JOIN src.events e USING(id) ORDER BY e.rowid''')
    # Source events establish attribution, not new signed writes. '#' cannot be a client retry key.
    for table, key, name in [('drafts', 'draft_id', 'write-draft'), ('space_messages', 'message_id', 'send-space')]:
        db.execute(f'''INSERT INTO events(rowid,id,actor,credential_id,action,request_key,request_hash,object_id,created_at,result)
            SELECT e.rowid,e.id,e.actor,e.credential_id,?,'#'||e.id,e.request_hash,e.object_id,e.created_at,'{{"imported":true}}'
            FROM {table} t JOIN src.events e ON e.id=t.{key} WHERE NOT EXISTS (SELECT 1 FROM events WHERE id=e.id)''',
                   (codes.ACTION[name],))
    db.execute('INSERT INTO originals SELECT o.* FROM src.originals o JOIN events e ON e.id=o.event_id')
    for ref, in db.execute('SELECT id FROM manuscripts'):
        originals.index_paragraphs(db, ref, draft=True)
    for table, key in [('drafts', 'draft_id'), ('space_messages', 'message_id')]:
        if db.execute(f'''SELECT 1 FROM {table} t WHERE body_bytes !=
            coalesce((SELECT sum(length(content)) FROM originals WHERE event_id=t.{key}),0) LIMIT 1''').fetchone():
            raise ValueError('incomplete shared original')


def convert(db):
    if store.SCHEMA_VERSION != 111 or len(SOURCE_CODES) != len(codes.ACTIONS) or db.execute('PRAGMA src.user_version').fetchone()[0] != 110:
        raise ValueError('requires v110 source and v111 code')
    db.executescript('BEGIN;\n' + Path(store.__file__).with_name('schema.sql').read_text(encoding='utf8'))
    if db.execute('PRAGMA src.foreign_key_check').fetchone() or db.execute('PRAGMA src.integrity_check').fetchone()[0] != 'ok':
        raise ValueError('source database check failed')
    # Copy the existing sequence and public room, not the defaults for a fresh installation.
    db.execute('DELETE FROM main.id_sequence')
    db.execute('DELETE FROM main.rooms')
    for _, table, kind, _, without_rowid, _ in db.execute('PRAGMA main.table_list').fetchall():
        if kind != 'table' or table.startswith('sqlite_') or table in ('events', 'originals', 'opportunity_marks'):
            continue
        # Preserve both explicit and implicit cursors, even across gaps in the source.
        names = [r[1] for r in db.execute(f'PRAGMA main.table_info({table})')]
        if not without_rowid:
            names.insert(0, 'rowid')
        columns = ','.join(f'"{name}"' for name in names)
        db.execute(f'INSERT INTO main.{table}({columns}) SELECT {columns} FROM src.{table}')
    db.execute('DELETE FROM main.sqlite_sequence')
    db.execute('INSERT INTO main.sqlite_sequence SELECT * FROM src.sqlite_sequence')
    db.execute('CREATE TEMP TABLE actions(old INTEGER PRIMARY KEY,new INTEGER UNIQUE)')
    db.executemany('INSERT INTO actions VALUES (?,?)', ((old, new) for new, old in enumerate(SOURCE_CODES)))
    db.execute('''INSERT INTO events(rowid,id,actor,credential_id,action,request_key,request_hash,object_id,created_at,result)
        SELECT e.rowid,e.id,e.actor,e.credential_id,a.new,e.request_key,e.request_hash,e.object_id,e.created_at,e.result
        FROM src.events e JOIN actions a ON a.old=e.action ORDER BY e.rowid''')
    db.execute('''INSERT INTO opportunity_marks SELECT m.* FROM src.opportunity_marks m JOIN tasks t ON t.id=m.task_id
        WHERE t.state=0 AND t.version=m.version AND (m.seen OR m.dismissed OR m.bookmark_id IS NOT NULL)''')
    shared(db)
    genesis.install_guards(db)
    store.check_rules(db)
    inspection.check_snapshot(db)
    db.execute('PRAGMA user_version=111')
    db.commit()


def export(source, target):
    with ownership.exclusive(source):
        target.mkdir(mode=0o700)
        path = target / store.DB_NAME
        private_file(path).close()
        with closing(sqlite3.connect(path.resolve().as_uri(), uri=True)) as db:
            db.row_factory = sqlite3.Row
            db.execute('PRAGMA journal_mode=WAL')
            # Cyclic references are verified together by check_snapshot before committing.
            db.execute('PRAGMA foreign_keys=OFF')
            db.execute('ATTACH DATABASE ? AS src', ((source / store.DB_NAME).resolve().as_uri() + '?mode=ro',))
            convert(db)
        store.sync_directory(target)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('target', type=Path)
    args = parser.parse_args()
    export(args.source, args.target)
