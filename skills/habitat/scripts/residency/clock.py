"""Local wake clock; the caller owns the clock lock."""
from contextlib import contextmanager
import os

from . import policy

CLOCK_VERSION = 3
RESULTS = ('new', 'running', 'checking', 'stopping', 'stopped', 'interrupted', 'timeout', 'ok', 'failed', 'launch_error')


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
    row['result'] = RESULTS[row['result']]
    return row


def pending_reasons(db, reasons, repeat_after, now):
    keyed = policy.reminder_keys(reasons, repeat_after)
    expires = {}
    for digest in keyed:
        row = db.execute('SELECT expires FROM reminders WHERE digest=?', (digest,)).fetchone()
        if row:
            expires[digest] = row[0]
    return policy.pending_reasons(reasons, keyed, expires, now)
