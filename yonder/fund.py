"""A public account has the same ID as its seal. Only custody authorizes new spending."""
from . import interiors
from .codes import TRANSFER
from .store import CONSUMED, CREATE_G, FORBIDDEN, HALL, INVITE_DAYS, Problem, balance, invite_fee, transfer, uid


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


def create(call, event, source, *, obj=None):
    transfer(call.db, event, 'create', event, source, CONSUMED, CREATE_G)
    call.db.execute('INSERT INTO objects(id,holder) VALUES (?,?)', (obj or event, call.actor))


def open_interior(call, event):
    db, actor, data = call.db, call.actor, call.data
    obj = data['object_id']
    if not db.execute('SELECT 1 FROM objects WHERE id=? AND holder=?', (obj, actor)).fetchone():
        raise Problem(*FORBIDDEN)
    if db.execute('SELECT 1 FROM interiors WHERE object_id=?', (obj,)).fetchone():
        raise Problem('already_open', 'this object already contains a space', 409)
    authority = uid(db)
    create(call, event, payer(call), obj=authority)
    db.execute('INSERT INTO spaces(space_id,title,version) VALUES (?,?,1)', (event, data.get('title', '')))
    db.execute('INSERT INTO interiors VALUES (?,?,?)', (event, obj, authority))
    interiors.grant(db, event, actor)
    return obj, data | dict(space_id=event, authority_id=authority, cost_g=CREATE_G)


def fastening(call, event):
    db, actor, data = call.db, call.actor, call.data
    obj, space = data['object_id'], data.get('space_id', HALL)
    interiors.inside(db, actor, space)
    row = db.execute('''SELECT key_id FROM objects LEFT JOIN fastenings ON id=object_id
                        WHERE id=? AND space_id=?''', (obj, space)).fetchone()
    if not row:
        raise Problem(*FORBIDDEN)
    key, = row
    cost = 0
    if call.action == 'unfix-object':
        if not db.execute('UPDATE objects SET holder=NULL,attached_to=? WHERE id=? AND holder=?',
                          (obj, key, actor)).rowcount:
            raise Problem(*FORBIDDEN)
        interiors.check_parent(db, key, space)
    elif key is None:
        create(call, event, payer(call))
        key, cost = event, CREATE_G
        db.execute('INSERT INTO fastenings VALUES (?,?)', (obj, key))
    elif not db.execute('UPDATE objects SET holder=?,attached_to=NULL WHERE id=? AND attached_to=?',
                        (actor, key, obj)).rowcount:
        raise Problem(*FORBIDDEN)
    return obj, data | dict(key_id=key, cost_g=cost)


def deposit(call, event, invite):
    if not call.data.get('outside'):
        destination = call.data.get('space_id', HALL)
        # A transferable one-use passage can be mailed by someone other than its issuer.
        if not interiors.has_invitation(call.db, call.data.get('object_id'), destination):
            interiors.authorize(call.db, call.actor, destination)
        call.db.execute('INSERT INTO arrivals VALUES (?,?)', (invite, destination))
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
    result.update({k: call.data[k] for k in ('space_id', 'outside') if k in call.data})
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
    db, action, data = call.db, call.action, call.data
    if action in ('create-object', 'create-fund'):
        source = payer(call)
        create(call, event, source)
        if action == 'create-fund':
            db.execute('INSERT INTO accounts VALUES (?,5,NULL)', (event,))
            transfer(db, event, 'allocate', event, source, event, data['amount_g'])
        return event, data | dict(object_id=event, cost_g=CREATE_G)
    if action == 'open-interior':
        return open_interior(call, event)
    if action in ('fix-object', 'unfix-object'):
        return fastening(call, event)
    return interiors.move(call)


def query(call):
    db, data = call.db, call.data
    if call.action == 'object':
        if 'mark' in data:
            obj = int(data['mark'].split(':')[-1], 16)
            if data['mark'] != mark(call, obj):
                raise Problem('not_found', 'check mark origin', 404)
        else:
            obj = data.get('member_id', data.get('object_id'))
        member = db.execute('SELECT 1 FROM members WHERE id=?', (obj,)).fetchone()
        if not member and ('member_id' in data or not db.execute('SELECT 1 FROM objects WHERE id=?', (obj,)).fetchone()):
            raise Problem('not_found', 'check the object address', 404)
        result = dict(object_id=obj, mark=mark(call, obj))
        if member:
            result['member_id'] = obj
        return result
    before, seal = data['before'], data.get('seal_id')
    if call.action == 'objects':
        space = HALL if data.get('hall') else data.get('space_id')
        if space:
            interiors.inside(db, call.actor, space)
        location = 'o.space_id' if space else 'o.holder'
        result = call.page(db, f'''SELECT o.id seq,o.id object_id,a.kind IS 5 seal,i.space_id,
            g.space_id grants_space_id,f.key_id,k.object_id unlocks_id,EXISTS(SELECT 1 FROM fixed WHERE object_id=o.id) fixed
            FROM objects o LEFT JOIN accounts a ON a.id=o.id LEFT JOIN interiors i ON i.object_id=o.id
            LEFT JOIN interiors g ON g.authority_id=o.id LEFT JOIN fastenings f ON f.object_id=o.id
            LEFT JOIN fastenings k ON k.key_id=o.id
            WHERE {location}=? AND (?=0 OR o.id<?) ORDER BY o.id DESC LIMIT ?''', (space or call.actor, before, before))
        for item in result['items']:
            item['seal'] = bool(item['seal'])
            item['fixed'] = bool(item['fixed'])
            for field in ('space_id', 'grants_space_id', 'key_id', 'unlocks_id'):
                if item[field] is None:
                    del item[field]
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
