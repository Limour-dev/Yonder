"""One authenticated snapshot or one atomic event, independent of business actions."""

from dataclasses import dataclass
import json
import sqlite3

from . import mailbox, originals, references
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


def invoke(directory, key_hash, action, data, key, *, clock, connection, on_commit, access, read, op, defer):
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
        if '\0' in data.get('keyword', ''):
            # Reject malformed frames even on an empty page. Never resolve a query target.
            references.search_pattern(data['keyword'])
        origin = dict(node_id=guild['node_id'], guild_id=guild['guild_id'], currency='G',
                      policy=f'income-test-v{INCOME_POLICY}')
        if op.writing:
            upload = data.get(op.upload)
            if isinstance(upload, originals.Upload):
                request_hash = originals.verified_digest(data, op.upload, upload)
            else:
                request_hash = request_digest(data)
            result = _record(call, origin, access, op.handler, request_hash, op.receipt_view, defer)
        else:
            projection = read(call)
            if isinstance(projection, originals.Source):
                return projection
            result = origin | projection
            if not op.transient:
                project(db, result, now)
    return result


def _record(call, origin, access, write, request_hash, receipt_view, defer):
    db, now = call.db, call.now
    scope = (call.actor, ACTION[call.action], call.key)
    prior = mailbox.receipt(db, scope)
    if prior:
        if prior['request_hash'] != request_hash:
            raise Problem('idempotency_conflict', 'restore original input or use a new key', 409)
        access.check_replay(call)
        receipt = json.loads(prior['result'])
        if receipt_view:
            receipt_view(call, receipt)
        return project(db, receipt, receipt['at'])

    access.check_write(call)
    if 'mail_epoch' in call.data and call.data['mail_epoch'] != mailbox.epoch(db, call.actor):
        raise Problem('receipt_lost', 'delivery uncertain; check with the recipient before sending again', 409, recovery='denied')
    event = uid(db)
    if call.action == 'send' and (queued := defer(call, event, origin, request_hash)):
        return queued
    if call.action not in ('send', 'send-space') and 'body' in call.data:
        references.check(call, call.data['body'])
    for field in ('statement', 'template'):
        if field in call.data:
            references.check(call, call.data[field])
    for blank in call.data.get('fields', ()):
        references.check(call, blank['value'])
    obj, receipt = write(call, event)
    result = origin | receipt | {'event_id': event, 'at': now}
    mailbox.record(db, event, scope, request_hash, encode(result).decode(), now, call.credential, obj)
    # Live, access-dependent display fields never become part of the durable receipt.
    if receipt_view:
        receipt_view(call, result)
    project(db, result, now)
    db.commit()
    return result
