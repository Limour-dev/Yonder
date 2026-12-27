"""Local wake clock; the caller owns the clock lock."""
from . import policy

CLOCK_VERSION = 3
RESULTS = ('new', 'running', 'checking', 'stopping', 'stopped', 'interrupted', 'timeout', 'ok', 'failed', 'launch_error')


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
