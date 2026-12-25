"""One authenticated snapshot or one atomic event, independent of business actions."""

from dataclasses import dataclass
import json
import sqlite3

from . import mailbox, originals
from .codes import ACTION
from .common import encode, epoch_ms
from .outages import project
from .store import INCOME_POLICY, Problem, connect, request_digest, uid
from .transaction import Transaction


@dataclass(frozen=True)
class Call:
    db: sqlite3.Connection | Transaction
    actor: int
    credential: int
    registered: bool  # Created in this transaction, not a previously active credential.
    guild: dict
    now: int
    action: str
    data: dict
    key: str


def invoke(directory, key_hash, action, data, key, *, clock, connection, on_commit, access, read, write,
           transient, writing, field, receipt_view=None):
    """Data is validated before checkout. Connection owners roll back uncommitted work on exit."""
    fingerprint = access.fingerprint(key_hash)
    with (connection if connection is not None else connect(directory)) as db:
        if writing:
            db = Transaction(db, on_commit)
        else:
            db.execute('BEGIN')
            if db.mailbox:
                # Pin the rollback-journal snapshot before the main WAL snapshot.
                db.execute('SELECT 1 FROM live.receipts LIMIT 1').fetchone()
        now = epoch_ms(clock())
        actor, credential, registered = access.authenticate(db, fingerprint, action, data, now)
        guild = dict(db.execute('SELECT * FROM genesis').fetchone())
        call = Call(db, actor, credential, registered, guild, now, action, data, key)
        access.authorize(call)
        origin = dict(node_id=guild['node_id'], guild_id=guild['guild_id'], currency='G',
                      policy=f'income-test-v{INCOME_POLICY}')
        if writing:
            upload = data.get(field)
            if isinstance(upload, originals.Upload):
                request_hash = originals.verified_digest(data, field, upload)
            else:
                request_hash = request_digest(data)
            result = _record(call, origin, access, write, request_hash, receipt_view)
        else:
            projection = read(call)
            if isinstance(projection, originals.Source):
                return projection
            result = origin | projection
            if not transient:
                project(db, result, now)
    return result


def _record(call, origin, access, write, request_hash, receipt_view):
    db, now = call.db, call.now
    scope = (call.actor, ACTION[call.action], call.key)
    prior = db.execute('''SELECT request_hash,result FROM events
                          WHERE actor=? AND action=? AND request_key=?''', scope).fetchone()
    if not prior and db.mailbox:
        prior = db.execute('''SELECT request_hash,result FROM live.receipts
                              WHERE actor=? AND action=? AND request_key=?''', scope).fetchone()
    if prior:
        if prior['request_hash'] != request_hash:
            raise Problem('idempotency_conflict', 'restore original input or use a new key', 409)
        access.check_replay(call)
        receipt = json.loads(prior['result'])
        if receipt_view:
            receipt_view(call, receipt)
        return project(db, receipt, receipt['at'])

    access.check_write(call)
    event = uid(db)
    obj, receipt = write(call, event)
    result = origin | receipt | {'event_id': event, 'at': now}
    if db.schema == 'live':
        mailbox.record(db, event, scope, request_hash, encode(result), now)
    else:
        db.execute('INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?)',
                   (event, call.actor, call.credential, ACTION[call.action], call.key, request_hash, obj, now,
                    encode(result).decode()))
    # Live, access-dependent display fields never become part of the durable receipt.
    if receipt_view:
        receipt_view(call, result)
    project(db, result, now)
    db.commit()
    return result
