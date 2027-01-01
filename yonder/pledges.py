"""Lock G for an explicitly approved delivery. Return it to its exact origin."""
from . import objects, promises, spaces
from .codes import ACTION
from .common import deadline_after, encode
from .outages import tick
from .promises import CHANGED, MISSING
from .store import FORBIDDEN, Problem, transfer, uid


def eligible_work(call):
    work = promises.visible(call, call.data['work_id'])
    # Nominating new readers requires board access, not merely a prior nomination.
    spaces.board(call, work['space_id'])
    if work['action'] != ACTION['make-promise'] or work['closing'] == ACTION['withdraw-promise']:
        raise Problem(*CHANGED)
    if work['issuer'] != call.data['recipient_id'] or work['issuer'] == call.actor:
        raise Problem('invalid_fields', 'name the other resident who signed the work promise')
    return work


def reserve(call, event):
    db, data, actor = call.db, call.data, call.actor
    work = eligible_work(call)
    if data.get('required', 1) > len(data['reviewer_ids']):
        raise Problem('invalid_fields', 'choose a reachable review threshold')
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
    db.executemany('INSERT INTO consents VALUES (?,?)', ((event, member) for member in data['reviewer_ids']))
    result = {k: data[k] for k in ('work_id', 'amount_g', 'recipient_id', 'reviewer_ids', 'duration_seconds', 'required') if k in data}
    if source != actor:
        result['source_id'] = source
    return event, result | dict(promise_id=event, deadline_at=deadline)


def settle(db, ref, event, kind, destination, amount, actor):
    transfer(db, event, kind, ref, ref, destination, amount, actor=actor)
    db.execute('DELETE FROM commitments WHERE promise_id=?', (ref,))
    db.execute('UPDATE promises SET completion_id=? WHERE promise_id=?', (event, ref))


def release_unused(call, work, event):
    # Even a single instalment remains reviewable. Only future submissions cease.
    if call.db.execute('SELECT 1 FROM submissions WHERE promise_id=?', (work,)).fetchone():
        return
    rows = call.db.execute('''SELECT promise_id,origin,amount_g FROM commitments
                              WHERE work_id=? ORDER BY promise_id''', (work,)).fetchall()
    for ref, origin, amount in rows:
        settle(call.db, ref, event, 'release', origin, amount, call.actor)


def reviewable(call, ref, service_time):
    row = call.db.execute('''SELECT r.*,e.created_at delivered_at,
                                coalesce(t.result->>'required',json_array_length(t.result,'$.reviewer_ids')) threshold
                             FROM commitments r JOIN events t ON t.id=r.promise_id
                             JOIN submissions d ON d.promise_id=r.work_id JOIN events e ON e.id=d.delivery_id
                             WHERE r.promise_id=? AND d.delivery_id=?''', (ref, call.data['delivery_id'])).fetchone()
    if not row or service_time >= row['deadline_at'] or call.now < max(row['last_at'], row['delivered_at']):
        raise Problem(*CHANGED)
    return row


def record_confirmation(call, event, ref):
    delivery = call.data['delivery_id']
    changed = call.db.execute('''INSERT INTO approvals SELECT promise_id,member_id,?,? FROM consents
                                 WHERE promise_id=? AND member_id=? ON CONFLICT DO NOTHING''',
                              (delivery, event, ref, call.actor))
    if not changed.rowcount:
        raise Problem(*FORBIDDEN)
    return call.db.execute('SELECT count(*) FROM approvals WHERE promise_id=? AND delivery_id=?',
                           (ref, delivery)).fetchone()[0]


def confirm(call, event):
    db, data = call.db, call.data
    service_time = tick(db, call.now)
    paid = []
    for ref in data['promise_ids']:
        reservation = reviewable(call, ref, service_time)
        if record_confirmation(call, event, ref) < reservation['threshold']:
            db.execute('UPDATE commitments SET last_at=? WHERE promise_id=?', (call.now, ref))
            continue
        settle(db, ref, event, 'honour', reservation['recipient'], reservation['amount_g'], call.actor)
        paid.append(ref)
    return data['delivery_id'], data | dict(paid_ids=paid)


def mutate(call, event):
    if call.action == 'withdraw-promise':
        ref, receipt = promises.mutate(call, event)
        release_unused(call, ref, event)
        return ref, receipt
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
