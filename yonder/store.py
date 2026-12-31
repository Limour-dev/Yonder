"""Single-node persistence. All business writes use the same SQLite writer lock."""

from contextlib import closing, contextmanager
from time import time_ns
from hashlib import sha256
from pathlib import Path
import os
import sqlite3

from .codes import ACTION, TRANSFER_CODE
from .common import encode
from .schema import expected_schema_hash, schema_hash

DB_NAME = 'guild.sqlite3'
MAX_G = 10**15  # technical bound, also exact in JSON consumers using binary64
DAILY_G, UNCLAIMED_CAP_G = 10, 300
INITIAL_FUND_G = 100
INCOME_POLICY = 2
CONTRACT_RULES = 1


ISSUANCE, PUBLIC_FUND, PUBLIC_ROOM, CONSUMED = 1, 2, 3, 4
HALL = 5
CREATE_G, INVITE_DAYS = 1, 3


def invite_fee(daily_g):
    return daily_g * INVITE_DAYS


def transfer_limit(kind):
    # The derived admission fee is one posting, even at the maximum daily rate.
    return invite_fee(MAX_G) if kind == 'invite' else MAX_G


def uid(db):
    """Allocate under the writer lock; failed writes roll the counter back too."""
    return db.execute('UPDATE world SET high_water=high_water+1 RETURNING high_water').fetchone()[0]


def birth(db, ref, kind, event):
    db.execute('INSERT INTO entities VALUES (?,?,?)', (ref, kind, event))


def register(db, key_hash, now):
    actor, credential = uid(db), uid(db)
    birth(db, actor, 'U', actor)
    birth(db, credential, 'K', actor)
    db.execute('INSERT INTO identities(id) VALUES (?)', (actor,))
    db.execute('INSERT INTO credentials VALUES (?,?,?,0,?,NULL)', (credential, actor, key_hash, now))
    db.execute("INSERT INTO events(id,action,object_id,created_at,result) VALUES (?,?,?,?,'{}')",
               (actor, ACTION['create-subject'], actor, now))
    return actor, credential


def object_mark(node, guild, obj):
    # Lowercase z keeps a birth mark distinct from every freely chosen Z.
    return f'z:{node:016x}:{guild:016x}:{obj:016x}'


def request_digest(data):
    return sha256(encode(data)).digest()


def utc_now():
    return time_ns() // 1_000_000


def check_database(db):
    if ([row[0] for row in db.execute('PRAGMA integrity_check')] != ['ok'] or
            db.execute('PRAGMA foreign_key_check').fetchone()):
        raise ValueError('database check failed; do not serve this directory')


def check_rules(db):
    rules = db.execute('SELECT policy,contract_rules FROM world WHERE singleton=1').fetchone()
    if not rules:
        raise ValueError('missing world')
    if tuple(rules) != (INCOME_POLICY, CONTRACT_RULES):
        raise ValueError('unsupported guild rules; use matching code')


# A description edition is private to its author unless current or explicitly archived.
ARCHIVED = "coalesce(e.result->>'keep_public',0)"
VISIBLE_DESCRIPTION = f'''FROM description_changes c JOIN events e ON e.id=c.event_id
    LEFT JOIN descriptions d ON d.bio_id=c.event_id
    WHERE (e.actor={{actor}} OR d.bio_id IS NOT NULL OR {ARCHIVED})'''

# The same gate for exact reads, original lifetimes, mentions and relational evidence.
READABLE_RESPONSE = ''' FROM response_readers p JOIN responses b USING(message_id)
    WHERE p.reader={actor} AND (b.member_id=p.reader OR p.respond_until<={now})'''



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
        db.schema_hash = schema_hash(db)
        expected = expected_schema_hash()
        if db.schema_hash != expected:
            raise ValueError(f'unsupported schema {db.schema_hash}; expected {expected}; use matching code')
        check_rules(db)
        # REPLACE must run immutable records' DELETE guards too.
        db.execute('PRAGMA recursive_triggers=ON')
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
    def __init__(self, code, hint, status=400, *, recovery=None):
        self.recovery = recovery
        super().__init__(code)
        self.code, self.hint, self.status = code, hint, status


# Each transfer fits in SQLite, but neither lifetime issuance nor accumulated
# wealth has a ceiling. Stream the two indexed ranges into Python integers.
_DELTAS = '''SELECT -amount_g FROM transfers WHERE source=?1
             UNION ALL SELECT amount_g FROM transfers WHERE destination=?1'''


def balance(db, account):
    return sum(delta for delta, in db.execute(_DELTAS, (account,)))


def transfer(db, event, kind, ref, source, destination, amount):
    limit = transfer_limit(kind)
    if type(amount) is not int or not 0 < amount <= limit:
        raise Problem('invalid_amount', f'use 1 to {limit} whole G per transfer')
    if source != ISSUANCE and amount > balance(db, source):
        raise Problem('insufficient_funds', 'check wallet and contract amounts', 409)
    cursor = db.execute('''INSERT INTO transfers(event_id,kind,reference,source,destination,amount_g)
                           VALUES (?,?,?,?,?,?)''', (event, TRANSFER_CODE[kind], ref, source, destination, amount))
    return cursor.lastrowid


def escrow_balance(db, actor):
    accounts = db.execute('SELECT id FROM accounts WHERE owner=? AND kind=8', (actor,))
    return sum(balance(db, account) for account, in accounts)


def wallet(db, actor):
    return {'available_g': balance(db, actor), 'escrow_g': escrow_balance(db, actor)}
