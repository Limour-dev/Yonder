"""Possession, movement, creation and deposits into ordinary O."""
from . import interiors, originals, profiles, rights
from .codes import ACTION, ACTIONS
from .parameters import page_size
from .store import USED, CREATE_G, FORBIDDEN, INVITE_DAYS, Problem, birth, invite_fee, object_mark, transfer, uid, wallet


def mark(call, obj):
    return object_mark(call.guild['node_id'], call.guild['guild_id'], obj)


def receipt_view(call, receipt):
    if 'object_id' in receipt:
        receipt['mark'] = mark(call, receipt['object_id'])


def payer(call):
    if 'source_id' not in call.data:
        return call.actor
    source = call.data['source_id']
    interiors.require_held(call.db, call.actor, source)
    return source


def create(call, event, obj=None):
    obj = obj or event
    transfer(call.db, event, 'create', obj, call.actor, USED, CREATE_G, actor=call.actor)
    call.db.execute('INSERT INTO custody(id,holder,changed_event) VALUES (?,?,?)', (obj, call.actor, event))


def open_interior(call, event):
    db, actor, data = call.db, call.actor, call.data
    obj = data['object_id']
    interiors.require_held(db, actor, obj)
    authority = uid(db)
    birth(db, authority, 'O', event)
    create(call, event, obj=authority)
    interiors.create(call, event, authority, obj)
    return obj, data | dict(space_id=event, authority_id=authority, cost_g=CREATE_G)


def offer_key(call, event):
    db, actor, data = call.db, call.actor, call.data
    if call.action == 'withdraw-key':
        row = db.execute('''DELETE FROM key_offers WHERE release_id=? AND key_id IN
                            (SELECT id FROM custody WHERE holder=?) RETURNING key_id''',
                         (data['release_id'], actor)).fetchone()
        if not row:
            raise Problem(*FORBIDDEN)
        obj, = db.execute('SELECT object_id FROM fastenings WHERE key_id=?', row).fetchone()
        return obj, data | dict(object_id=obj, key_id=row[0])

    obj, key = data['object_id'], data['key_id']
    peer, recipient = data['peer_id'], data['recipient_id']
    if peer == actor or not db.execute('''SELECT 1 FROM fastenings f JOIN custody k ON k.id=f.key_id
            WHERE f.object_id=? AND k.id=? AND k.holder=? AND ? IN (SELECT id FROM members)
            AND ? IN (SELECT id FROM members)''', (obj, key, actor, peer, recipient)).fetchone():
        raise Problem(*FORBIDDEN)
    if not db.execute('''INSERT INTO key_offers VALUES (?,?,?,?)
                         ON CONFLICT(key_id,peer_id,recipient_id) DO NOTHING''', (event, key, peer, recipient)).rowcount:
        raise Problem('already_offered', 'check your live key offers', 409)
    return obj, data | dict(release_id=event)


def release(call, obj, key, space, event):
    db, actor, data = call.db, call.actor, call.data
    holder = actor
    recipient = data.get('recipient_id')
    if recipient is not None:
        if 'release_id' in data:
            row = db.execute('''SELECT e.actor FROM key_offers o JOIN events e ON e.id=o.release_id
                                WHERE release_id=? AND key_id=? AND peer_id=? AND recipient_id=?''',
                             (data['release_id'], key, actor, recipient)).fetchone()
            if not row:
                raise Problem(*FORBIDDEN)
            holder, = row
        elif recipient == actor or not db.execute('SELECT 1 FROM members WHERE id=?', (recipient,)).fetchone():
            raise Problem('invalid_recipient', 'choose another resident or take the object')
    if not db.execute('UPDATE custody SET holder=NULL,attached_to=?,changed_event=? WHERE id=? AND holder=?',
                      (obj, event, key, holder)).rowcount:
        raise Problem(*FORBIDDEN)
    if recipient is not None or data.get('take'):
        interiors.take(db, recipient or actor, obj, space, event)
    else:
        interiors.check_parent(db, key, space)
    return dict(issuer=holder) if holder != actor else {}


def fastening(call, event):
    db, actor, data = call.db, call.actor, call.data
    obj, space = data['object_id'], data.get('space_id', call.guild['entry_s'])
    if call.action == 'unfix-object':
        # The key authorizes release, not a visit or knowledge of the location.
        if 'space_id' not in data:
            location = db.execute('SELECT space_id FROM custody WHERE id=?', (obj,)).fetchone()
            space = location and location[0]
    else:
        interiors.inside(db, actor, space)
    placing = data.get('place', False)
    location = 'holder' if placing else 'space_id'
    row = db.execute(f'''SELECT key_id FROM custody LEFT JOIN fastenings ON id=object_id
                         WHERE id=? AND {location}=?''', (obj, actor if placing else space)).fetchone()
    if not row:
        raise Problem(*FORBIDDEN)
    key, = row
    cost = 0
    if call.action == 'unfix-object':
        data = data | release(call, obj, key, space, event)
    elif key is None:
        create(call, event)
        key, cost = event, CREATE_G
        db.execute('INSERT INTO fastenings VALUES (?,?)', (obj, key))
    elif not db.execute('UPDATE custody SET holder=?,attached_to=NULL,changed_event=? WHERE id=? AND attached_to=?',
                        (actor, event, key, obj)).rowcount:
        raise Problem(*FORBIDDEN)
    else:
        interiors.check_parent(db, key, actor)
    if placing:
        interiors.place(db, actor, obj, space, event)
    return obj, data | dict(key_id=key, cost_g=cost)


def deposit(call, event, invite):
    if not call.data.get('outside'):
        destination = call.data.get('space_id', call.guild['entry_s'])
        interiors.check_arrival(call, destination)
    source = payer(call)
    fee = invite_fee(call.guild['daily_g'])
    cost = fee
    if 'object_id' not in call.data:
        create(call, event)
        cost += CREATE_G
    obj = call.data.get('object_id', event)
    transfer(call.db, event, 'invite', event, source, USED, fee, actor=call.actor)
    if not call.db.execute('UPDATE custody SET holder=NULL,deposit=?,changed_event=? WHERE id=? AND holder=?',
                           (invite, event, obj, call.actor)).rowcount:
        raise Problem(*FORBIDDEN)
    result = dict(object_id=obj, cost_g=cost, invite_days=INVITE_DAYS)
    result.update({k: call.data[k] for k in ('space_id', 'outside', 'ticket') if k in call.data})
    if source != call.actor:
        result['source_id'] = source
    return result


def collect(db, invite, recipient, event):
    row = db.execute('UPDATE custody SET holder=?,deposit=NULL,changed_event=? WHERE deposit=? RETURNING id',
                     (recipient, event, invite)).fetchone()
    if not row:
        raise Problem('invalid_invite', 'no object at the door', 409)
    interiors.check_parent(db, row[0], recipient)
    return row[0]


def mutate(call, event):
    db, action, data = call.db, call.action, call.data
    if action == 'create-object':
        create(call, event)
        return event, dict(object_id=event, cost_g=CREATE_G)
    if action == 'deposit-g':
        obj = data['object_id']
        interiors.require_held(db, call.actor, obj)
        transfer(db, event, 'deposit', event, payer(call), obj, data['amount_g'], actor=call.actor)
        return obj, data
    if action == 'open-interior':
        return open_interior(call, event)
    if action in ('offer-key', 'withdraw-key'):
        return offer_key(call, event)
    if action in ('fix-object', 'unfix-object'):
        return fastening(call, event)
    return interiors.move(call, event)


# Use the same facts for a held object's detail and the list of possessions.
PROPERTIES = '''f.key_id, k.object_id unlocks_id,
    CASE WHEN o.holder IS NOT NULL THEN (SELECT count(*) FROM spaces WHERE authority_id=o.id) END grant_count,
    CASE WHEN o.holder IS NOT NULL THEN (SELECT count(*) FROM passages WHERE bearer=o.id) END passage_count'''
OBJECTS = '''custody o
    LEFT JOIN fastenings f ON f.object_id=o.id LEFT JOIN fastenings k ON k.key_id=o.id'''


def properties(row):
    result = {k: v for k, v in dict(row).items() if v is not None}
    return result


def identity(call):
    db, data = call.db, call.data
    missing = Problem('not_found', 'check the object address', 404)
    if 'space_id' in data:
        ref = data['space_id']
        obj = interiors.inside(db, call.actor, ref)
        if obj is None:
            raise missing
    elif 'mark' in data:
        obj = int(data['mark'].split(':')[-1], 16)
        if data['mark'] != mark(call, obj):
            raise missing
    else:
        obj = data.get('member_id', data.get('object_id'))
    result = dict(object_id=obj, mark=mark(call, obj))
    description = db.execute('''SELECT bio_id,body_bytes,actor,created_at FROM current_selection d
                                JOIN selection_history c ON c.event_id=d.bio_id JOIN events e ON e.id=d.bio_id
                                WHERE d.subject_id=?''', (obj,)).fetchone()
    if description:
        event, size, author, written = description
        result['description'] = dict(author_id=author, written_at=written, body=originals.Span(event, 0, size))
    if db.execute('SELECT 1 FROM members WHERE id=?', (obj,)).fetchone():
        return result | dict(member_id=obj)
    if 'member_id' in data:
        raise missing
    if not db.execute('SELECT 1 FROM custody WHERE id=?', (obj,)).fetchone():
        raise missing
    held = db.execute(f'SELECT {PROPERTIES} FROM {OBJECTS} WHERE o.id=? AND o.holder=?',
                      (obj, call.actor)).fetchone()
    if held:
        result['held'] = properties(held) | wallet(db, obj)
    row = db.execute('''SELECT space_id FROM spaces JOIN space_members USING(space_id)
                        WHERE interior_of=? AND member_id=? ORDER BY space_id LIMIT 1''', (obj, call.actor)).fetchone()
    if row:
        result['space_id'] = row[0]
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
                k.peer_id=?2) LIMIT ?''',
            (call.data['release_id'], call.actor))
    return call.page(call.db, '''SELECT k.release_id seq,k.*,e.actor issuer,f.object_id,'live' state
        FROM key_offers k JOIN events e ON e.id=k.release_id JOIN fastenings f USING(key_id)
        WHERE (k.key_id IN (SELECT id FROM custody WHERE holder=?1) OR
              k.peer_id=?1)
        AND (?2=0 OR k.release_id<?2) ORDER BY k.release_id DESC LIMIT ?''', (call.actor, call.data['before']))


def movements(call, subject):
    # Read only the resident's own receipts, never infer a route from present custody.
    if subject == call.actor:
        # Acquiring a passage alone does not begin a stay.
        moved = f'''action IN ({ACTION['create-space']},{ACTION['leave-space']})
            OR (action={ACTION['enter-space']} AND id=result->>'membership_id')
            OR (action={ACTION['join']} AND result->>'space_id' IS NOT NULL)'''
    else:
        # A fastening can move just the key. Letters may move several subjects at once.
        moved = f'''(action IN ({ACTION['give-object']},{ACTION['place-object']},{ACTION['take-object']},
                    {ACTION['refuse-object']},
                    {ACTION['invite']},{ACTION['revoke-invite']},{ACTION['decline-invite']},{ACTION['join']})
                    AND result->>'object_id'=?2)
            OR (action ={ACTION['create-object']} AND id=?2)
            OR (action={ACTION['open-interior']} AND result->>'authority_id'=?2)
            OR (action IN ({ACTION['fix-object']},{ACTION['unfix-object']}) AND
                (result->>'key_id'=?2 OR (object_id=?2 AND
                 (result->>'place' OR result->>'take' OR result->>'recipient_id' IS NOT NULL))))
            OR (action={ACTION['send']} AND ?2 IN (SELECT value FROM json_each(result,'$.object_ids')))'''
    order, compare = ('ASC', '>') if call.data.get('oldest') else ('DESC', '<')
    result = call.page(call.db, f'''SELECT id event_id,created_at at,action,result->>'space_id' space_id,
            coalesce(result->>'recipient_id',result->>'member_id') member_id,result->>'message_id' message_id
            FROM events WHERE actor=?1 AND (?3=0 OR sequence{compare}(
                SELECT sequence FROM events WHERE id=?3 AND actor=?1)) AND ({moved}) ORDER BY sequence {order} LIMIT ?''',
            (call.actor, subject, call.data['before']), cursor='event_id')
    for item in result['items']:
        item['action'] = ACTIONS[item['action']]
        if item['action'] in ('place-object', 'take-object') and not item['message_id'] and not item['space_id']:
            from .store import destination_at
            item['space_id'] = destination_at(call.db, item['event_id'])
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
    before = data['before']
    if call.action == 'key-offers':
        return key_offers(call)
    if call.action == 'objects':
        space = call.guild['entry_s'] if data.get('hall') else data.get('space_id')
        if data.get('hall') and not space:
            raise Problem('not_found', 'no shared destination; choose a space', 404)
        if space:
            interiors.inside(db, call.actor, space)
        location = 'o.space_id' if space else 'o.holder'
        keyword = data.get('keyword')
        sql = f'''SELECT o.id seq,o.id object_id,(SELECT min(space_id) FROM spaces WHERE interior_of=o.id
                  AND space_id IN ({rights.KNOWN})) space_id,{PROPERTIES},d.bio_id,
            EXISTS(SELECT 1 FROM fixed WHERE object_id=o.id) fixed
            FROM {OBJECTS}
            LEFT JOIN current_selection d ON d.subject_id=o.id
            WHERE {location}=? AND (?=0 OR o.id<?) ORDER BY o.id DESC'''
        rows = db.execute(sql, (call.actor, space or call.actor, before, before))

        def match(row):
            if keyword and (not row['bio_id'] or originals.find(db, row['bio_id'], keyword) < 0):
                return None
            item = properties(row)
            item.pop('bio_id', None)
            item['fixed'] = bool(item['fixed'])
            if not space:
                item.update(wallet(db, item['object_id']))
            item['mark'] = mark(call, item['object_id'])
            return item

        return originals.matching_page(rows, match, limit=page_size(data))
