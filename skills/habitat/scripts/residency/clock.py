"""Local clock and appointment storage; the caller owns the clock lock."""
import hashlib
import os
import stat

from . import policy
from .settings import config, private

CLOCK_VERSION = 3
RESULTS = ('new', 'running', 'checking', 'stopping', 'stopped', 'interrupted', 'timeout', 'ok', 'failed', 'launch_error')


def request_header(token):
    return hashlib.sha256(token.encode()).digest() + b'\n'


def change_request(root, db, seconds):
    import fcntl
    token = os.getenv('HABITAT_SESSION')
    if not token:
        raise ValueError('requires the current resident session')
    raw = seconds.encode() if seconds is not None else b''
    if seconds is not None and not policy.valid_delay(raw, config(root)):
        raise ValueError('expected integer seconds: minimum <= seconds < interval')
    # Work on the opened inode only: a delayed command cannot replace a later round's file.
    path = root / 'wake-after'
    private(path)
    with open(path, 'r+b', opener=lambda p, flags: os.open(p, flags | os.O_NOFOLLOW | os.O_NONBLOCK)) as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        header = request_header(token)
        row = state(db)
        if row['paused'] or row['result'] != 'running' or f.read(len(header)) != header:
            raise ValueError('not the active resident session')
        f.truncate(len(header))
        f.write(raw)


def appointment(path, cfg, token):
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            return None
        with open(path, 'rb', opener=lambda p, flags: os.open(p, flags | os.O_NOFOLLOW | os.O_NONBLOCK)) as f:
            header = request_header(token)
            if f.read(len(header)) != header:
                return None
            raw = f.read(6)
    except OSError:
        return None
    return int(raw) if policy.valid_delay(raw, cfg) else None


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
