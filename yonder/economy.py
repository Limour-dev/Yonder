"""Personal balances and actual movements, independent of notice visibility."""
from . import income
from .codes import ACCOUNT, TRANSFER
from .store import wallet


def query(call):
    db, actor, data = call.db, call.actor, call.data
    if call.action == 'ubi':
        return income.status(db, actor, call.now)
    if call.action == 'wallet':
        return wallet(db, actor)
    sql = '''SELECT t.*,s.kind source_kind,d.kind destination_kind,e.created_at,
                t.amount_g*((d.owner IS ?1 AND d.kind=0)-(s.owner IS ?1 AND s.kind=0)) available_delta_g,
                t.amount_g*((d.owner IS ?1 AND d.kind!=0)-(s.owner IS ?1 AND s.kind!=0)) escrow_delta_g,
                CASE WHEN s.owner=?1 THEN d.owner ELSE s.owner END counterparty_id
             FROM transfers t JOIN events e ON e.id=t.event_id
             JOIN accounts s ON s.id=t.source JOIN accounts d ON d.id=t.destination
             WHERE (?2=0 OR t.seq<?2) AND (t.source IN (SELECT id FROM accounts WHERE owner=?1)
                OR t.destination IN (SELECT id FROM accounts WHERE owner=?1))'''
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
        for field in ('source_kind', 'destination_kind'):
            row[field] = ACCOUNT[row[field]]
    if rows and 'event_id' in data and not data['before'] and not result['next_before']:
        available = sum(row['available_delta_g'] for row in rows)
        escrow = sum(row['escrow_delta_g'] for row in rows)
        result['event_totals'] = dict(available_delta_g=available, escrow_delta_g=escrow, net_delta_g=available + escrow)
    return result


def mutate(call, event):
    return income.mutate(call.db, call.actor, call.action, call.data, event, call.now)
