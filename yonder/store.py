"""Single-node persistence. All business writes use the same SQLite writer lock."""

from contextlib import closing, contextmanager
from time import time_ns
from hashlib import sha256
from pathlib import Path
import os
import sqlite3
from tempfile import TemporaryDirectory
import secrets

from .codes import TRANSFER
from .common import encode, epoch_ms
from .secret_files import invite_file, private_file

DB_NAME = 'guild.sqlite3'
MAX_G = 10**15  # technical bound, also exact in JSON consumers using binary64
DAILY_G, UNCLAIMED_CAP_G, ASSET_LIMIT_G, GIFT_THRESHOLD_G = 10, 300, 3000, 5000  # trial defaults
SCHEMA_VERSION = 89  # Storage layout, independent of policy and contract revisions.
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


def initialize(directory: Path, grant_g: int, clock=utc_now, *, public_fund_g=0,
               daily_g=DAILY_G, unclaimed_cap_g=UNCLAIMED_CAP_G,
               asset_limit_g=ASSET_LIMIT_G, gift_threshold_g=GIFT_THRESHOLD_G):
    amounts = (grant_g, daily_g, unclaimed_cap_g, asset_limit_g, gift_threshold_g)
    if any(type(n) is not int or not 0 < n <= MAX_G for n in amounts):
        raise ValueError(f'grant and policy amounts must be integers between 1 and {MAX_G}')
    if type(public_fund_g) is not int or not 0 <= public_fund_g <= MAX_G - grant_g:
        raise ValueError('public fund must be whole nonnegative G and leave room for the founding grant')
    if gift_threshold_g <= asset_limit_g:
        raise ValueError('gift threshold must exceed UBI asset limit')
    directory.mkdir(mode=0o700)
    bootstrap = invite_file(directory / 'root.invite', create=True)
    path = directory / DB_NAME
    private_file(path).close()
    with closing(sqlite3.connect(path, isolation_level=None)) as db:
        db.execute('PRAGMA journal_mode=WAL')
        db.execute('PRAGMA foreign_keys=ON')
        schema = Path(__file__).with_name('schema.sql').read_text(encoding='utf8')
        db.executescript('BEGIN IMMEDIATE;\n' + schema)
        db.execute(f'PRAGMA user_version={SCHEMA_VERSION}')
        install_guards(db)
        now = epoch_ms(clock())
        db.execute("INSERT INTO genesis VALUES (1,?,?,0,?,?,?,?,?,?,?,?,?)",
                   (secrets.randbelow(2**63 - 1) + 1, secrets.randbelow(2**63 - 1) + 1,
                    INCOME_POLICY, CONTRACT_RULES, public_fund_g, *amounts, now))
        db.execute('INSERT INTO invites VALUES (?,?,NULL,?)', (uid(db), sha256(bootstrap.encode()).digest(), now // 1000))
        db.execute("INSERT INTO accounts VALUES (?,4,NULL)", (ISSUANCE,))
        db.execute("INSERT INTO accounts VALUES (?,5,NULL)", (PUBLIC_FUND,))
        if public_fund_g:
            seed = uid(db)
            db.execute('''INSERT INTO events(id,action,object_id,created_at,result)
                          VALUES (?,0,?,?,?)''',
                       (seed, PUBLIC_FUND, now, encode({'amount_g': public_fund_g}).decode()))
            transfer(db, seed, 'seed_fund', PUBLIC_FUND, ISSUANCE, PUBLIC_FUND, public_fund_g)
        check_database(db)
        db.commit()
        node, guild = db.execute('SELECT node_id,guild_id FROM genesis').fetchone()
    from . import ownership
    ownership.initialize(directory, f'{node:016x}', f'{guild:016x}')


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


def connect(directory: Path, *, readonly=False):
    return _connect(directory / DB_NAME, readonly=readonly)


@contextmanager
def _connect(path: Path, *, readonly):
    mode = 'ro' if readonly else 'rw'
    uri = path.resolve().as_uri() + '?mode=' + mode
    with closing(sqlite3.connect(uri, uri=True, isolation_level=None)) as db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('PRAGMA synchronous=FULL')
        actual = db.execute('PRAGMA user_version').fetchone()[0]
        if actual != SCHEMA_VERSION:
            raise ValueError(f'unsupported schema v{actual}; expected v{SCHEMA_VERSION}; use matching code')
        rules = db.execute('SELECT policy,contract_rules FROM genesis WHERE singleton=1').fetchone()
        if not rules:
            raise ValueError('missing genesis')
        if tuple(rules) != (INCOME_POLICY, CONTRACT_RULES):
            raise ValueError('unsupported guild rules; use matching code')
        yield db  # close also rolls back any failed/uncommitted transaction


def check_snapshot(db):
    """Check structure and money on the caller's read snapshot, without exposing raw records."""
    from . import audit  # the auditor also observes store projections

    check_database(db)
    try:
        return audit.verify(db)
    except audit.AuditError as err:
        raise ValueError(f'ledger audit failed: {err}') from None
    except Exception:
        # SQLite decoding errors and projection exceptions may contain private data.
        raise ValueError('ledger audit could not complete') from None


def sync_directory(directory):
    if os.name == 'posix':
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def audit_file(path):
    with _connect(path, readonly=True) as snapshot:
        snapshot.execute('BEGIN')
        check_snapshot(snapshot)


@contextmanager
def audited_copy(directory, parent):
    # Neither inspect nor serve should recognize an abandoned staging file.
    with TemporaryDirectory(dir=parent, prefix='.yonder-backup-') as staging:
        path = Path(staging) / 'pending.sqlite3'
        with connect(directory, readonly=True) as db:
            private_file(path).close()
            with closing(sqlite3.connect(path)) as snapshot:
                db.backup(snapshot)
        # Audit the completed file, not the live database, which may already be newer.
        audit_file(path)
        yield path


def publish_copy(path, target, name=DB_NAME):
    """Move an already synced file to a fresh directory on the same filesystem."""
    # Reserve the name exclusively even if another backup raced the copy.
    # Renaming a directory directly could replace an existing empty one.
    target.mkdir(mode=0o700)
    try:
        path.rename(target / name)
    except OSError:
        target.rmdir()
        raise
    sync_directory(target)
    sync_directory(target.parent)


def backup(directory: Path, target: Path):
    if target.exists() or target.is_symlink():
        raise FileExistsError(f'backup target already exists: {target}')
    with audited_copy(directory, target.parent) as path:
        with path.open('rb+') as f:
            os.fsync(f.fileno())
        publish_copy(path, target)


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
