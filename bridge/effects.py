"""Opt-in receipts for external effects. Never hold a transaction across provider I/O."""
import asyncio
from contextlib import closing
import json
import sqlite3


class OutcomeUnknown(Exception):
    """The operation may already have run. Check the provider; do not resend."""


def claim(path, key):
    try:
        path.touch(mode=0o600, exist_ok=False)
    except FileExistsError:
        pass
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('''CREATE TABLE IF NOT EXISTS effects(
            message_id TEXT, name TEXT, receipt TEXT, PRIMARY KEY(message_id, name))''')
        # A committed NULL is deliberately indistinguishable from a crash after dispatch.
        inserted = db.execute('INSERT INTO effects VALUES(?,?,NULL) ON CONFLICT DO NOTHING', key)
        if inserted.rowcount:
            return True, None
        return False, receipt(db, key)


def receipt(db, key):
    return db.execute('SELECT receipt FROM effects WHERE message_id=? AND name=?', key).fetchone()[0]


def record(path, key, result):
    encoded = json.dumps(result, allow_nan=False, separators=(',', ':'))
    with closing(sqlite3.connect(path)) as db, db:
        # A concurrent reconciliation may have already confirmed the outcome.
        db.execute('UPDATE effects SET receipt=? WHERE message_id=? AND name=? AND receipt IS NULL',
                   (encoded, *key))
        return receipt(db, key)


async def perform(home, message_id, name, execute, reconcile):
    if not isinstance(name, str) or not name.strip():
        raise ValueError('expected a stable operation name')
    path = home / 'effects.sqlite3'
    key = (message_id, name)
    fresh, saved = await asyncio.to_thread(claim, path, key)
    if saved is not None:
        return json.loads(saved)
    action = execute if fresh else reconcile
    if action is None:
        raise OutcomeUnknown(name)
    try:
        result = await action()
        if result is not None:
            return json.loads(await asyncio.to_thread(record, path, key, result))
    except Exception as error:
        raise OutcomeUnknown(name) from error
    raise OutcomeUnknown(name)
