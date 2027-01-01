"""Possession, movement, creation and deposits into ordinary O."""
from . import interiors, originals, profiles, rights
from .codes import ACTION, ACTIONS
from .custody import At, Move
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
    rights.require_payment(call.db, call.actor, source)
    return source


def create(call, event, obj=None):
    obj = obj or event
    transfer(call.db, event, 'create', obj, call.actor, USED, CREATE_G, actor=call.actor)
    call.db.execute('INSERT INTO custody(id,holder,changed_event) VALUES (?,?,?)', (obj, call.actor, event))


def open_interior(call, event, mint=create, spend=transfer):
    combined = call.action == 'create-space'
    obj = event if combined else call.data['object_id']
    if combined:
        mint(call, event)
    else:
        interiors.require_held(call.db, call.actor, obj)
        if call.db.execute('SELECT 1 FROM spaces WHERE space_id=?', (obj,)).fetchone():
            raise Problem('already_interior', 'this object already has an interior', 409)
    spend(call.db, event, 'interior', obj, call.actor, USED, CREATE_G, actor=call.actor)
    interiors.create(call, obj, event)
    result = dict(object_id=obj, space_id=obj, authority_id=call.actor, cost_g=CREATE_G * (1 + combined))
    return obj, result


def offer_key(call, event):
    db, actor, data = call.db, call.actor, call.data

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


def release(call, obj, dock, space, event):
    db, actor, data = call.db, call.actor, call.data
    holder, key = actor, None
    recipient = data.get('recipient_id')
    if recipient is not None:
        if 'release_id' in data:
            row = db.execute('''SELECT e.actor,o.key_id FROM key_offers o JOIN events e ON e.id=o.release_id
                                WHERE release_id=? AND e.object_id=? AND peer_id=? AND recipient_id=?''',
                             (data['release_id'], obj, actor, recipient)).fetchone()
            if not row:
                raise Problem(*FORBIDDEN)
            holder, key = row
        elif recipient == actor or not db.execute('SELECT 1 FROM members WHERE id=?', (recipient,)).fetchone():
            raise Problem('invalid_recipient', 'choose another resident or take the object')
    grant = db.execute('''SELECT subject,via FROM effective_rights WHERE resource=? AND member_id=? AND permission='unfix'
        AND (? IS NULL OR subject=? AND NOT via) ORDER BY (subject=? AND NOT via) DESC,seq LIMIT 1''',
        (obj, holder, key, key, dock)).fetchone()
    if not grant or not db.execute('UPDATE locks SET locked=0 WHERE object_id=? AND locked', (obj,)).rowcount:
        raise Problem(*FORBIDDEN)
    if recipient is not None or data.get('take'):
        Move(obj, At.inside(db, space), At(holder=recipient or actor)).apply(db, event)
    subject, via = grant
    if not via and subject == dock:
        Move(dock, At(holder=holder), At(attached=obj)).apply(db, event)
    db.execute('DELETE FROM key_offers WHERE release_id IN (SELECT id FROM events WHERE object_id=?)', (obj,))
    evidence = dict(issuer=holder) if holder != actor else {}
    if not via and subject != holder:
        evidence['key_id'] = subject
    return evidence

def fastening(call, event, mint=create):
    db, actor, data = call.db, call.actor, call.data
    obj, space = data['object_id'], data.get('space_id')
    if call.action == 'unfix-object':
        # The key authorizes release, not a visit or knowledge of the location.
        if 'space_id' not in data:
            location = db.execute('SELECT coalesce(holder,space_id) FROM custody WHERE id=?', (obj,)).fetchone()
            space = location and location[0]
    else:
        space = interiors.destination(db, data)
        interiors.inside(db, actor, space)
        # Fastening extracts the object from the local message without taking it home.
        if row := db.execute('''SELECT o.message_id,o.changed_event FROM custody o JOIN space_letters m USING(message_id)
                                WHERE o.id=? AND m.space_id=? AND o.changed_event=o.message_id''', (obj, space)).fetchone():
            Move(obj, At(letter=row[0]), At.inside(db, space), row[1]).apply(db, event)
    row = db.execute('''SELECT dock_key FROM custody LEFT JOIN locks ON id=object_id
                        WHERE id=? AND coalesce(holder,space_id)=?''', (obj, space)).fetchone()
    if not row:
        raise Problem(*FORBIDDEN)
    key, = row
    cost = 0
    if call.action == 'unfix-object':
        if not key:
            raise Problem(*FORBIDDEN)
        return obj, data | release(call, obj, key, space, event) | dict(cost_g=0)
    elif key is None:
        mint(call, event)
        key, cost = event, CREATE_G
        db.execute('INSERT INTO locks VALUES (?,?,1)', (obj, key))
        rights.issue(db, actor, obj, key, 'unfix', event)
    else:
        if not db.execute('UPDATE locks SET locked=1 WHERE object_id=? AND NOT locked', (obj,)).rowcount:
            raise Problem(*FORBIDDEN)
        if db.execute('SELECT 1 FROM custody WHERE id=? AND attached_to=?', (key, obj)).fetchone():
            Move(key, At(attached=obj), At(holder=actor)).apply(db, event)
    return obj, data | dict(key_id=key, cost_g=cost)


def deposit(call, event, invite):
    obj = call.data.get('object_id')
    if destination := call.data.get('space_id'):
        interiors.check_arrival(call.db, destination, call.actor, obj, call.data.get('ticket'))
        if not call.data.get('ticket'):
            interiors.acquire(call.db, event, destination, obj, event, call.actor)
    source = payer(call)
    fee = invite_fee(call.guild['daily_g'])
    transfer(call.db, event, 'invite', event, source, USED, fee, actor=call.actor)
    result = dict(member_id=event, cost_g=fee, invite_days=INVITE_DAYS)
    if obj:
        Move(obj, At(holder=call.actor), At(holder=event)).apply(call.db, event)
        result['object_id'] = obj
    result.update({k: call.data[k] for k in ('space_id', 'outside', 'ticket') if k in call.data})
    if source != call.actor:
        result['source_id'] = source
    return result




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
    if action in ('open-interior', 'create-space'):
        return open_interior(call, event)
    if action == 'offer-key':
        return offer_key(call, event)
    if action in ('fix-object', 'unfix-object'):
        return fastening(call, event)
    return interiors.move(call, event)


# Use the same facts for a held object's detail and the list of possessions.
PROPERTIES = '''f.key_id, k.object_id unlocks_id,
    CASE WHEN o.holder IS NOT NULL THEN (SELECT count(*) FROM live_grants WHERE permission='grant' AND NOT via AND subject=o.id) END grant_count,
    CASE WHEN o.holder IS NOT NULL THEN (SELECT count(*) FROM passages WHERE bearer=o.id) END passage_count'''
OBJECTS = '''custody o
    LEFT JOIN (SELECT object_id,dock_key key_id FROM locks) f ON f.object_id=o.id
    LEFT JOIN (SELECT key_id,min(object_id) object_id FROM fastenings GROUP BY key_id) k ON k.key_id=o.id'''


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
    result = interiors.outside(db, call.actor, obj) | dict(object_id=obj, mark=mark(call, obj))
    description = db.execute('''SELECT bio_id,body_bytes,actor,created_at FROM current_selection d
                                JOIN selection_history c ON c.event_id=d.bio_id JOIN events e ON e.id=d.bio_id
                                WHERE d.subject_id=?''', (obj,)).fetchone()
    if description:
        event, size, author, written = description
        result['description'] = dict(author_id=author, written_at=written, body=originals.Span(event, 0, size))
    if db.execute('SELECT 1 FROM identities JOIN spaces ON space_id=id WHERE id=?', (obj,)).fetchone():
        return result | dict(member_id=obj, space_id=obj)
    if 'member_id' in data:
        raise missing
    if not db.execute('SELECT 1 FROM custody WHERE id=?', (obj,)).fetchone():
        raise missing
    held = db.execute(f'SELECT {PROPERTIES} FROM {OBJECTS} WHERE o.id=? AND o.holder=?',
                      (obj, call.actor)).fetchone()
    if held:
        result['held'] = properties(held) | wallet(db, obj)
    if db.execute('SELECT 1 FROM spaces WHERE space_id=?', (obj,)).fetchone():
        result['space_id'] = obj
    return result


def key_offers(call):
    # A past act stays legible to its actors, not to a nominee who never took part.
    # Neither this projection nor a live offer discloses the location to the issuer.
    if 'release_id' in call.data:
        return call.page(call.db, f'''SELECT e.id seq,e.id release_id,e.actor issuer,e.object_id,
                json_extract(e.result,'$.key_id') key_id,json_extract(e.result,'$.peer_id') peer_id,
                json_extract(e.result,'$.recipient_id') recipient_id,
                CASE WHEN k.release_id IS NOT NULL THEN 'live' WHEN t.action={ACTION['unfix-object']} THEN 'delivered'
                     ELSE 'ended' END state
            FROM events e LEFT JOIN key_offers k ON k.release_id=e.id
            LEFT JOIN events t ON t.action={ACTION['unfix-object']} AND json_extract(t.result,'$.release_id')=e.id
            WHERE e.id=?1 AND e.action={ACTION['offer-key']} AND (e.actor=?2 OR t.actor=?2 OR
                e.result->>'peer_id'=?2) LIMIT ?''',
            (call.data['release_id'], call.actor))
    return call.page(call.db, '''SELECT k.release_id seq,k.*,e.actor issuer,f.object_id,'live' state
        FROM key_offers k JOIN events e ON e.id=k.release_id JOIN fastenings f ON f.key_id=k.key_id AND f.object_id=e.object_id
        WHERE (k.key_id IN (SELECT id FROM custody WHERE holder=?1) OR
              k.peer_id=?1)
        AND (?2=0 OR k.release_id<?2) ORDER BY k.release_id DESC LIMIT ?''', (call.actor, call.data['before']))


def movements(call, subject):
    # Project only the subject's facts. Neither a message nor a holder's other property is opened.
    if call.db.execute('SELECT 1 FROM identities WHERE id=?', (subject,)).fetchone():
        if subject != call.actor:
            raise Problem(*FORBIDDEN)
        # U has no physical position or movement history.
        return dict(items=[], next_before=None)
    from .experience import MOVEMENTS
    source = MOVEMENTS.replace(':actor', '?3') + ' AND o.id=?1'
    args = (subject, call.data['before'], call.actor)
    order, compare = ('ASC', '>') if call.data.get('oldest') else ('DESC', '<')
    result = call.page(call.db, f'''SELECT * FROM ({source})
            WHERE (?2=0 OR sequence{compare}(SELECT sequence FROM events WHERE id=?2))
            ORDER BY sequence {order} LIMIT ?''', args, cursor='event_id')
    for item in result['items']:
        item['action'] = ACTIONS[item['action']]
        item.pop('sequence')
        item.pop('subject', None)
        for field in list(item):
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
        space = interiors.destination(db, data) if data.get('hall') else data.get('space_id')
        if space:
            interiors.inside(db, call.actor, space)
        location = 'fplace.space_id' if space else 'o.holder'
        at_place = 'JOIN floor fplace ON fplace.id=o.id' if space else ''
        keyword = data.get('keyword')
        sql = f'''SELECT o.id seq,o.id object_id,(SELECT space_id FROM spaces WHERE space_id=o.id) space_id,{PROPERTIES},d.bio_id,
            EXISTS(SELECT 1 FROM fixed WHERE object_id=o.id) fixed
            FROM {OBJECTS} {at_place}
            LEFT JOIN current_selection d ON d.subject_id=o.id
            WHERE {location}=? AND (?=0 OR o.id<?) ORDER BY o.id DESC'''
        rows = db.execute(sql, (space or call.actor, before, before))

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
