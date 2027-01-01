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
INCOME_POLICY = 2
CONTRACT_RULES = 1


TIME, USED = 'TIME', 'USED'


def public_stream(db):
    # Guild shorthand selects an ordinary, still-open edition. Never follow a
    # changed audience or substitute another resident's box for the guild's.
    row = db.execute('''SELECT i.audience_id FROM inlets i JOIN audiences a ON a.id=i.audience_id
                        WHERE i.owner_u=(SELECT host_u FROM world) AND i.sender_policy='resident'
                        AND a.history_policy='public' AND NOT EXISTS
                        (SELECT 1 FROM inlets n WHERE n.id=i.id AND n.version>i.version)
                        ORDER BY i.id LIMIT 1''').fetchone()
    return row[0] if row else 0


def destination_at(db, event):
    """Resolve an implicit destination at the original act, even after revocation."""
    return db.execute('''SELECT min(resource) FROM grants JOIN spaces ON space_id=resource
        WHERE subject=resource AND permission='invite' AND interior_of=(SELECT host_u FROM world)
        AND granted_event<?1 AND (revoked_event IS NULL OR revoked_event>?1)''', (event,)).fetchone()[0]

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
ARCHIVED = 'c.archived'
VISIBLE_DESCRIPTION = f'''FROM selection_history c JOIN events e ON e.id=c.event_id
    LEFT JOIN current_selection d ON d.bio_id=c.event_id
    WHERE (e.actor={{actor}} OR d.bio_id IS NOT NULL OR {ARCHIVED})'''

# The same gate for exact reads, original lifetimes, mentions and relational evidence.
READABLE_RESPONSE = ''' FROM response_readers p JOIN answers_given b USING(message_id)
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
        install_arithmetic(db)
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


def install_arithmetic(db):
    db.create_function('add_g', 2, lambda n, delta: str(int(n) + delta), deterministic=True)


def balance(db, entity):
    row = db.execute('SELECT available FROM balances WHERE id=?', (entity,)).fetchone()
    return int(row[0]) if row else 0


def transfer(db, event, kind, ref, source, destination, amount, *, actor):
    """Internal posting, never a resident command. Authority is checked before custody changes."""
    limit = transfer_limit(kind)
    if type(amount) is not int or not 0 < amount <= limit:
        raise Problem('invalid_amount', f'use 1 to {limit} whole G per transfer')
    if source == destination:
        raise Problem('invalid_fields', 'choose a different destination')
    if source != TIME and amount > balance(db, source):
        raise Problem('insufficient_funds', 'check available G at the source', 409)

    def endpoint(entity):
        if entity in (TIME, USED):
            return entity, None
        if kind == 'reserve' and entity == event:  # birth event is appended last
            return 'V', entity
        row = db.execute('SELECT kind FROM entities WHERE id=?', (entity,)).fetchone()
        if not row or row[0] not in ('U', 'O', 'V'):
            raise Problem(*FORBIDDEN)
        return row[0], entity

    db.execute('''INSERT INTO transfers(event_id,actor_u,kind,reference,source_kind,source,
                  destination_kind,destination,amount_g) VALUES (?,?,?,?,?,?,?,?,?)''',
               (event, actor, TRANSFER_CODE[kind], ref, *endpoint(source), *endpoint(destination), amount))


def escrow_balance(db, origin):
    return sum(n for n, in db.execute('SELECT amount_g FROM commitments WHERE origin=?', (origin,)))


def wallet(db, actor):
    return {'available_g': balance(db, actor), 'escrow_g': escrow_balance(db, actor)}
