"""Lock G for an explicitly approved delivery. Return it to its exact origin."""
from . import objects, promises
from .codes import ACTION
from .common import deadline_after, encode
from .outages import tick
from .promises import CHANGED, MISSING
from .store import FORBIDDEN, Problem, transfer, uid


def public_work(call):
    """Delivery does not prevent new backing. Withdrawal does."""
    work = promises.visible(call, call.data['work_id'])
    if (work['space_id'] is not None or work['action'] != ACTION['make-promise']
            or work['closing'] == ACTION['withdraw-promise']):
        raise Problem(*CHANGED)
    if work['issuer'] != call.data['recipient_id'] or work['issuer'] == call.actor:
        raise Problem('invalid_fields', 'name the other resident who signed the work promise')
    return work


def reserve(call, event):
    db, data, actor = call.db, call.data, call.actor
    work = public_work(call)
    for reviewer in data['reviewer_ids']:
        if not db.execute('SELECT 1 FROM members WHERE id=?', (reviewer,)).fetchone():
            raise Problem(*MISSING)
    amount = data['amount_g']
    source = objects.payer(call)
    deadline = deadline_after(tick(db, call.now), data['duration_seconds'])

    promises.sign(call, event, subject=work['promise_id'], space=work['space_id'])
    transfer(db, event, 'reserve', event, source, event, amount, actor=actor)
    db.execute('INSERT INTO commitments VALUES (?,?,?,?,?,?,?)',
               (event, work['promise_id'], amount, deadline, call.now, source, work['issuer']))
    db.executemany('INSERT INTO consents VALUES (?,?,NULL)', ((event, member) for member in data['reviewer_ids']))
    result = {k: data[k] for k in ('work_id', 'amount_g', 'recipient_id', 'reviewer_ids', 'duration_seconds')}
    if source != actor:
        result['source_id'] = source
    return event, result | dict(promise_id=event, deadline_at=deadline)


def settle(db, ref, event, kind, destination, amount, actor):
    transfer(db, event, kind, ref, ref, destination, amount, actor=actor)
    db.execute('DELETE FROM commitments WHERE promise_id=?', (ref,))
    db.execute('UPDATE promises SET completion_id=? WHERE promise_id=?', (event, ref))


def reviewable(call, ref, service_time):
    """The deadline uses service time; delivery and previous approvals use UTC."""
    row = call.db.execute('''SELECT w.issuer recipient, r.amount_g, r.deadline_at, r.last_at, e.created_at delivered_at
                             FROM commitments r JOIN promises w ON w.promise_id=r.work_id
                             JOIN events e ON e.id=w.completion_id
                             WHERE r.promise_id=? AND w.completion_id=? AND w.delivery_bytes IS NOT NULL''',
                          (ref, call.data['delivery_id'])).fetchone()
    if not row or service_time >= row['deadline_at'] or call.now < max(row['last_at'], row['delivered_at']):
        raise Problem(*CHANGED)
    return row


def record_confirmation(call, event, ref):
    """Only a named reviewer with an unused invitation can sign, once per reservation."""
    changed = call.db.execute('''UPDATE consents SET confirmation_id=?
                                 WHERE promise_id=? AND member_id=? AND confirmation_id IS NULL''',
                              (event, ref, call.actor))
    if not changed.rowcount:
        raise Problem(*FORBIDDEN)


def unanimous(db, ref):
    pending = db.execute('SELECT 1 FROM consents WHERE promise_id=? AND confirmation_id IS NULL', (ref,))
    return pending.fetchone() is None


def confirm(call, event):
    db, data = call.db, call.data
    service_time = tick(db, call.now)
    paid = []
    for ref in data['promise_ids']:
        reservation = reviewable(call, ref, service_time)
        record_confirmation(call, event, ref)
        if not unanimous(db, ref):
            db.execute('UPDATE commitments SET last_at=? WHERE promise_id=?', (call.now, ref))
            continue
        settle(db, ref, event, 'honour', reservation['recipient'], reservation['amount_g'], call.actor)
        paid.append(ref)
    return data['delivery_id'], data | dict(paid_ids=paid)


def mutate(call, event):
    if call.action == 'back-promise':
        return reserve(call, event)
    return confirm(call, event)


def due(db, at, limit):
    return db.execute('''SELECT promise_id,origin,amount_g FROM commitments
                         WHERE deadline_at<=? ORDER BY deadline_at,promise_id LIMIT ?''', (at, limit)).fetchall()


def expire(db, row, now):
    ref, owner, amount = row
    event = uid(db)
    settle(db, ref, event, 'release', owner, amount, None)
    db.execute('''INSERT INTO events(id,action,object_id,created_at,result) VALUES (?,?,?,?,?)''',
               (event, ACTION['expire-promise'], ref, now, encode(dict(refund_g=amount)).decode()))
