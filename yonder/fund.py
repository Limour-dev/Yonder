"""A public account has the same ID as its seal. Only custody authorizes new spending."""
from . import interiors, moderation, originals, profiles
from .codes import ACTION, ACTIONS, TRANSFER
from .parameters import page_size
from .store import CONSUMED, CREATE_G, FORBIDDEN, HALL, INVITE_DAYS, Problem, balance, invite_fee, object_mark, transfer, uid


def mark(call, obj):
    return object_mark(call.guild['node_id'], call.guild['guild_id'], obj)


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
    interiors.require_held(db, actor, obj)
    if db.execute('SELECT 1 FROM interiors WHERE object_id=?', (obj,)).fetchone():
        raise Problem('already_open', 'this object already contains a space', 409)
    authority = uid(db)
    create(call, event, payer(call), obj=authority)
    db.execute('INSERT INTO spaces(space_id,title,version) VALUES (?,?,1)', (event, data.get('title', '')))
    db.execute('INSERT INTO interiors VALUES (?,?,?)', (event, obj, authority))
    interiors.grant(db, event, actor)
    return obj, data | dict(space_id=event, authority_id=authority, cost_g=CREATE_G)


def offer_key(call, event):
    db, actor, data = call.db, call.actor, call.data
    if call.action == 'withdraw-key':
        row = db.execute('''DELETE FROM key_offers WHERE release_id=? AND key_id IN
                            (SELECT id FROM objects WHERE holder=?) RETURNING key_id''',
                         (data['release_id'], actor)).fetchone()
        if not row:
            raise Problem(*FORBIDDEN)
        obj, = db.execute('SELECT object_id FROM fastenings WHERE key_id=?', row).fetchone()
        return obj, data | dict(object_id=obj, key_id=row[0])

    obj, key = data['object_id'], data['key_id']
    peer, recipient = data['peer_id'], data['recipient_id']
    if peer == actor or not db.execute('''SELECT 1 FROM fastenings f JOIN objects k ON k.id=f.key_id
            WHERE f.object_id=? AND k.id=? AND k.holder=? AND ? IN (SELECT id FROM members)
            AND ? IN (SELECT id FROM members)''', (obj, key, actor, peer, recipient)).fetchone():
        raise Problem(*FORBIDDEN)
    if not db.execute('''INSERT INTO key_offers VALUES (?,?,?,?)
                         ON CONFLICT(key_id,peer_id,recipient_id) DO NOTHING''', (event, key, peer, recipient)).rowcount:
        raise Problem('already_offered', 'check your live key offers', 409)
    return obj, data | dict(release_id=event)


def release(call, obj, key, space):
    db, actor, data = call.db, call.actor, call.data
    holder = actor
    recipient = data.get('recipient_id')
    if recipient is not None:
        moderation.enforce(db, actor, 'give-object', call.now)
        if 'release_id' in data:
            row = db.execute('''SELECT e.actor FROM key_offers o JOIN events e ON e.id=o.release_id
                                WHERE release_id=? AND key_id=? AND peer_id=? AND recipient_id=?''',
                             (data['release_id'], key, actor, recipient)).fetchone()
            if not row:
                raise Problem(*FORBIDDEN)
            holder, = row
            moderation.enforce(db, holder, 'give-object', call.now)
        elif recipient == actor or not db.execute('SELECT 1 FROM members WHERE id=?', (recipient,)).fetchone():
            raise Problem('invalid_recipient', 'choose another resident or take the object')
    if not db.execute('UPDATE objects SET holder=NULL,attached_to=? WHERE id=? AND holder=?',
                      (obj, key, holder)).rowcount:
        raise Problem(*FORBIDDEN)
    if recipient is not None or data.get('take'):
        interiors.take(db, recipient or actor, obj, space)
    else:
        interiors.check_parent(db, key, space)
    return dict(issuer=holder) if holder != actor else {}


def fastening(call, event):
    db, actor, data = call.db, call.actor, call.data
    obj, space = data['object_id'], data.get('space_id', HALL)
    interiors.inside(db, actor, space)
    placing = data.get('place', False)
    location = 'holder' if placing else 'space_id'
    row = db.execute(f'''SELECT key_id FROM objects LEFT JOIN fastenings ON id=object_id
                         WHERE id=? AND {location}=?''', (obj, actor if placing else space)).fetchone()
    if not row:
        raise Problem(*FORBIDDEN)
    key, = row
    cost = 0
    if call.action == 'unfix-object':
        data = data | release(call, obj, key, space)
    elif key is None:
        create(call, event, payer(call))
        key, cost = event, CREATE_G
        db.execute('INSERT INTO fastenings VALUES (?,?)', (obj, key))
    elif not db.execute('UPDATE objects SET holder=?,attached_to=NULL WHERE id=? AND attached_to=?',
                        (actor, key, obj)).rowcount:
        raise Problem(*FORBIDDEN)
    if placing:
        interiors.place(db, actor, obj, space)
    return obj, data | dict(key_id=key, cost_g=cost)


def deposit(call, event, invite):
    if not call.data.get('outside'):
        destination = call.data.get('space_id', HALL)
        interiors.check_arrival(call, destination)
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
    result.update({k: call.data[k] for k in ('space_id', 'outside', 'ticket') if k in call.data})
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
        if 'object_id' in data:
            obj, cost = data['object_id'], 0
            interiors.require_held(db, call.actor, obj)
        else:
            obj, cost = event, CREATE_G
            create(call, event, source)
        if action == 'create-fund':
            if not db.execute('INSERT INTO accounts VALUES (?,5,NULL) ON CONFLICT(id) DO NOTHING', (obj,)).rowcount:
                raise Problem('already_seal', 'this object already controls a fund', 409)
            transfer(db, event, 'allocate', obj, source, obj, data['amount_g'])
        return obj, data | dict(object_id=obj, cost_g=cost)
    if action == 'open-interior':
        return open_interior(call, event)
    if action in ('offer-key', 'withdraw-key'):
        return offer_key(call, event)
    if action in ('fix-object', 'unfix-object'):
        return fastening(call, event)
    return interiors.move(call)


# Use the same facts for a held object's detail and the list of possessions.
PROPERTIES = '''a.kind IS 5 seal, f.key_id, k.object_id unlocks_id,
    (SELECT count(*) FROM interiors WHERE authority_id=o.id) grant_count,
    CASE WHEN o.holder IS NOT NULL THEN (SELECT count(*) FROM passages WHERE bearer=o.id) END passage_count'''
OBJECTS = '''objects o LEFT JOIN accounts a ON a.id=o.id
    LEFT JOIN fastenings f ON f.object_id=o.id LEFT JOIN fastenings k ON k.key_id=o.id'''


def properties(row):
    result = {k: v for k, v in dict(row).items() if v is not None}
    result['seal'] = bool(result['seal'])
    return result


def identity(call):
    db, data = call.db, call.data
    missing = Problem('not_found', 'check the object address', 404)
    if 'space_id' in data:
        ref = data['space_id']
        obj = interiors.inside(db, call.actor, ref)
    elif 'mark' in data:
        obj = int(data['mark'].split(':')[-1], 16)
        if data['mark'] != mark(call, obj):
            raise missing
    else:
        obj = data.get('member_id', data.get('object_id'))
    result = dict(object_id=obj, mark=mark(call, obj))
    description = db.execute('''SELECT bio_id,body_bytes,actor,created_at FROM descriptions d
                                JOIN description_changes c ON c.event_id=d.bio_id JOIN events e ON e.id=d.bio_id
                                WHERE d.subject_id=?''', (obj,)).fetchone()
    if description:
        event, size, author, written = description
        result['description'] = dict(author_id=author, written_at=written, body=originals.Span(event, 0, size))
    if db.execute('SELECT 1 FROM members WHERE id=?', (obj,)).fetchone():
        return result | dict(member_id=obj)
    if 'member_id' in data:
        raise missing
    # The hall is its own immovable exterior. Never reveal a private space via a public mark.
    if obj == HALL:
        ref = HALL
    else:
        row = db.execute('''SELECT i.space_id FROM objects o LEFT JOIN interiors i ON i.object_id=o.id
                            WHERE o.id=?''', (obj,)).fetchone()
        if not row:
            raise missing
        ref = row[0]
        held = db.execute(f'SELECT {PROPERTIES} FROM {OBJECTS} WHERE o.id=? AND o.holder=?',
                          (obj, call.actor)).fetchone()
        if held:
            result['held'] = properties(held)
    if ref and db.execute('SELECT 1 FROM space_members WHERE space_id=? AND member_id=?', (ref, call.actor)).fetchone():
        result['space_id'] = ref
    return result


def key_offers(call):
    # A past act stays legible to its actors, not to a nominee who never took part.
    # Neither this projection nor a live offer discloses the location to the issuer.
    if 'release_id' in call.data:
        return call.page(call.db, f'''SELECT e.id seq,e.id release_id,e.actor issuer,e.object_id,
                json_extract(e.result,'$.key_id') key_id,json_extract(e.result,'$.peer_id') peer_id,
                json_extract(e.result,'$.recipient_id') recipient_id,
                CASE WHEN k.release_id IS NOT NULL THEN 'live' WHEN t.action={ACTION['unfix-object']} THEN 'delivered'
                     WHEN t.action={ACTION['withdraw-key']} THEN 'withdrawn' ELSE 'ended' END state
            FROM events e LEFT JOIN key_offers k ON k.release_id=e.id
            LEFT JOIN events t ON t.action IN ({ACTION['unfix-object']},{ACTION['withdraw-key']}) AND json_extract(t.result,'$.release_id')=e.id
            WHERE e.id=?1 AND e.action={ACTION['offer-key']} AND (e.actor=?2 OR t.actor=?2 OR
                (k.peer_id=?2 AND EXISTS (SELECT 1 FROM objects o JOIN space_members s USING(space_id)
                                         WHERE o.id=e.object_id AND s.member_id=?2))) LIMIT ?''',
            (call.data['release_id'], call.actor))
    return call.page(call.db, '''SELECT k.release_id seq,k.*,e.actor issuer,f.object_id,'live' state
        FROM key_offers k JOIN events e ON e.id=k.release_id JOIN fastenings f USING(key_id)
        WHERE (k.key_id IN (SELECT id FROM objects WHERE holder=?1) OR
              (k.peer_id=?1 AND EXISTS (SELECT 1 FROM objects o JOIN space_members s USING(space_id)
                                       WHERE o.id=f.object_id AND s.member_id=?1)))
        AND (?2=0 OR k.release_id<?2) ORDER BY k.release_id DESC LIMIT ?''', (call.actor, call.data['before']))


def movements(call, subject):
    # Read only the resident's own receipts, never infer a route from present custody.
    if subject == call.actor:
        # Being offered or acquiring a passage is not an arrival.
        moved = f'''action={ACTION['leave-space']}
            OR (action={ACTION['enter-space']} AND NOT coalesce(result->>'acquire_only',0))
            OR (action IN ({ACTION['join']},{ACTION['create-space']}) AND result->>'space_id' IS NOT NULL)
            OR (action={ACTION['decide-space']} AND result->>'kind'='invite' AND result->>'response'='accept')'''
    else:
        # A fastening can move just the key. Letters may move several subjects at once.
        moved = f'''(action IN ({ACTION['give-object']},{ACTION['place-object']},{ACTION['take-object']},
                    {ACTION['invite']},{ACTION['revoke-invite']},{ACTION['decline-invite']},{ACTION['join']})
                    AND result->>'object_id'=?2)
            OR (action IN ({ACTION['create-object']},{ACTION['create-fund']}) AND id=?2)
            OR (action={ACTION['open-interior']} AND result->>'authority_id'=?2)
            OR (action IN ({ACTION['fix-object']},{ACTION['unfix-object']}) AND
                (result->>'key_id'=?2 OR (object_id=?2 AND
                 (result->>'place' OR result->>'take' OR result->>'recipient_id' IS NOT NULL))))
            OR (action={ACTION['send']} AND ?2 IN (SELECT value FROM json_each(result,'$.object_ids')))'''
    order, compare = ('ASC', '>') if call.data.get('oldest') else ('DESC', '<')
    result = call.page(call.db, f'''SELECT id event_id,created_at at,action,result->>'space_id' space_id,
            coalesce(result->>'recipient_id',result->>'member_id') member_id,result->>'message_id' message_id
            FROM events WHERE actor=?1 AND (?3=0 OR id{compare}?3) AND ({moved}) ORDER BY id {order} LIMIT ?''',
            (call.actor, subject, call.data['before']), cursor='event_id')
    for item in result['items']:
        item['action'] = ACTIONS[item['action']]
        if item['action'] in ('place-object', 'take-object') and not item['message_id'] and not item['space_id']:
            item['space_id'] = HALL
        for field in ('space_id', 'message_id', 'member_id'):
            if item[field] is None:
                del item[field]
    return result


def query(call):
    db, data = call.db, call.data
    if call.action == 'story' and 'event_id' in data:
        return profiles.story(call)
    if call.action in ('object', 'story', 'movements'):
        card = identity(call)
        if call.action == 'story':
            return profiles.story(call, card['object_id'])
        if call.action == 'movements':
            return movements(call, card['object_id'])
        return card
    before, seal = data['before'], data.get('seal_id')
    if call.action == 'key-offers':
        return key_offers(call)
    if call.action == 'objects':
        space = HALL if data.get('hall') else data.get('space_id')
        if space:
            interiors.inside(db, call.actor, space)
        location = 'o.space_id' if space else 'o.holder'
        keyword = data.get('keyword')
        sql = f'''SELECT o.id seq,o.id object_id,i.space_id,{PROPERTIES},d.bio_id,
            EXISTS(SELECT 1 FROM fixed WHERE object_id=o.id) fixed
            FROM {OBJECTS} LEFT JOIN interiors i ON i.object_id=o.id
            LEFT JOIN descriptions d ON d.subject_id=o.id
            WHERE {location}=? AND (?=0 OR o.id<?) ORDER BY o.id DESC'''
        rows = db.execute(sql, (space or call.actor, before, before))

        def match(row):
            if keyword and (not row['bio_id'] or originals.find(db, row['bio_id'], keyword) < 0):
                return None
            item = properties(row)
            item.pop('bio_id', None)
            item['fixed'] = bool(item['fixed'])
            item['mark'] = mark(call, item['object_id'])
            return item

        return originals.matching_page(rows, match, limit=page_size(data))
    if call.action == 'fund-history':
        if not db.execute('SELECT 1 FROM accounts WHERE id=? AND kind=5', (seal,)).fetchone():
            raise Problem('not_found', 'choose a public account', 404)
        sql = '''SELECT t.*,e.created_at FROM transfers t JOIN events e ON e.id=t.event_id
                 WHERE (t.source=? OR t.destination=? OR t.source IN
                        (SELECT destination FROM transfers WHERE source=? AND kind=17))
                 AND (?=0 OR t.seq<?)'''
        args = (seal, seal, seal, before, before)
        if 'event_id' in data:
            sql += ' AND t.event_id=?'
            args += (data['event_id'],)
        result = call.page(db, sql + ' ORDER BY t.seq DESC LIMIT ?', args)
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
