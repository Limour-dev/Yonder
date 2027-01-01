"""Personal balances, consumption and actual movements."""
import json

from . import income
from .codes import TRANSFER
from .store import USED, MAX_G, Problem, transfer, uid, wallet

def query(call):
    db, actor, data = call.db, call.actor, call.data
    if call.action == 'accusations':
        current = _active(db, actor)
        return dict(restricted=bool(current), round_id=current and current['round_id'],
                    revision_id=current and current['event_id'],
                    **(current['after'] if current else _tally()))
    if call.action == 'my-stance':
        target = data['member_id']
        return dict(member_id=target, my_net_g=_stance(db, target, actor, _active(db, target)))
    if call.action == 'ubi':
        return income.status(db, actor, call.now)
    if call.action == 'wallet':
        return wallet(db, actor)
    # Personal history includes spending decisions on objects, not their prior holders' history.
    sql = '''SELECT t.*,e.created_at,
                t.amount_g*((t.destination IS ?1)-(t.source IS ?1)) available_delta_g,
                t.amount_g*((t.kind=17 AND t.source IS ?1)-(lock.source IS ?1)) escrow_delta_g,
                CASE WHEN t.kind=18 THEN iif(t.destination=?1,lock.actor_u,t.destination) END counterparty_id
             FROM transfers t JOIN events e ON e.id=t.event_id
             LEFT JOIN transfers lock ON lock.kind=17 AND lock.reference=t.source AND t.source_kind='V'
             WHERE (?2=0 OR t.seq<?2)'''
    if 'mark' in data or 'object_id' in data:
        from .objects import mark
        fund = data.get('object_id') or int(data['mark'].split(':')[-1], 16)
        if ('mark' in data and data['mark'] != mark(call, fund) or
                not db.execute('SELECT 1 FROM custody WHERE id=?', (fund,)).fetchone()):
            raise Problem('not_found', 'choose the birth mark of a local fund', 404)
        sql += ' AND (t.source=?1 OR t.destination=?1 OR lock.source=?1)'
        args = fund, data['before']
    else:
        sql += ''' AND (t.actor_u=?1 OR t.destination=?1 OR
                t.source IN (SELECT destination FROM transfers WHERE actor_u=?1 AND kind=17))'''
        args = actor, data['before']
    if 'event_id' in data:
        sql += ' AND t.event_id=?'
        args += (data['event_id'],)
    if 'payments' in data or 'counterparty_id' in data:
        sql += ' AND +t.kind=18'
    if 'counterparty_id' in data:
        sql += ' AND counterparty_id=?'
        args += (data['counterparty_id'],)
    result = call.page(db, sql + ' ORDER BY t.seq DESC LIMIT ?', args)
    rows = result['items']
    for row in rows:
        row['kind'] = TRANSFER[row['kind']]
    if rows and 'event_id' in data and not data['before'] and not result['next_before']:
        available = sum(row['available_delta_g'] for row in rows)
        escrow = sum(row['escrow_delta_g'] for row in rows)
        result['event_totals'] = dict(available_delta_g=available, escrow_delta_g=escrow, net_delta_g=available + escrow)
    return result


def mutate(call, event):
    if call.action == 'claim-ubi':
        return income.mutate(call, event)
    if call.action == 'clear-accusations':
        return _clear(call, event)
    return _contribute(call, event)


def _active(db, member_id):
    # Stream order is independent of the target and the allocation order.
    row = db.execute('''SELECT result,id FROM events WHERE object_id=? AND action IN (141,142,143)
                        ORDER BY sequence DESC LIMIT 1''', (member_id,)).fetchone()
    if row:
        last = json.loads(row[0]) | dict(event_id=row[1])
        if last['ended_by'] is None:
            return last


def restricted_by_accusations(db, member_id: int) -> bool:
    """Current guild-local fact. Use the caller's snapshot / write transaction."""
    return _active(db, member_id) is not None


def _stance(db, target, actor, current):
    if not current:
        return 0
    row = db.execute('''SELECT result FROM events WHERE object_id=? AND actor=?
                        AND action IN (141,142) AND sequence>=(SELECT sequence FROM events WHERE id=?)
                        ORDER BY sequence DESC LIMIT 1''',
                     (target, actor, current['round_id'])).fetchone()
    # Round totals and individual nets can exceed SQLite's integer range.
    return json.loads(row[0])['my_net_g'] if row else 0


def _tally(net_g=0, accusers=0, supporters=0):
    people = accusers - supporters
    if people <= 1:
        cost = (net_g + 1) // 2
    else:
        cost = net_g if people == 2 else 2 * net_g
    return dict(net_g=net_g, accusers=accusers, supporters=supporters, net_people=people, cost_g=cost)


def _contribute(call, event):
    db, actor = call.db, call.actor
    target, amount = call.data['member_id'], call.data['amount_g']
    if target == actor:
        raise Problem('self_target', 'choose another member')
    if not db.execute('SELECT 1 FROM members WHERE id=?', (target,)).fetchone():
        raise Problem('not_found', 'choose a member of this guild', 404)
    daily = call.guild['daily_g']
    if daily < 2:
        raise Problem('ubi_below_minimum', 'daily UBI is below the 2 G minimum for contributions', 409)
    if amount > daily:
        raise Problem('invalid_amount', f'use 2 to {daily} whole G per contribution')
    current = _active(db, target)
    if not current and call.action == 'support':
        raise Problem('no_accusations', 'support requires an active accusation', 409)

    prior = current['after'] if current else _tally()
    old = _stance(db, target, actor, current)
    delta = amount if call.action == 'accuse' else -amount
    new = old + delta
    net = prior['net_g'] + delta
    accusers = prior['accusers'] - (old > 0) + (new > 0)
    supporters = prior['supporters'] - (old < 0) + (new < 0)
    end = 'net_g' if net <= 0 else 'people' if supporters > accusers else None
    transfer(db, event, call.action, event, actor, USED, amount, actor=actor)
    return target, dict(member_id=target, amount_g=amount, round_id=current['round_id'] if current else event,
                        ended_by=end, my_net_g=0 if end else new,
                        after=_tally() if end else _tally(net, accusers, supporters))


def _clear(call, event):
    db, actor = call.db, call.actor
    current = _active(db, actor)
    amount = call.data['amount_g']
    if not current or current['event_id'] != call.data['revision_id'] or current['after']['cost_g'] != amount:
        raise Problem('state_changed', 'read accusations and authorize the current revision and exact cost', 409)
    # One authorization and commit, even if the amount needs several ledger
    # postings. Any insufficient remainder rolls back the whole transaction.
    remaining, ref = amount, event
    while remaining:
        part = min(remaining, MAX_G)
        transfer(db, event, call.action, ref, actor, USED, part, actor=actor)
        remaining -= part
        if remaining:
            ref = uid(db)
    return actor, dict(member_id=actor, round_id=current['round_id'], amount_g=amount,
                       ended_by='paid', my_net_g=0, after=_tally())
