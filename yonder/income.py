"""Only joining and claiming affect the unclaimed reservoir. Never round between claims."""
from .common import DAY_MS
from .store import CREATE_G, TIME, Problem, invite_fee, transfer, wallet


def status(db, actor, now):
    policy = dict(db.execute('SELECT daily_g,unclaimed_cap_g,created_at effective_at FROM world').fetchone())
    previous, = db.execute('SELECT joined_at FROM members WHERE id=?', (actor,)).fetchone()
    ceiling = policy['unclaimed_cap_g'] * DAY_MS
    daily = policy['daily_g']
    policy.update(invite_g=invite_fee(daily), create_g=CREATE_G)
    last = db.execute('SELECT at,units FROM accrual WHERE subject=?', (actor,)).fetchone()
    units = 0
    if last:
        previous, units = last[0], int(last[1])
    if now < previous:
        raise Problem('clock_error', 'server time precedes joining or last claim', 409)
    units = min(ceiling, units + (now - previous) * daily)
    whole, remainder = divmod(units, DAY_MS)
    funds = wallet(db, actor)
    owned = funds['available_g'] + funds['escrow_g']
    return dict(policy, as_of=now, available_g=funds['available_g'], owned_g=owned, pending_g=whole,
                pending_remainder=remainder, units_per_g=DAY_MS, total_whole_g=owned + whole,
                stopped_by=['unclaimed_cap'] if units == ceiling else [], reserved_sponsorship_g=funds['escrow_g'])


def mutate(call, event):
    amount = call.data['amount_g']
    info = status(call.db, call.actor, call.now)
    if amount > info['pending_g']:
        raise Problem('ubi_limit', 'refresh ubi and check pending_g', 409)
    transfer(call.db, event, 'ubi', event, TIME, call.actor, amount, actor=call.actor)
    units = (info['pending_g'] - amount) * DAY_MS + info['pending_remainder']
    call.db.execute('''INSERT INTO accrual VALUES (?,?,?) ON CONFLICT(subject)
                       DO UPDATE SET at=excluded.at,units=excluded.units''', (call.actor, call.now, str(units)))
    return call.actor, call.data
