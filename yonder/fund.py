"""A public account has the same ID as its seal. Only custody authorizes new spending."""
from .codes import TRANSFER
from .store import CONSUMED, CREATE_G, FORBIDDEN, INVITE_G, Problem, balance, transfer


def payer(call):
    if 'seal_id' not in call.data:
        return call.actor
    seal = call.data['seal_id']
    if not call.db.execute('''SELECT 1 FROM objects JOIN accounts USING(id)
                              WHERE id=? AND kind=5 AND holder=?''', (seal, call.actor)).fetchone():
        raise Problem(*FORBIDDEN)
    return seal


def create(call, event, source):
    transfer(call.db, event, 'create', event, source, CONSUMED, CREATE_G)
    call.db.execute('INSERT INTO objects VALUES (?,?,NULL)', (event, call.actor))


def deposit(call, event, invite):
    source = payer(call)
    cost = INVITE_G
    if 'object_id' not in call.data:
        create(call, event, source)
        cost += CREATE_G
    obj = call.data.get('object_id', event)
    if not call.db.execute('UPDATE objects SET holder=NULL,deposit=? WHERE id=? AND holder=?',
                           (invite, obj, call.actor)).rowcount:
        raise Problem(*FORBIDDEN)
    transfer(call.db, event, 'invite', event, source, CONSUMED, INVITE_G)
    result = dict(object_id=obj, cost_g=cost)
    if source != call.actor:
        result['seal_id'] = source
    return result


def collect(db, invite, recipient):
    row = db.execute('UPDATE objects SET holder=?,deposit=NULL WHERE deposit=? RETURNING id',
                     (recipient, invite)).fetchone()
    if not row:
        raise Problem('invalid_invite', 'no object at the door', 409)
    return row[0]


def mutate(call, event):
    db, actor, action, data = call.db, call.actor, call.action, call.data
    if action in ('create-object', 'create-fund'):
        source = payer(call)
        create(call, event, source)
        if action == 'create-fund':
            db.execute('INSERT INTO accounts VALUES (?,5,NULL)', (event,))
            transfer(db, event, 'allocate', event, source, event, data['amount_g'])
        return event, data | dict(object_id=event, cost_g=CREATE_G)
    obj = data['object_id']
    old, new = actor, None
    if action == 'give-object':
        new = data['member_id']
        if new == actor or not db.execute('SELECT 1 FROM members WHERE id=?', (new,)).fetchone():
            raise Problem('invalid_recipient', 'choose another resident')
    elif action == 'take-object':
        old, new = None, actor
    if not db.execute('UPDATE objects SET holder=? WHERE id=? AND holder IS ? AND deposit IS NULL',
                      (new, obj, old)).rowcount:
        raise Problem(*FORBIDDEN)
    return obj, data


def query(call):
    db, data = call.db, call.data
    before, seal = data['before'], data.get('seal_id')
    if call.action == 'objects':
        holder = None if data.get('table') else call.actor
        result = call.page(db, '''SELECT o.id seq,o.id object_id,a.kind IS 5 seal FROM objects o
            LEFT JOIN accounts a USING(id) WHERE holder IS ? AND deposit IS NULL
            AND (?=0 OR o.id<?) ORDER BY o.id DESC LIMIT ?''', (holder, before, before))
        for item in result['items']:
            item['seal'] = bool(item['seal'])
        return result
    if call.action == 'fund-history':
        if not db.execute('SELECT 1 FROM accounts WHERE id=? AND kind=5', (seal,)).fetchone():
            raise Problem('not_found', 'choose a public account', 404)
        result = call.page(db, '''SELECT t.*,e.created_at FROM transfers t JOIN events e ON e.id=t.event_id
            WHERE (t.source=? OR t.destination=? OR t.source IN
                   (SELECT destination FROM transfers WHERE source=? AND kind=17))
            AND (?=0 OR t.seq<?) ORDER BY t.seq DESC LIMIT ?''', (seal, seal, seal, before, before))
        for item in result['items']:
            item['kind'] = TRANSFER[item['kind']]
        return result
    result = call.page(db, '''SELECT id seq,id seal_id FROM accounts WHERE kind=5 AND (? IS NULL OR id=?)
                              AND (?=0 OR id<?) ORDER BY id DESC LIMIT ?''', (seal, seal, before, before))
    for item in result['items']:
        item['available_g'] = balance(db, item['seal_id'])
        item['escrow_g'], = db.execute('''SELECT coalesce(sum(r.amount_g),0) FROM transfers t
            JOIN reservations r ON r.promise_id=t.destination WHERE t.kind=17 AND t.source=?''',
                                      (item['seal_id'],)).fetchone()
    return result
