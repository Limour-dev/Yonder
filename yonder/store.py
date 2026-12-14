"""Single-node persistence. All business writes use the same SQLite writer lock."""

from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
from uuid import uuid4

from .common import digest, private_file, secret_file

DB_NAME = 'guild.sqlite3'
MAX_G = 10**15  # technical bound, also exact in JSON consumers using binary64
MIGRATIONS = ('schema.sql', 'migrate_v2.sql', 'migrate_v3.sql', 'migrate_v4.sql',
              'migrate_v5.sql', 'migrate_v6.sql')
SCHEMA_VERSION = len(MIGRATIONS)


def uid():
    return uuid4().hex


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec='microseconds')


def initialize(directory: Path, grant_g: int, clock=utc_now):
    if type(grant_g) is not int or not 0 < grant_g <= MAX_G:
        raise ValueError(f'grant must be an integer between 1 and {MAX_G}')
    directory.mkdir(mode=0o700)
    bootstrap = secret_file(directory / 'root.invite', 'invite', create=True)
    path = directory / DB_NAME
    private_file(path).close()
    with closing(sqlite3.connect(path, isolation_level=None)) as db:
        db.execute('PRAGMA journal_mode=WAL')
        build_schema(db)
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('BEGIN IMMEDIATE')
        now = clock()
        db.execute("INSERT INTO genesis VALUES (1,?,?,?,'G','m1-test-v1',?,?)",
                   (uid(), uid(), uid(), grant_g, now))
        db.execute('INSERT INTO invites VALUES (?,?,NULL,?)', (uid(), digest(bootstrap), now))
        db.execute("INSERT INTO accounts VALUES ('issuance','issuance',NULL)")
        db.commit()


def check_database(db):
    if ([row[0] for row in db.execute('PRAGMA integrity_check')] != ['ok'] or
            db.execute('PRAGMA foreign_key_check').fetchone()):
        raise ValueError('database check failed; do not serve this directory')


def build_schema(db):
    version = db.execute('PRAGMA user_version').fetchone()[0]
    files = MIGRATIONS[version:]
    sql = '\n'.join(Path(__file__).with_name(f).read_text(encoding='utf8') for f in files)
    db.execute('PRAGMA foreign_keys=OFF')
    db.executescript('BEGIN IMMEDIATE;\n' + sql)
    for table in ('genesis', 'invites', 'contracts', 'submissions', 'attempts',
                  'accounts', 'transfers', 'events', 'failure_notes', 'extensions', 'disputes', 'offers'):
        for op in ('UPDATE', 'DELETE'):
            db.execute(f'''CREATE TRIGGER IF NOT EXISTS immutable_{table}_{op} BEFORE {op} ON {table}
                           BEGIN SELECT RAISE(ABORT, 'immutable record'); END''')
    check_database(db)
    db.commit()


@contextmanager
def connect(directory: Path, *, version=SCHEMA_VERSION, readonly=False):
    mode = 'ro' if readonly else 'rw'
    uri = (directory / DB_NAME).resolve().as_uri() + '?mode=' + mode
    with closing(sqlite3.connect(uri, uri=True, isolation_level=None)) as db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('PRAGMA synchronous=FULL')
        actual = db.execute('PRAGMA user_version').fetchone()[0]
        allowed = (version,) if isinstance(version, int) else version
        if actual not in allowed:
            raise ValueError(f'unsupported schema v{actual}; expected {allowed}; check path or migration')
        if not db.execute('SELECT id FROM genesis WHERE singleton=1').fetchone():
            raise ValueError('missing genesis')
        yield db  # close also rolls back any failed/uncommitted transaction


def backup(directory: Path, target: Path, *, migrate=False):
    versions = tuple(range(1, SCHEMA_VERSION)) if migrate else (SCHEMA_VERSION,)
    with connect(directory, version=versions) as db:
        target.mkdir(mode=0o700)
        path = target / DB_NAME
        private_file(path).close()
        with closing(sqlite3.connect(path)) as snapshot:
            db.backup(snapshot)
            check_database(snapshot)
            if migrate:
                build_schema(snapshot)


class Problem(Exception):
    def __init__(self, code, hint, status=400):
        super().__init__(code)
        self.code, self.hint, self.status = code, hint, status


def balance(db, account):
    return sum(r[0] for r in db.execute('SELECT delta_g FROM entries WHERE account=?', (account,)))


def transfer(db, event, kind, ref, source, destination, amount):
    if type(amount) is not int or not 0 < amount <= MAX_G:
        raise Problem('invalid_amount', 'use positive whole G within the test limit')
    available = balance(db, source)
    if source == 'issuance':
        if amount - available > MAX_G:
            raise Problem('issuance_limit', 'test guild supply limit reached', 409)
    elif amount > available:
        raise Problem('insufficient_funds', 'check wallet and contract amounts', 409)
    cursor = db.execute('''INSERT INTO transfers(event_id,kind,reference,source,destination,amount_g)
                           VALUES (?,?,?,?,?,?)''', (event, kind, ref, source, destination, amount))
    return cursor.lastrowid


def wallet(db, actor):
    rows = db.execute("SELECT id FROM accounts WHERE owner=? AND kind!='wallet'", (actor,))
    return {'available_g': balance(db, 'wallet:' + actor),
            'escrow_g': sum(balance(db, row[0]) for row in rows)}
