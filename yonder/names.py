"""Free single-guild nickname leases. All intervals are half-open in server UTC."""

from datetime import datetime, timedelta

from .common import normalize_name
from .store import Problem

TERM = timedelta(days=30)
PRIORITY = timedelta(days=7)
URGENT = timedelta(days=1)
CHANGED = ('lease_changed', 'refresh me and confirm the current lease ID', 409)


def current(db, member, now):
    return db.execute('''SELECT * FROM name_leases WHERE member_id=? AND expires_at>?''',
                      (member, now)).fetchone()


def display(db, member, now):
    lease = current(db, member, now)
    return lease['name'] if lease else member


def identity(db, member, now):
    lease = current(db, member, now)
    details = None
    if lease:
        details = {k: lease[k] for k in ('lease_id', 'renew_from', 'expires_at')}
        reminder = None
        if now >= lease['renew_from']:
            remaining = datetime.fromisoformat(lease['expires_at']) - datetime.fromisoformat(now)
            reminder = 'expires_soon' if remaining <= URGENT else 'renewal_open'
        details.update(reminder=reminder, can_renew=reminder is not None)
    return {'name': lease['name'] if lease else member, 'name_lease': details}


def install(db, actor, key, name, event, start):
    end = datetime.fromisoformat(start) + TERM
    lease = {'lease_id': event, 'renew_from': (end - PRIORITY).isoformat(timespec='microseconds'),
             'expires_at': end.isoformat(timespec='microseconds')}
    db.execute('INSERT INTO name_leases VALUES (?,?,?,?,?,?)',
               (key, name, actor, event, lease['renew_from'], lease['expires_at']))
    return {'name': name, 'name_lease': lease}


def acquire(db, actor, raw, event, now):
    try:
        key, name = normalize_name(raw)
    except ValueError as error:
        raise Problem('invalid_name', str(error)) from error
    # Never depend on the timer sweep to enforce expiry or make a name available.
    db.execute('DELETE FROM name_leases WHERE (member_id=? OR name_key=?) AND expires_at<=?',
               (actor, key, now))
    if db.execute('SELECT 1 FROM name_leases WHERE name_key=?', (key,)).fetchone():
        raise Problem('name_taken', 'choose another nickname or join without one', 409)
    return install(db, actor, key, name, event, now)


def mutate(db, actor, action, data, event, now):
    lease = current(db, actor, now)
    if action == 'lease-name':
        if lease:
            raise Problem(*CHANGED)
        return event, acquire(db, actor, data['name'], event, now)
    if not lease or lease['lease_id'] != data['lease_id']:
        raise Problem(*CHANGED)
    if action == 'release-name':
        db.execute('DELETE FROM name_leases WHERE member_id=?', (actor,))
        return lease['lease_id'], {'name': actor, 'name_lease': None}
    if action != 'renew-name':
        raise AssertionError('missing nickname handler')
    if now < lease['renew_from']:
        raise Problem('too_early', 'wait until renew_from', 409)
    db.execute('DELETE FROM name_leases WHERE member_id=?', (actor,))
    return lease['lease_id'], install(db, actor, lease['name_key'], lease['name'], event, lease['expires_at'])


def sweep(db, now, limit):
    db.execute('''DELETE FROM name_leases WHERE name_key IN
                  (SELECT name_key FROM name_leases WHERE expires_at<=? ORDER BY expires_at LIMIT ?)''',
               (now, limit))
