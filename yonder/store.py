"""Single-node persistence. All business writes use the same SQLite writer lock."""

from contextlib import closing, contextmanager
from time import time_ns
from hashlib import sha256
from pathlib import Path
import os
import sqlite3

from .codes import ACTION, TRANSFER_CODE
from .common import encode

DB_NAME = 'guild.sqlite3'
MAX_G = 10**15  # technical bound, also exact in JSON consumers using binary64
DAILY_G, UNCLAIMED_CAP_G, ASSET_LIMIT_G, GIFT_THRESHOLD_G = 10, 300, 3000, 5000  # trial defaults
SCHEMA_VERSION = 126
INCOME_POLICY = 1
CONTRACT_RULES = 1


ISSUANCE, PUBLIC_FUND, PUBLIC_ROOM = 1, 2, 3


def uid(db):
    """Allocate under the writer lock; failed writes roll the counter back too."""
    return db.execute('UPDATE id_sequence SET last_id=last_id+1 RETURNING last_id').fetchone()[0]


def request_digest(data):
    return sha256(encode(data)).digest()


def utc_now():
    return time_ns() // 1_000_000


def check_database(db):
    if ([row[0] for row in db.execute('PRAGMA integrity_check')] != ['ok'] or
            db.execute('PRAGMA foreign_key_check').fetchone()):
        raise ValueError('database check failed; do not serve this directory')


def check_rules(db):
    rules = db.execute('SELECT policy,contract_rules FROM genesis WHERE singleton=1').fetchone()
    if not rules:
        raise ValueError('missing genesis')
    if tuple(rules) != (INCOME_POLICY, CONTRACT_RULES):
        raise ValueError('unsupported guild rules; use matching code')


def guard_publications(db):
    # Connection-local guards also cover existing guilds without rewriting their schema.
    # SQLite REPLACE must run the immutable records' DELETE guards too.
    db.execute('PRAGMA recursive_triggers=ON')
    db.execute('''CREATE TEMP TRIGGER immutable_signature BEFORE UPDATE OF promise_id,issuer,space_id,
                  subject_issue_id,subject_promise_id,clause_revision_id,statement,form_input ON main.promises
                  BEGIN SELECT RAISE(ABORT, 'immutable signature'); END''')
    db.execute('''CREATE TEMP TRIGGER retain_signature BEFORE DELETE ON main.promises
                  BEGIN SELECT RAISE(ABORT, 'immutable signature'); END''')
    for op, ids in (('INSERT', 'NEW.event_id'), ('DELETE', 'OLD.event_id'), ('UPDATE', 'OLD.event_id,NEW.event_id')):
        db.execute(f'''CREATE TEMP TRIGGER immutable_publication_{op} BEFORE {op} ON main.originals
                       WHEN EXISTS (SELECT 1 FROM events WHERE id IN ({ids}) AND action={ACTION['fulfil-promise']})
                       BEGIN SELECT RAISE(ABORT, 'immutable publication'); END''')
        db.execute(f'''CREATE TEMP TRIGGER immutable_refs_{op} BEFORE {op} ON main.original_references
                       WHEN EXISTS (SELECT 1 FROM events WHERE id IN ({ids}) AND action={ACTION['fulfil-promise']})
                         OR EXISTS (SELECT 1 FROM promises WHERE promise_id IN ({ids}))
                       BEGIN SELECT RAISE(ABORT, 'immutable publication'); END''')


def space_histories(db):
    # A letter belongs to the roster at sending; a proposal to the roster at opening.
    # Rejoining starts a new history even if the wall clock hasn't advanced.
    # Connection-local views give existing guilds the same relations without a migration.
    for view, table, version in (('discussion', 'space_messages', 'version'),
                                 ('space_proposals', 'polls', 'space_version')):
        db.execute(f'''CREATE TEMP VIEW {view} AS
                       SELECT s.membership_id,s.member_id AS reader,item.* FROM main.{table} item
                       JOIN main.space_members s USING(space_id) WHERE item.{version}>=s.joined_version''')


class Connection(sqlite3.Connection):
    mailbox = None  # Only the node's live connections attach a temporary mailbox.
    mailbox_budget = None  # Supplied only by the live writer.


@contextmanager
def connect(directory: Path, *, readonly=False):
    path = directory / DB_NAME
    mode = 'ro' if readonly else 'rw'
    uri = path.resolve().as_uri() + '?mode=' + mode
    with closing(sqlite3.connect(uri, uri=True, isolation_level=None, factory=Connection)) as db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('PRAGMA synchronous=FULL')
        actual = db.execute('PRAGMA user_version').fetchone()[0]
        if actual != SCHEMA_VERSION:
            raise ValueError(f'unsupported schema v{actual}; expected v{SCHEMA_VERSION}; use matching code')
        check_rules(db)
        space_histories(db)
        if not readonly:
            guard_publications(db)
        yield db  # close also rolls back any failed/uncommitted transaction


def sync_directory(directory):
    if os.name == 'posix':
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


FORBIDDEN = ('forbidden', 'check your role in this operation', 403)


class Problem(Exception):
    def __init__(self, code, hint, status=400, *, recovery=None, original=None):
        self.recovery = recovery
        self.original = original
        super().__init__(code)
        self.code, self.hint, self.status = code, hint, status


# Merge both account indexes in ledger order. Lifetime debits alone can
# overflow SQLite's integer sum, but every running balance fits in ±MAX_G.
_BALANCE = '''SELECT coalesce(sum(delta_g),0) FROM (
                  SELECT seq,-amount_g AS delta_g FROM transfers WHERE source={account}
                  UNION ALL
                  SELECT seq,amount_g FROM transfers WHERE destination={account}
                  ORDER BY seq)'''
_ACCOUNT_SQL = _BALANCE.format(account='?1')
# Sum each escrow's net balance, not lifetime credits or debits across escrows.
_ESCROW_SQL = f'''SELECT coalesce(sum(({_BALANCE.format(account='a.id')})),0)
                  FROM accounts a WHERE a.owner=? AND a.kind!=0 '''


def balance(db, account):
    return db.execute(_ACCOUNT_SQL, (account,)).fetchone()[0]


def transfer(db, event, kind, ref, source, destination, amount):
    if type(amount) is not int or not 0 < amount <= MAX_G:
        raise Problem('invalid_amount', 'use positive whole G within the test limit')
    available = balance(db, source)
    if source == ISSUANCE:
        if amount - available > MAX_G:
            raise Problem('issuance_limit', 'test guild supply limit reached', 409)
    elif amount > available:
        raise Problem('insufficient_funds', 'check wallet and contract amounts', 409)
    cursor = db.execute('''INSERT INTO transfers(event_id,kind,reference,source,destination,amount_g)
                           VALUES (?,?,?,?,?,?)''', (event, TRANSFER_CODE[kind], ref, source, destination, amount))
    return cursor.lastrowid


def escrow_balance(db, actor):
    return db.execute(_ESCROW_SQL, (actor,)).fetchone()[0]


def budget_balance(db):
    sql = f'''SELECT coalesce(sum(({_BALANCE.format(account='a.id')})),0)
              FROM accounts a WHERE a.owner IS NULL AND a.kind=6 '''
    return db.execute(sql).fetchone()[0]


def wallet(db, actor):
    return {'available_g': balance(db, actor), 'escrow_g': escrow_balance(db, actor)}
