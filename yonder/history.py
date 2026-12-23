"""Member-visible transfer history and payment details."""

from .codes import ACCOUNT, ACTIONS, TRANSFER


def transfer_history(db, actor, page, before, event_id=None, task_id=None, payments=False,
                     counterparty_id=None, attempt_id=None):
    payments = payments or counterparty_id is not None
    # A pay goes from the publisher's reward pool to the worker's wallet.
    # The member who confirmed settlement need not be the publisher.
    peer = 'CASE WHEN s.owner=?1 THEN d.owner ELSE s.owner END'
    extra = f'{peer} counterparty_id,' if payments else ''
    # An internal move affects both balances. System accounts have NULL owners;
    # use IS so issuance and rent never turn a delta into NULL.
    sql = f'''SELECT t.*,s.kind source_kind,d.kind destination_kind,e.created_at,{extra}
                    t.amount_g * ((d.owner IS ?1 AND d.kind=0) -
                                  (s.owner IS ?1 AND s.kind=0)) available_delta_g,
                    t.amount_g * ((d.owner IS ?1 AND d.kind!=0) -
                                  (s.owner IS ?1 AND s.kind!=0)) escrow_delta_g
             FROM transfers t JOIN events e ON e.id=t.event_id
             JOIN accounts s ON s.id=t.source JOIN accounts d ON d.id=t.destination
             WHERE (?2=0 OR t.seq<?2) AND '''
    params = (actor, before)
    if event_id is not None:
        # Probe only the requested event's endpoints, not the member's entire account list.
        sql += 't.event_id=? AND (s.owner=?1 OR d.owner=?1)'
        params += (event_id,)
    elif attempt_id is not None:
        # Never sweep in the whole reward pool: a later take can settle it.
        # Both original party and account ownership are required (e.g. sponsors).
        sql = '''WITH party AS (
                     SELECT a.id,a.task_id FROM attempts a JOIN tasks j ON j.id=a.task_id
                     WHERE a.id=?3 AND ?1 IN (a.worker,j.publisher)
                 ), escrows(id) AS (SELECT id FROM party UNION ALL SELECT task_id FROM party) ''' + sql
        sql += '''e.object_id=?3 AND e.action IN (8,9,15,5,6,10,1)
                  AND (t.source IN escrows OR t.destination IN escrows)
                  AND (s.owner=?1 OR d.owner=?1)'''
        params += (attempt_id,)
    elif task_id is not None:
        # Match either escrow and still enforce account ownership.
        sql = '''WITH escrows(id) AS (
                     SELECT id FROM tasks WHERE id=?3
                     UNION ALL
                     SELECT id FROM attempts WHERE task_id=?3 AND worker=?1
                 ) ''' + sql + '''(t.source IN escrows OR t.destination IN escrows)
                                 AND (s.owner=?1 OR d.owner=?1)'''
        params += (task_id,)
    else:
        sql += '''(t.source IN (SELECT id FROM accounts WHERE owner=?1)
                   OR t.destination IN (SELECT id FROM accounts WHERE owner=?1))'''
        if payments:
            # Unary + keeps SQLite from scanning every guild payment via
            # (kind,reference) instead of using the member's two endpoint indexes.
            sql += " AND +t.kind=3"
            if counterparty_id is not None:
                sql += f' AND {peer}=?'
                params += (counterparty_id,)
    result = page(db, sql + ' ORDER BY t.seq DESC LIMIT ?', params)
    rows = result['items']
    for row in rows:
        row['kind'] = TRANSFER[row['kind']]
        for field in ('source_kind', 'destination_kind'):
            row[field] = ACCOUNT[row[field]]
    if rows and not before and (task_id or (event_id and result['next_before'] is None)):
        if result['next_before'] is None:
            count = len(rows)
            available = sum(row['available_delta_g'] for row in rows)
            escrow = sum(row['escrow_delta_g'] for row in rows)
        else:
            # Only long task histories need a second pass. Reuse the exact visibility
            # filter and sum in ledger order, in the same read transaction.
            aggregate = f'''SELECT count(*),sum(available_delta_g),sum(escrow_delta_g)
                            FROM ({sql} ORDER BY t.seq)'''
            count, available, escrow = db.execute(aggregate, params).fetchone()
        totals = dict(available_delta_g=available, escrow_delta_g=escrow, net_delta_g=available + escrow)
        if task_id:
            result['task_totals'] = totals | {'transfer_count': count}
        else:
            result['event_totals'] = totals
    if rows and (event_id or task_id or attempt_id or payments):
        contexts = transfer_contexts(db, {row['event_id'] for row in rows})
        if event_id is None:
            for row in rows:
                row['event_task'] = contexts[row['event_id']]
        elif event_id in contexts:
            result['event_task'] = contexts[event_id]
        if payments:
            payment_breakdown(db, actor, rows)
    return result


def payment_breakdown(db, actor, rows):
    # One settlement may return money to both parties. Match the caller's wallet
    # and the return reference: attempt ID for a deposit, pool ID for a refund.
    payments = {row['seq']: row for row in rows}
    marks = ','.join('?' for _ in payments)
    sql = f'''SELECT p.seq,f.amount_g,coalesce(r.amount_g,0)
              FROM transfers p JOIN events e ON e.id=p.event_id
              LEFT JOIN transfers f ON f.kind=0 AND f.reference=p.reference AND f.source=?1
              LEFT JOIN transfers r ON r.kind=1 AND r.event_id=p.event_id AND r.destination=?1
                  AND r.reference=CASE WHEN p.destination=?1 THEN e.object_id ELSE p.source END
              WHERE p.seq IN ({marks})'''
    for seq, funding, returned in db.execute(sql, (actor, *payments)):
        row = payments[seq]
        if row['available_delta_g'] > 0:
            row['deposit_returned_g'] = returned
        else:
            row['publisher_refund_g'] = returned
            row['publisher_spent_g'] = funding - returned
            if extra := row['amount_g'] - row['publisher_spent_g']:
                row['sponsored_g'] = extra


def transfer_contexts(db, event_ids):
    # Resolve only this page's visible events. A reopening receipt describes
    # the NEXT version; its object is the original attempt.
    marks = ','.join('?' for _ in event_ids)
    sql = f'''SELECT e.id,e.action,c.task_id,c.title,c.version,c.parent_attempt_id,
                     a.id attempt_id,t.version current_version
              FROM events e
              LEFT JOIN attempts a ON a.id=e.object_id AND e.action IN
                  (8,13,14,9,15,5,6,10,1)
              LEFT JOIN contracts s ON s.sponsor_event_id=e.id
              JOIN tasks t ON t.id=CASE WHEN e.action IN (7,16,2,17) THEN e.object_id
                                       ELSE a.task_id END
              JOIN contracts c ON c.task_id=t.id AND c.version=CASE e.action
                  WHEN 7 THEN 1 WHEN 16 THEN t.version WHEN 2 THEN t.version WHEN 17 THEN s.version ELSE a.version END
              WHERE e.id IN ({marks})'''
    contexts = {}
    for row in db.execute(sql, tuple(event_ids)):
        context = dict(row)
        context['action'] = ACTIONS[row['action']]
        event_id = context.pop('id')
        contexts[event_id] = context
    return contexts
