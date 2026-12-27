"""Local wake clock; the caller owns the clock lock."""
from contextlib import contextmanager
import os
from enum import IntEnum

from . import policy


class Result(IntEnum):
    new = 0
    running = 1
    checking = 2
    stopping = 3
    stopped = 4
    interrupted = 5
    timeout = 6
    ok = 7
    failed = 8
    launch_error = 9


def installed(db):
    return bool(db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='clock'").fetchone())


def install(db, due):
    db.execute('''CREATE TABLE clock (
        paused INTEGER NOT NULL CHECK (paused IN (0,1)), day INTEGER NOT NULL, used INTEGER NOT NULL,
        started INTEGER NOT NULL, due INTEGER NOT NULL,
        result INTEGER NOT NULL CHECK (result BETWEEN 0 AND 9), exit_code INTEGER,
        early INTEGER NOT NULL CHECK (early IN (0,1))
    ) STRICT''')
    db.execute('CREATE TABLE reminders (digest BLOB PRIMARY KEY, expires INTEGER NOT NULL) STRICT, WITHOUT ROWID')
    db.execute('CREATE INDEX reminders_expiry ON reminders(expires)')
    db.execute('''CREATE TABLE listener (
        id INTEGER PRIMARY KEY CHECK(id=1), generation INTEGER NOT NULL, positions TEXT NOT NULL
    ) STRICT''')
    db.execute("INSERT INTO listener VALUES (1,0,'{}')")
    db.execute('INSERT INTO clock VALUES (1, 0, 0, 0, ?, ?, NULL, 0)', (due, Result.new))


def reschedule(db, now, interval, *, reset=False):
    if installed(db):
        due = now + interval
        if reset:
            started = state(db)['started']
            due = started + interval if started else now
        db.execute('UPDATE clock SET due=?, early=0', (due,))


def pause(db):
    with db:
        db.execute('UPDATE clock SET paused=1')
        db.execute('UPDATE clock SET result=? WHERE result IN (?,?)', (Result.stopping, Result.running, Result.checking))
        db.execute('UPDATE listener SET generation=generation+1')


def resume(db):
    with db:
        db.execute('UPDATE clock SET paused=0')


def recover(db):
    with db:
        db.execute('UPDATE clock SET result=?, paused=1 WHERE result IN (?,?,?)',
                   (Result.interrupted, Result.running, Result.checking, Result.stopping))


def reset_events(db):
    with db:
        db.execute('BEGIN IMMEDIATE')
        if not state(db)['paused']:
            raise ValueError('pause before reset-events')
        db.execute("UPDATE listener SET generation=generation+1, positions='{}'")


def begin_check(db):
    with db:
        return db.execute('UPDATE clock SET result=? WHERE paused=0', (Result.checking,)).rowcount


def end_check(db, previous):
    with db:
        db.execute('BEGIN IMMEDIATE')
        completed = state(db)['result'] == 'checking'
        db.execute('UPDATE clock SET result=?', (Result[previous],))
        return completed


def claim(db, charge):
    # Caller holds BEGIN IMMEDIATE across the charge, one-shot choices and listener cursor.
    return db.execute('''UPDATE clock SET day=?, used=?, started=?, due=?,
                         result=?, exit_code=NULL, early=0 WHERE paused=0''', (*charge, Result.running)).rowcount


def finish(db, result, code, reminders, expires, now):
    if state(db)['result'] != 'running':
        # A pause won the race with a clean exit. Keep the charge and due time.
        db.execute('UPDATE clock SET result=?', (Result.stopped,))
        return 'stopped'
    db.execute('UPDATE clock SET result=?, exit_code=?', (Result[result], code))
    if result == 'ok' and reminders:
        db.execute('DELETE FROM reminders WHERE expires<=?', (now,))
        db.executemany('INSERT OR REPLACE INTO reminders VALUES (?, ?)', ((key, expires) for key in reminders))
    return result


@contextmanager
def lock(root, name='clock.lock'):
    import fcntl
    flags = os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(root / name, flags, 0o600), 'w') as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True


def state(db):
    row = dict(db.execute('SELECT * FROM clock').fetchone())
    row['result'] = Result(row['result']).name
    return row


def pending_reasons(db, reasons, repeat_after, now):
    keyed = policy.reminder_keys(reasons, repeat_after)
    expires = {}
    for digest in keyed:
        row = db.execute('SELECT expires FROM reminders WHERE digest=?', (digest,)).fetchone()
        if row:
            expires[digest] = row[0]
    return policy.pending_reasons(reasons, keyed, expires, now)
