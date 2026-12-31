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
DAILY_G, UNCLAIMED_CAP_G = 10, 300
INITIAL_FUND_G = 100
SCHEMA_VERSION = 139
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
    return db.execute('UPDATE id_sequence SET last_id=last_id+1 RETURNING last_id').fetchone()[0]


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
                  subject_issue_id,subject_promise_id,clause_revision_id,statement_bytes,form_input ON main.promises
                  BEGIN SELECT RAISE(ABORT, 'immutable signature'); END''')
    db.execute('''CREATE TEMP TRIGGER retain_signature BEFORE DELETE ON main.promises
                  BEGIN SELECT RAISE(ABORT, 'immutable signature'); END''')
    actions = ('fulfil-promise', 'send', 'send-space', 'publish-article', 'write-draft', 'make-promise', 'back-promise',
               'post-issue', 'edit-issue', 'open-poll', 'open-space-poll', 'poll-vote',
               'report', 'restrict', 'dismiss-report', 'appeal-restriction', 'lift-restriction')
    immutable = ','.join(str(ACTION[name]) for name in actions)
    for op, ids in (('INSERT', 'NEW.event_id'), ('DELETE', 'OLD.event_id'), ('UPDATE', 'OLD.event_id,NEW.event_id')):
        guard = f'id IN ({ids}) AND (action IN ({immutable}) OR id IN (SELECT event_id FROM description_changes))'
        if op == 'DELETE':
            guard += " AND NOT EXISTS (SELECT 1 FROM original_lives WHERE root_id=events.id AND state='clearing')"
        db.execute(f'''CREATE TEMP TRIGGER immutable_publication_{op} BEFORE {op} ON main.originals
                       WHEN EXISTS (SELECT 1 FROM events WHERE {guard})
                       BEGIN SELECT RAISE(ABORT, 'immutable publication'); END''')
        db.execute(f'''CREATE TEMP TRIGGER immutable_refs_{op} BEFORE {op} ON main.original_references
                       WHEN EXISTS (SELECT 1 FROM events WHERE {guard})
                         OR EXISTS (SELECT 1 FROM promises WHERE promise_id IN ({ids}))
                       BEGIN SELECT RAISE(ABORT, 'immutable publication'); END''')


# A description edition is private to its author unless current or explicitly archived.
ARCHIVED = "coalesce(e.result->>'keep_public',0)"
VISIBLE_DESCRIPTION = f'''FROM description_changes c JOIN events e ON e.id=c.event_id
    LEFT JOIN descriptions d ON d.bio_id=c.event_id
    WHERE (e.actor={{actor}} OR d.bio_id IS NOT NULL OR {ARCHIVED})'''

# A snapshot grants no access by itself. Even after close, a historical cancellation
# keeps every response visible to its author alone (and only with a current seat).
READABLE_RESPONSE = '(b.member_id=p.reader OR (p.cancelled_at IS NULL AND p.closes_at<={now}))'

def space_histories(db):
    # A letter belongs to the roster at sending; a proposal to the roster at opening.
    # Rejoining starts a new history even if the wall clock hasn't advanced.
    # Connection-local views give existing guilds the same relations without a migration.
    for view, table, version in (('discussion', 'space_messages', 'version'),
                                 ('space_proposals', 'polls', 'space_version')):
        db.execute(f'''CREATE TEMP VIEW {view} AS
                       SELECT s.membership_id,s.member_id AS reader,item.* FROM main.{table} item
                       JOIN main.space_members s USING(space_id) WHERE item.{version}>=s.joined_version''')
    # A ballot remains readable only during the uninterrupted stay that opened it.
    db.execute('''CREATE TEMP VIEW poll_seats AS
                  SELECT v.member_id reader,p.*,e.actor proposer_id,e.created_at opened_at,
                         e.result->>'rule' rule,e.result->>'quorum' quorum,c.cancelled_at
                  FROM poll_voters v JOIN polls p USING(poll_id) JOIN events e ON e.id=p.poll_id
                  LEFT JOIN poll_cancellations c USING(poll_id)
                  WHERE EXISTS (SELECT 1 FROM participants m WHERE m.room_id=p.room_id AND m.member_id=v.member_id)
                     OR EXISTS (SELECT 1 FROM space_proposals WHERE poll_id=p.poll_id AND reader=v.member_id)''')
    db.execute('''CREATE TEMP VIEW poll_responses AS
                  SELECT v.*,e.created_at,e.result->>'choice' choice
                  FROM poll_votes v JOIN events e ON e.id=v.event_id''')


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
    accounts = db.execute('SELECT id FROM accounts WHERE owner=? AND kind!=0', (actor,))
    return sum(balance(db, account) for account, in accounts)


def wallet(db, actor):
    return {'available_g': balance(db, actor), 'escrow_g': escrow_balance(db, actor)}
