"""A public account has the same ID as its seal. Only custody authorizes new spending."""
from .codes import TRANSFER
from .store import CONSUMED, CREATE_G, FORBIDDEN, INVITE_DAYS, Problem, balance, invite_fee, transfer


def mark(call, obj):
    # A separate wire tag keeps even a deliberately identical free Z distinct.
    # No registry to bind or rewrite: the object's birth fixes its mark forever.
    return f"z:{call.guild['node_id']:016x}:{call.guild['guild_id']:016x}:{obj:016x}"


def receipt_view(call, receipt):
    if 'object_id' in receipt:
        receipt['mark'] = mark(call, receipt['object_id'])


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
    call.db.execute('INSERT INTO objects(id,holder) VALUES (?,?)', (event, call.actor))


def deposit(call, event, invite):
    source = payer(call)
    fee = invite_fee(call.guild['daily_g'])
    cost = fee
    if 'object_id' not in call.data:
        create(call, event, source)
        cost += CREATE_G
    obj = call.data.get('object_id', event)
    if not call.db.execute('UPDATE objects SET holder=NULL,deposit=? WHERE id=? AND holder=?',
                           (invite, obj, call.actor)).rowcount:
        raise Problem(*FORBIDDEN)
    transfer(call.db, event, 'invite', event, source, CONSUMED, fee)
    result = dict(object_id=obj, cost_g=cost, invite_days=INVITE_DAYS)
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
    letter = data.get('message_id')
    if letter is not None and not db.execute('''SELECT 1 FROM main.letters m JOIN rooms r ON r.id=m.room_id
            WHERE m.message_id=? AND r.kind=1 AND m.sender<>? AND ? IN (r.dm_low_id,r.dm_high_id)''',
            (letter, actor, actor)).fetchone():
        raise Problem(*FORBIDDEN)
    if not db.execute('''UPDATE objects SET holder=?,message_id=NULL
                         WHERE id=? AND holder IS ? AND deposit IS NULL AND message_id IS ?''',
                      (new, obj, old, letter)).rowcount:
        raise Problem(*FORBIDDEN)
    return obj, data


def query(call):
    db, data = call.db, call.data
    if call.action == 'object':
        obj = data['object_id']
        if not db.execute('SELECT 1 FROM objects WHERE id=?', (obj,)).fetchone():
            raise Problem('not_found', 'check the object address', 404)
        return dict(object_id=obj, mark=mark(call, obj))
    before, seal = data['before'], data.get('seal_id')
    if call.action == 'objects':
        holder = None if data.get('hall') else call.actor
        result = call.page(db, '''SELECT o.id seq,o.id object_id,a.kind IS 5 seal FROM objects o
            LEFT JOIN accounts a USING(id) WHERE holder IS ? AND deposit IS NULL AND message_id IS NULL
            AND (?=0 OR o.id<?) ORDER BY o.id DESC LIMIT ?''', (holder, before, before))
        for item in result['items']:
            item['seal'] = bool(item['seal'])
            item['mark'] = mark(call, item['object_id'])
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
        held = db.execute('''SELECT r.amount_g FROM transfers t JOIN reservations r ON r.promise_id=t.destination
                             WHERE t.kind=17 AND t.source=?''', (item['seal_id'],))
        item['escrow_g'] = sum(amount for amount, in held)
    return result
