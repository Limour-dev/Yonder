"""Offline, transactional v130–134 -> v135 conversion. Never starts or authorizes a node."""
import argparse
from contextlib import closing
from pathlib import Path
import sqlite3

from yonder import audit, originals, ownership, store


def statements(db, sql):
    # executescript would implicitly commit the preceding work on older Python.
    pending = ''
    for line in sql.splitlines(True):
        pending += line
        if sqlite3.complete_statement(pending):
            db.execute(pending)
            pending = ''
    if pending.strip():
        raise ValueError('incomplete conversion')


def replace_table(db, name):
    indexes = [row[0] for row in db.execute('''SELECT sql FROM sqlite_schema
               WHERE tbl_name=? AND type IN ('index','trigger') AND sql IS NOT NULL''', (name,))]
    db.execute(f'DROP TABLE {name}')
    db.execute(f'ALTER TABLE converted RENAME TO {name}')
    for statement in indexes:
        db.execute(statement)


def signatures(db, sql):
    definition = sql[sql.index('CREATE TABLE promises ('):sql.index('CREATE INDEX by_issuer ON promises')]
    db.execute(definition.replace('CREATE TABLE promises (', 'CREATE TABLE converted ('))
    for row in db.execute('SELECT * FROM promises'):
        # Old statements are already compact. Their frame offsets and claims stay put.
        raw = row['statement'].encode()
        db.executemany('INSERT INTO originals VALUES(?,?,?)', (
            (row['promise_id'], offset, raw[offset:offset + originals.BLOCK])
            for offset in range(0, len(raw), originals.BLOCK)))
        db.execute('INSERT INTO converted VALUES(?,?,?,?,?,?,?,?,?,?)', (*row[:6], len(raw), *row[7:]))
    replace_table(db, 'promises')
    statements(db, Path(store.__file__).with_name('uses.sql').read_text(encoding='utf8'))


def events(db, sql, version):
    # Widen only the action code range. The hidden rowid, NOT id, is replay order.
    start = sql.index('CREATE TABLE "events"')
    definition = sql[start:sql.index(') STRICT;', start) + len(') STRICT;')]
    db.execute(definition.replace('"events"', 'converted'))
    db.execute('INSERT INTO converted(rowid,id,actor,credential_id,action,request_key,request_hash,object_id,created_at,result) '
               'SELECT rowid,* FROM events ORDER BY rowid')
    replace_table(db, 'events')
    if version < 132:
        statements(db, sql[sql.index('CREATE TABLE key_offers ('):sql.index('-- The first space')])


def descriptions(db, sql, version):
    if version == 134:
        db.execute('DROP VIEW profiles')
        db.execute('ALTER TABLE descriptions RENAME TO old_profiles')
        subject = 'coalesce(member_id,object_id)'
    else:
        db.execute('ALTER TABLE profiles RENAME TO old_profiles')
        subject = 'member_id'
    statements(db, sql[sql.index('CREATE TABLE description_changes ('):sql.index('CREATE TABLE rooms (')])
    # Old nodes retained only current editions. Never infer a missing text from a receipt.
    db.execute(f'''INSERT INTO description_changes SELECT bio_id,{subject},body_bytes,skills,share_record,response
                   FROM old_profiles''')
    db.execute(f'INSERT INTO descriptions SELECT seq,{subject},bio_id FROM old_profiles')
    # A withdrawn profile may have held the greatest directory position.
    db.execute("""UPDATE sqlite_sequence SET seq=(SELECT seq FROM sqlite_sequence WHERE name='old_profiles')
                  WHERE name='descriptions' AND EXISTS (SELECT 1 FROM sqlite_sequence WHERE name='old_profiles')""")
    db.execute('DROP TABLE old_profiles')


def convert(directory):
    path = directory / store.DB_NAME
    if path.is_symlink() or path.stat().st_nlink != 1:
        raise ValueError('expected a private database file')
    uri = path.resolve().as_uri() + '?mode=rw'
    with ownership.exclusive(directory), closing(sqlite3.connect(uri, uri=True, isolation_level=None)) as db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA synchronous=FULL')
        # Preserve incoming references and views while replacing their targets.
        db.execute('PRAGMA foreign_keys=OFF')
        db.execute('PRAGMA legacy_alter_table=ON')
        db.execute('BEGIN EXCLUSIVE')
        version = db.execute('PRAGMA user_version').fetchone()[0]
        if store.SCHEMA_VERSION != 135 or not 130 <= version <= 134:
            raise ValueError('expected schema 130–134 and server 135')
        store.check_rules(db)
        store.check_database(db)
        sql = Path(store.__file__).with_name('schema.sql').read_text(encoding='utf8')
        if version == 130:
            signatures(db, sql)
        if version < 133:
            events(db, sql, version)
        descriptions(db, sql, version)
        store.check_database(db)
        store.space_histories(db)
        audit.verify(db)
        db.execute('PRAGMA user_version=135')
        db.commit()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path, help='stopped, isolated v130–134 directory; back up before conversion')
    convert(parser.parse_args().directory)
