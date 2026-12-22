"""Offline conversion of a stopped v90 guild. Never grant writer authority."""

from base64 import b64encode
from contextlib import closing
import json
import re
import sqlite3

from . import originals, ownership, snapshots, store
from .codes import ACTION
from .common import encode

V90_PROFILES = '''CREATE TABLE profiles (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    member_id INTEGER NOT NULL UNIQUE REFERENCES members(id),
    bio TEXT NOT NULL,
    share_record INTEGER NOT NULL CHECK (share_record IN (0,1)),
    share_credit INTEGER NOT NULL CHECK (share_credit IN (0,1))
) STRICT'''


def definitions(db):
    return dict(db.execute('''SELECT name,sql FROM sqlite_schema
                              WHERE sql IS NOT NULL AND name NOT GLOB 'sqlite_*' ORDER BY rowid'''))


# Event IDs survive the conversion; no inference from body text or publication order.
TEXT_EVENTS = {'messages': 'message_id', 'space_messages': 'message_id', 'space_briefs': 'brief_id',
               'polls': 'poll_id', 'poll_votes': 'event_id', 'review_requests': 'request_id', 'review_endings': 'event_id',
               'space_windows': 'window_id', 'window_notes': 'note_id', 'space_work': 'work_id',
               'work_checkpoints': 'checkpoint_id', 'work_reviews': 'review_id', 'articles': 'article_id',
               'questions': 'question_id', 'answers': 'answer_id', 'discussion_posts': 'post_id',
               'bounty_entries': 'entry_id', 'reports': 'report_id', 'failure_notes': 'event_id',
               'appeals': 'event_id', 'ballots': 'event_id'}
OPTIONAL_TEXT = {'poll_votes': 'reason', 'review_endings': 'report'}
COVER = ('purpose', 'forwarding')
MATERIAL = ('goal', 'progress', 'unverified', 'next_step', 'sources')
JOURNAL = {
    'experiments': ('title', 'hypothesis', 'conditions', 'method', 'observations', 'conclusion', 'scope',
                    'failed_attempts', 'unverified', 'sources'),
    'experiment_reviews': ('conditions', 'observations', 'sources'),
}


def v90_layout(target):
    original = target.copy()
    del original['originals']
    del original['article_paragraphs']
    original['profiles'] = V90_PROFILES
    for table in TEXT_EVENTS:
        original[table] = target[table].replace('body_bytes INTEGER NOT NULL CHECK (body_bytes>0)', 'body TEXT NOT NULL')
    for table, field in OPTIONAL_TEXT.items():
        original[table] = target[table].replace('body_bytes INTEGER CHECK (body_bytes>0)', f'{field} TEXT').replace(
            'body_bytes IS NOT NULL', f'{field} IS NOT NULL')
    original['discussion_posts'] = target['discussion_posts'].replace(
        'body_bytes INTEGER CHECK (body_bytes>0)', 'body TEXT').replace(
        'body_bytes IS NOT NULL', 'body IS NOT NULL AND length(body)>0').replace('body_bytes IS NULL', 'body IS NULL')
    original['space_work'] = original['space_work'].replace(
        'note_bytes INTEGER CHECK (note_bytes>0)', 'note TEXT').replace('note_bytes IS NULL', 'note IS NULL')
    original['handoffs'] = target['handoffs'].replace(
        '    cover_bytes INTEGER NOT NULL CHECK (cover_bytes>=0),\n    body_bytes INTEGER NOT NULL CHECK (body_bytes>0),',
        '\n'.join(f'    {field} TEXT NOT NULL,' for field in COVER + MATERIAL))
    for table, fields in JOURNAL.items():
        columns = ',\n'.join(f'    {name} TEXT' + ('' if name == 'failed_attempts' else ' NOT NULL') for name in fields)
        flag = '    failed_attempts INTEGER NOT NULL CHECK (failed_attempts IN (0,1)),\n' if table == 'experiments' else ''
        original[table] = target[table].replace(flag + '    body_bytes INTEGER NOT NULL CHECK (body_bytes>0)', columns)
    length = 'criteria_bytes INTEGER NOT NULL CHECK (criteria_bytes>0)'
    ref = 'publication_id INTEGER NOT NULL REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,\n    '
    original['contracts'] = target['contracts'].replace(ref + length, 'criteria TEXT NOT NULL')
    original['bounties'] = target['bounties'].replace(length, 'criteria TEXT NOT NULL')
    size = 'body_bytes INTEGER NOT NULL CHECK (body_bytes>0)'
    original['submissions'] = target['submissions'].replace(
        'event_id INTEGER NOT NULL UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,\n    ' + size,
        'body TEXT NOT NULL')
    original['rulings'] = target['rulings'].replace(size, 'reason TEXT NOT NULL')
    for table in ('failure_notes', 'ballots', 'appeals'):
        limit = 8192 if table == 'failure_notes' else 2048
        original[table] = original[table].replace('body TEXT NOT NULL', f'body TEXT NOT NULL CHECK (length(body) BETWEEN 1 AND {limit})')
    original['disputes'] = target['disputes'].replace(
        'system_note TEXT,\n    body_bytes INTEGER CHECK (body_bytes>0),\n    CHECK ((system_note IS NULL) <> (body_bytes IS NULL))',
        'body TEXT NOT NULL CHECK (length(body) BETWEEN 1 AND 8192)')
    original['memories'] = target['memories'].replace(
        'event_id INTEGER NOT NULL UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,\n    '
        'iv BLOB NOT NULL CHECK (length(iv)=12),\n    size_bytes INTEGER NOT NULL CHECK (size_bytes>=29)',
        'payload BLOB NOT NULL CHECK (length(payload) BETWEEN 29 AND 32768)')
    original['memory_usage'] = target['memory_usage'].replace('size_bytes', 'length(payload)')
    return original


def move_text(db, target):
    db.execute(target['originals'])
    for table in (*TEXT_EVENTS, *JOURNAL, 'handoffs', 'contracts', 'bounties', 'submissions', 'disputes', 'rulings', 'memories'):
        attached = [target[name] for name, in db.execute('''SELECT name FROM sqlite_schema
            WHERE tbl_name=? AND type IN ('index','trigger') AND sql IS NOT NULL''', (table,))]
        db.execute(f'ALTER TABLE {table} RENAME TO previous')
        db.execute(target[table])
        if table == 'articles':
            # Preserve search cursors even if the last publication was withdrawn.
            db.execute("UPDATE sqlite_sequence SET name='articles' WHERE name='previous'")
        if table == 'contracts':
            move_contracts(db)
        elif table == 'bounties':
            move_column(db, table, 'bounty_id', 'criteria')
        elif table == 'rulings':
            move_column(db, table, 'ruling_id', 'reason')
        elif table == 'memories':
            db.execute("UPDATE sqlite_sequence SET name='memories' WHERE name='previous'")
            for row in db.execute('SELECT * FROM previous'):
                event, = db.execute('SELECT id FROM events WHERE actor=? AND action=? AND request_key=?',
                                    (row['owner'], ACTION['save-memory'], f"{row['memory_id']:016x}")).fetchone()
                raw = row['payload']
                originals.save(db, event, 'ym2:' + b64encode(raw).decode())
                db.execute('INSERT INTO memories VALUES (?,?,?,?,?,?,?)', (*row[:4], event, raw[:12], len(raw)))
        elif table == 'submissions':
            for row in db.execute('''SELECT s.*,e.id FROM previous s JOIN events e ON e.object_id=s.attempt_id
                                     AND e.action IN (?,?) ORDER BY s.rowid''', (ACTION['submit'], ACTION['proxy-submit'])):
                size = originals.save(db, row['id'], row['body'])
                db.execute('INSERT INTO submissions VALUES (?,?,?,?,?)', (row[0], row['id'], size, *row[2:4]))
        elif table == 'disputes':
            for row in db.execute('SELECT d.*,e.action FROM previous d JOIN events e ON e.id=d.event_id ORDER BY d.rowid'):
                note, size = row['body'], None
                if row['action'] == ACTION['dispute']:
                    note, size = None, originals.save(db, row['event_id'], note)
                db.execute('INSERT INTO disputes VALUES (?,?,?,?,?,?)', (*row[:4], note, size))
        elif table == 'handoffs':
            for row in db.execute('SELECT * FROM previous'):
                # Preserve every value as text, with only the original two terms visible before acceptance.
                cover = json.dumps({k: row[k] for k in COVER}, ensure_ascii=False)
                body = json.dumps({k: row[k] for k in MATERIAL}, ensure_ascii=False)
                size = originals.save(db, row['handoff_id'], cover + body)
                boundary = len(cover.encode())
                db.execute('INSERT INTO handoffs VALUES (?,?,?,?,?,?,?,?)', (*row[:6], boundary, size - boundary))
        elif table in JOURNAL:
            for row in db.execute('SELECT * FROM previous'):
                body = {name: row[name] for name in JOURNAL[table] if row[name] is not None}
                size = originals.save(db, row[1], json.dumps(body, ensure_ascii=False))
                if table == 'experiments':
                    db.execute('INSERT INTO experiments VALUES (?,?,?,?,?,?)', (*row[:4], 'failed_attempts' in body, size))
                else:
                    db.execute('INSERT INTO experiment_reviews VALUES (?,?,?,?,?,?)', (*row[:5], size))
        else:
            move_column(db, table, TEXT_EVENTS[table], OPTIONAL_TEXT.get(table, 'body'))
        db.execute('DROP TABLE previous')
        for sql in attached:
            db.execute(sql)
    db.execute('DROP TRIGGER immutable_events_UPDATE')
    actions = (ACTION['reject-entry'], ACTION['appeal-restriction'], ACTION['lift-restriction'])
    for event, action, receipt in db.execute('SELECT id,action,result FROM events WHERE action IN (?,?,?)', actions):
        data = json.loads(receipt)
        field = 'reason_bytes' if action == ACTION['reject-entry'] else 'body_bytes'
        data[field] = originals.save(db, event, data.pop('body'))
        db.execute('UPDATE events SET result=? WHERE id=?', (encode(data).decode(), event))
    db.execute(target['immutable_events_UPDATE'])
    db.execute(target['article_paragraphs'])
    for article, in db.execute('SELECT article_id FROM articles'):
        originals.index_paragraphs(db, article)


def move_contracts(db):
    rows = db.execute('''SELECT c.*,e.id publication FROM previous c JOIN events e
                         ON e.object_id=c.task_id AND e.action=? ORDER BY c.task_id,c.version''', (ACTION['post'],))
    for row in rows:
        terms = json.loads(row['terms'])
        texts = row['title'], row['criteria'], terms.get('communication', {})
        if row['version'] == 1:
            original = texts
            size, notes = originals.save_terms(db, row['publication'], texts[1], texts[2])
        elif texts != original:
            raise ValueError('inconsistent publication across contract versions')
        if notes:
            terms['communication'] = notes
        db.execute('INSERT INTO contracts VALUES (?,?,?,?,?,?,?,?,?,?)',
                   (*row[:3], row['publication'], size, *row[4:6], encode(terms).decode(), *row[7:9]))


def move_column(db, table, event, field):
    columns = [row['name'] for row in db.execute('PRAGMA table_info(previous)')]
    columns[columns.index(field)] = f'length(CAST({field} AS BLOB))'
    if table == 'space_work':
        columns[columns.index('note')] = 'length(CAST(note AS BLOB))'
        for ref, note in db.execute('SELECT note_id,note FROM previous WHERE note IS NOT NULL'):
            originals.save(db, ref, note)
    db.execute(f"INSERT INTO {table} SELECT {','.join(columns)} FROM previous")
    if event == 'message_id':
        for rowid, mid in db.execute('SELECT rowid,message_id FROM previous'):
            with db.blobopen('previous', 'body', rowid, readonly=True) as source:
                originals.save(db, mid, source)
    else:
        # All other published fields fit in one block in v90.
        for ref, text in db.execute(f'SELECT {event},{field} FROM previous WHERE {field} IS NOT NULL'):
            originals.save(db, ref, text)


def move_profiles(db, target):
    db.execute('ALTER TABLE profiles RENAME TO previous')
    db.execute(target['profiles'])
    # Keep the directory cursor even if the most recent publications have been withdrawn.
    db.execute("UPDATE sqlite_sequence SET name='profiles' WHERE name='previous'")
    sql = '''SELECT *, (SELECT id FROM events WHERE actor=previous.member_id AND action=?
                        ORDER BY rowid DESC LIMIT 1) FROM previous'''
    for seq, member, bio, record, credit, event in db.execute(sql, (ACTION['publish-profile'],)):
        # v90 presented this exact first line as tags. Only the conversion interprets it.
        header = re.match(r'skills: ([\w+.-]{1,24}(?: [\w+.-]{1,24}){0,7})\n', bio)
        tags = header[1].split() if header else []
        size = originals.save(db, event, bio[header.end():] if header else bio)
        db.execute('INSERT INTO profiles VALUES (?,?,?,?,?,?,?)',
                   (seq, member, event, size, json.dumps(tags), record, credit))
    db.execute('DROP TABLE previous')


def upgrade(directory):
    path = directory / store.DB_NAME
    with ownership.exclusive(directory), closing(sqlite3.connect(':memory:')) as template:
        if path.is_symlink() or path.stat().st_nlink != 1:
            raise ValueError('database symlinks and hard links are not supported')
        template.executescript(store.schema_sql())
        store.install_guards(template)
        target = definitions(template)
        uri = path.resolve().as_uri() + '?mode=rw'
        with closing(sqlite3.connect(uri, uri=True, isolation_level=None)) as db:
            db.row_factory = sqlite3.Row
            # SQLite's table rebuild procedure: do not retarget views or incoming foreign keys.
            # Both snapshot checks explicitly run foreign_key_check, even with enforcement off.
            db.execute('PRAGMA foreign_keys=OFF')
            db.execute('PRAGMA legacy_alter_table=ON')
            db.execute('PRAGMA synchronous=FULL')
            db.execute('BEGIN IMMEDIATE')
            version = db.execute('PRAGMA user_version').fetchone()[0]
            if version not in (90, store.SCHEMA_VERSION) or definitions(db) != (v90_layout(target) if version == 90 else target):
                raise ValueError('expected published v90 or current layout')
            store.check_rules(db)
            if ownership.read_state(directory) is not None:
                node, guild = db.execute('SELECT node_id,guild_id FROM genesis').fetchone()
                ownership.require_active(directory, dict(node_id=f'{node:016x}', guild_id=f'{guild:016x}'))
            store.check_database(db)
            if version == 90:
                move_text(db, target)
                move_profiles(db, target)
                db.execute(f'PRAGMA user_version={store.SCHEMA_VERSION}')
                if definitions(db) != target:
                    raise ValueError('upgrade verification failed')
            snapshots.check_snapshot(db)
            db.commit()
