"""Single-node persistence. All business writes use the same SQLite writer lock."""

from contextlib import closing, contextmanager
from time import time_ns
from hashlib import sha256
from pathlib import Path
import os
import sqlite3

from .codes import TRANSFER
from .common import encode

DB_NAME = 'guild.sqlite3'
MAX_G = 10**15  # technical bound, also exact in JSON consumers using binary64
DAILY_G, UNCLAIMED_CAP_G, ASSET_LIMIT_G, GIFT_THRESHOLD_G = 10, 300, 3000, 5000  # trial defaults
SCHEMA_VERSION = 101  # Storage layout, independent of policy and contract revisions.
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


def install_guards(db):
    for table in ('genesis', 'outages', 'budgets', 'invites', 'contracts', 'submissions', 'attempts',
                  'reports', 'rulings', 'delegations', 'delegation_ends', 'bounties', 'bounty_entries',
                  'polls', 'poll_voters', 'poll_votes', 'poll_cancellations',
                  'review_requests', 'review_acceptances', 'review_endings',
                  'handoffs', 'handoff_decisions', 'space_briefs',
                  'work_checkpoints',
                  'space_windows', 'window_members', 'window_consents', 'window_starts', 'window_stops', 'window_notes',
                  'accounts', 'transfers', 'events', 'failure_notes', 'extensions', 'disputes', 'offers',
                  'jury_draws', 'arbitration_seats', 'ballots', 'seat_departures', 'initial_decisions', 'appeals'):
        for op in ('UPDATE', 'DELETE'):
            db.execute(f'''CREATE TRIGGER immutable_{table}_{op} BEFORE {op} ON {table}
                           BEGIN SELECT RAISE(ABORT, 'immutable record'); END''')


def schema_sql():
    return Path(__file__).with_name('schema.sql').read_text(encoding='utf8')


def check_rules(db):
    rules = db.execute('SELECT policy,contract_rules FROM genesis WHERE singleton=1').fetchone()
    if not rules:
        raise ValueError('missing genesis')
    if tuple(rules) != (INCOME_POLICY, CONTRACT_RULES):
        raise ValueError('unsupported guild rules; use matching code')


def connect(directory: Path, *, readonly=False):
    return connect_file(directory / DB_NAME, readonly=readonly)


@contextmanager
def connect_file(path: Path, *, readonly):
    mode = 'ro' if readonly else 'rw'
    uri = path.resolve().as_uri() + '?mode=' + mode
    with closing(sqlite3.connect(uri, uri=True, isolation_level=None)) as db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('PRAGMA synchronous=FULL')
        actual = db.execute('PRAGMA user_version').fetchone()[0]
        if actual != SCHEMA_VERSION:
            raise ValueError(f'unsupported schema v{actual}; expected v{SCHEMA_VERSION}; use matching code')
        check_rules(db)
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
    def __init__(self, code, hint, status=400):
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
                           VALUES (?,?,?,?,?,?)''', (event, TRANSFER.index(kind), ref, source, destination, amount))
    return cursor.lastrowid


def escrow_balance(db, actor):
    return db.execute(_ESCROW_SQL, (actor,)).fetchone()[0]


def budget_balance(db):
    sql = f'''SELECT coalesce(sum(({_BALANCE.format(account='a.id')})),0)
              FROM accounts a WHERE a.owner IS NULL AND a.kind=6 '''
    return db.execute(sql).fetchone()[0]


def wallet(db, actor):
    return {'available_g': balance(db, actor), 'escrow_g': escrow_balance(db, actor)}
