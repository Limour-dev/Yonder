"""One authenticated snapshot or one atomic event, independent of business actions."""

from contextlib import ExitStack
from dataclasses import dataclass
import json
import sqlite3

from . import originals
from .codes import ACTION
from .common import ORIGINAL_WRITES, WRITES, encode, epoch_ms, original_field, wire_ids
from .outages import project
from .store import INCOME_POLICY, Problem, connect, request_digest, uid


@dataclass(frozen=True)
class Call:
    db: sqlite3.Connection
    actor: int
    credential: int
    registered: bool  # Created in this transaction, not a previously active credential.
    guild: dict
    now: int
    action: str
    data: dict
    key: str


def invoke(directory, key_hash, action, data, key, *, clock, connection, access, read, write, transient=False):
    """Data is validated before checkout. Connection owners roll back uncommitted work on exit."""
    fingerprint = access.fingerprint(key_hash)
    writing = action in WRITES and not transient
    with (connection if connection is not None else connect(directory)) as db:
        db.execute('BEGIN IMMEDIATE' if writing else 'BEGIN')
        now = epoch_ms(clock())
        actor, credential, registered = access.authenticate(db, fingerprint, action, data, now)
        guild = dict(db.execute('SELECT * FROM genesis').fetchone())
        call = Call(db, actor, credential, registered, guild, now, action, data, key)
        access.authorize(call)
        origin = dict(node_id=guild['node_id'], guild_id=guild['guild_id'], currency='G',
                      policy=f'income-test-v{INCOME_POLICY}')
        if writing:
            with ExitStack() as stack:
                field = original_field(action)
                if action in ORIGINAL_WRITES and isinstance(data.get(field), dict):
                    manifest = data[field]
                    offset = originals.receive(directory, call, stack, field)
                    if offset is not None:
                        return {'body_offset': offset}
                    request_hash = originals.verified_digest(data, field, manifest)
                else:
                    request_hash = request_digest(data)
                result = _record(call, origin, access, write, request_hash)
        else:
            result = origin | read(call)
            if not transient:
                project(db, result, now)
    return wire_ids(result, action)


def _record(call, origin, access, write, request_hash):
    db, now = call.db, call.now
    scope = (call.actor, ACTION[call.action], call.key)
    prior = db.execute('''SELECT request_hash,result FROM events
                          WHERE actor=? AND action=? AND request_key=?''', scope).fetchone()
    if prior:
        if prior['request_hash'] != request_hash:
            raise Problem('idempotency_conflict', 'restore original input or use a new key', 409)
        access.check_replay(call)
        receipt = json.loads(prior['result'])
        return project(db, receipt, receipt['at'])

    access.check_write(call)
    event = uid(db)
    obj, changes = write(call, event)
    result = origin | changes | {'event_id': event, 'at': now}
    db.execute('INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?)',
               (event, call.actor, call.credential, ACTION[call.action], call.key, request_hash, obj, now,
                encode(result).decode()))
    project(db, result, now)
    db.commit()
    return result
