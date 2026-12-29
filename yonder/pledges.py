"""One finite guarantee: reserve voluntary surplus for an explicitly approved delivery."""
from . import income, promises
from .codes import ACTION
from .common import deadline_after, encode
from .notices import CHANGED, MISSING
from .outages import tick
from .store import FORBIDDEN, Problem, transfer, uid


def reserve(call, event):
    db, data, actor = call.db, call.data, call.actor
    promises.check_signature(call)
    work = promises.visible(call, data['work_id'])
    if work['space_id'] or work['action'] != ACTION['make-promise'] or work['closing'] == ACTION['withdraw-promise']:
        raise Problem(*CHANGED)
    if work['issuer'] != data['recipient_id'] or actor == work['issuer']:
        raise Problem('invalid_fields', 'name the other resident who signed the work promise')
    for reviewer in data['reviewer_ids']:
        if not db.execute('SELECT 1 FROM members WHERE id=?', (reviewer,)).fetchone():
            raise Problem(*MISSING)
    amount = data['amount_g']
    income.check_surplus(db, actor, amount, call.now)
    deadline = deadline_after(tick(db, call.now), data['duration_seconds'])
    promises.sign(call, event, data['work_id'])
    db.execute('INSERT INTO accounts VALUES (?,8,?)', (event, actor))
    transfer(db, event, 'reserve', event, actor, event, amount)
    db.execute('INSERT INTO reservations VALUES (?,?,?,?,?)', (event, data['work_id'], amount, deadline, call.now))
    db.executemany('INSERT INTO reviewers VALUES (?,?,NULL)', ((event, member) for member in data['reviewer_ids']))
    result = {k: data[k] for k in ('work_id', 'amount_g', 'recipient_id', 'reviewer_ids', 'duration_seconds')}
    return event, result | dict(promise_id=event, deadline_at=deadline)


def settle(db, ref, event, kind, destination, amount):
    transfer(db, event, kind, ref, ref, destination, amount)
    db.execute('DELETE FROM reservations WHERE promise_id=?', (ref,))
    db.execute('UPDATE promises SET completion_id=? WHERE promise_id=?', (event, ref))


def mutate(call, event):
    if call.action == 'back-promise':
        return reserve(call, event)
    db, data = call.db, call.data
    at = tick(db, call.now)
    paid = []
    for ref in data['promise_ids']:
        row = db.execute('''SELECT r.*,w.issuer,w.completion_id,w.delivery_bytes,e.created_at delivered_at
                         FROM reservations r JOIN promises w ON w.promise_id=r.work_id
                         LEFT JOIN events e ON e.id=w.completion_id WHERE r.promise_id=?''', (ref,)).fetchone()
        if (not row or row['delivery_bytes'] is None or row['completion_id'] != data['delivery_id'] or
                at >= row['deadline_at'] or call.now < max(row['last_at'], row['delivered_at'])):
            raise Problem(*CHANGED)
        if not db.execute('''UPDATE reviewers SET confirmation_id=? WHERE promise_id=? AND member_id=?
                             AND confirmation_id IS NULL''', (event, ref, call.actor)).rowcount:
            raise Problem(*FORBIDDEN)
        if db.execute('SELECT 1 FROM reviewers WHERE promise_id=? AND confirmation_id IS NULL', (ref,)).fetchone():
            db.execute('UPDATE reservations SET last_at=? WHERE promise_id=?', (call.now, ref))
        else:
            settle(db, ref, event, 'honour', row['issuer'], row['amount_g'])
            paid.append(ref)
    return data['delivery_id'], data | dict(paid_ids=paid)


def due(db, at, limit):
    return db.execute('''SELECT promise_id,issuer,amount_g FROM reservations JOIN promises USING(promise_id)
                         WHERE deadline_at<=? ORDER BY deadline_at,promise_id LIMIT ?''', (at, limit)).fetchall()


def expire(db, row, now):
    ref, owner, amount = row
    event = uid(db)
    settle(db, ref, event, 'release', owner, amount)
    db.execute('''INSERT INTO events(id,action,object_id,created_at,result) VALUES (?,?,?,?,?)''',
               (event, ACTION['expire-promise'], ref, now, encode(dict(refund_g=amount)).decode()))
