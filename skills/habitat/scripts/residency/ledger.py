"""Private arrangements and their occurrences, sharing the clock's transaction."""
import json
from typing import NamedTuple

from . import settings


def exists(db):
    return db.execute("SELECT 1 FROM sqlite_schema WHERE name='wishes'").fetchone() is not None


def ensure(db):
    if not exists(db):
        db.execute('''CREATE TABLE wishes(
            id INTEGER PRIMARY KEY, version INTEGER NOT NULL, created INTEGER NOT NULL,
            command TEXT NOT NULL, form TEXT NOT NULL, state TEXT NOT NULL,
            active INTEGER NOT NULL, quiet INTEGER NOT NULL, error TEXT) STRICT''')
        db.execute('''CREATE TABLE moments(
            id INTEGER PRIMARY KEY, wish INTEGER, version INTEGER, at INTEGER NOT NULL,
            answer TEXT NOT NULL, result TEXT NOT NULL, detail TEXT NOT NULL) STRICT''')
        db.execute('CREATE INDEX outcomes ON moments(result, wish)')
        db.execute('CREATE INDEX history ON moments(wish, id)')


def code(number):
    return f'⟬W{number}⟭'


def get(db, ref):
    number = settings.reference_number(ref, 'W')
    row = exists(db) and db.execute('SELECT * FROM wishes WHERE id=?', (number,)).fetchone()
    if not row:
        raise ValueError('家里没有这份安排。')
    return row


def record(db, row, now, result, detail='', answer=None):
    return db.execute('INSERT INTO moments(wish,version,at,answer,result,detail) VALUES(?,?,?,?,?,?)',
                      (row['id'] if row else None, row['version'] if row else None, now,
                       json.dumps(answer or {}), result, detail)).lastrowid


def cancel(db, row, now):
    db.execute("UPDATE moments SET result='已撤回' WHERE wish=? AND result IN ('等待醒来','待实施')", (row['id'],))
    db.execute('UPDATE wishes SET active=0,quiet=0,error=NULL WHERE id=?', (row['id'],))
    record(db, row, now, '已结束', row['command'])


def waiting(db):
    """Unclaimed occurrences can still be withdrawn, even after a one-shot wait ends."""
    if not exists(db):
        return {}
    return dict(db.execute("SELECT DISTINCT wish,result FROM moments WHERE result IN ('等待醒来','待实施')"))


def check_target(db, target):
    ref, version = target
    row = get(db, ref)
    if row['version'] != version or not row['active'] and row['id'] not in waiting(db):
        raise ValueError('安排已经改变或结束，请回到原件。')
    return row


class Outlook(NamedTuple):
    quiet: int = 0
    pending: tuple = ()
    first: int | None = None


def quiet_until(db, plan):
    until = plan.get('quiet_until', 0)
    if not exists(db):
        return until
    quiet = db.execute('SELECT max(quiet) FROM wishes WHERE active').fetchone()[0]
    return max(until, quiet or 0)


def outlook(db, plan):
    quiet = quiet_until(db, plan)
    if not exists(db):
        return Outlook(quiet)
    pending = list(db.execute("SELECT id,wish,at FROM moments WHERE result='等待醒来' ORDER BY id"))
    return Outlook(quiet, tuple((i, w) for i, w, _ in pending), min((r['at'] for r in pending), default=None))


def claim(db, pending):
    db.executemany("UPDATE moments SET result='已占用唤醒机会' WHERE id=?", [(i,) for i, _ in pending])


def finish(db, pending, result):
    db.executemany('UPDATE moments SET result=? WHERE id=?', [('唤醒 · ' + result, i) for i, _ in pending])
