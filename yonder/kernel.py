"""One authenticated snapshot or one atomic event, independent of business actions."""

from dataclasses import dataclass
import json
import sqlite3

from . import mailbox, originals
from .codes import ACTION
from .common import encode, epoch_ms
from .outages import project
from .parameters import page_size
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
    funds: dict | None = None

    def page(self, db, sql, params, *, cursor='seq', limit=None):
        if limit is None:
            limit = page_size(self.data)
        rows = [dict(row) for row in db.execute(sql, (*params, limit + 1))]
        more = rows[limit - 1][cursor] if len(rows) > limit else None
        return {'items': rows[:limit], 'next_before': more}


def invoke(directory, key_hash, action, data, key, *, clock, connection, on_commit, access, read, op, upload):
    """Data is validated before checkout. Connection owners roll back uncommitted work on exit."""
    fingerprint = access.fingerprint(key_hash)
    with (connection if connection is not None else connect(directory)) as db:
        if op.writing:
            db = Transaction(db, on_commit)
        else:
            mailbox.snapshot(db)
        now = epoch_ms(clock())
        actor, credential, registered = access.authenticate(db, fingerprint, action, data, now)
        guild = dict(db.execute('SELECT * FROM genesis').fetchone())
        call = Call(db, actor, credential, registered, guild, now, action, data, key)
        access.authorize(call)
        origin = dict(node_id=guild['node_id'], guild_id=guild['guild_id'], currency='G',
                      policy=f'income-test-v{INCOME_POLICY}')
        if op.writing:
            return _record(call, origin, access, op, upload)
        if op.check:
            op.check(call)
        projection = read(call)
        if isinstance(projection, originals.Source):
            return projection
        result = origin | projection
        if not op.transient:
            project(db, result, now)
        return result


def _present(call, op, receipt):
    # Live, access-dependent fields never become part of the stored receipt.
    if op.receipt_view:
        op.receipt_view(call, receipt)
    return project(call.db, receipt, receipt['at'])


def _record(call, origin, access, op, upload):
    db, now = call.db, call.now
    if upload is not None:
        request_hash = originals.verified_digest(call.data, op.upload, upload)
        call.data[op.upload] = upload.file
    else:
        request_hash = request_digest(call.data)
    scope = (call.actor, ACTION[call.action], call.key)
    prior = mailbox.receipt(db, scope)
    if prior:
        if prior['request_hash'] != request_hash:
            raise Problem('idempotency_conflict', 'restore original input or use a new key', 409)
        access.check_replay(call)
        return _present(call, op, json.loads(prior['result']))

    access.check_write(call)
    if op.check:
        op.check(call)
    event = uid(db)
    result = op.defer(call, event, origin, request_hash) if op.defer else None
    if result is None:
        obj, receipt = op.handler(call, event)
        result = origin | receipt | {'event_id': event, 'at': now}
        mailbox.record(db, event, scope, request_hash, encode(result).decode(), now, call.credential, obj)
        result = _present(call, op, result)
    db.commit()
    return result
