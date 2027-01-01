"""Being able to carry a place, visit it and invite others are three independent facts."""
from . import custody, references, rights
from .codes import ACTION
from .custody import At, Move
from .store import FORBIDDEN, Problem, object_mark
from .transaction import Source


def inside(db, actor, space):
    row = db.execute('''SELECT interior_of FROM spaces JOIN space_members USING(space_id)
                        WHERE member_id=? AND space_id=?''', (actor, space)).fetchone()
    if not row:
        raise Problem(*FORBIDDEN)
    return row[0]


def can_grant(db, actor, space):
    return db.execute(f'SELECT 1 FROM ({rights.MANAGED}) WHERE space_id=?2', (actor, space)).fetchone() is not None


def authorize(db, actor, space, permission=None):
    if permission and db.execute(f'SELECT 1 FROM ({rights.EFFECTIVE}) WHERE resource=?2 AND permission=?3',
                                 (actor, space, permission)).fetchone():
        return
    if not can_grant(db, actor, space):
        raise Problem(*FORBIDDEN)


def describe(call, space):
    result = dict(can_grant=can_grant(call.db, call.actor, space))
    if since := shared_since(call.db, space):
        result['shared_since'] = since
    if obj := inside(call.db, call.actor, space):
        result.update(object_id=obj, mark=object_mark(call.guild['node_id'], call.guild['guild_id'], obj))
    return result


def create(call, space, authority, exterior=None):
    call.db.execute('INSERT INTO spaces VALUES (?,?,?,?)',
                    (space, call.data.get('title', ''), exterior or call.actor, authority))
    rights.issue(call.db, call.actor, space, call.actor, 'enter', space)
    rights.issue(call.db, call.actor, space, space, 'display', space)


def arrive(call, space, event, residential=False):
    db, actor = call.db, call.actor
    db.execute('INSERT INTO stays VALUES (?,?,?,?,?,NULL)', (space, actor, event, call.now, residential))
    db.changed(Source.SPACE, space)
    return event


def check_arrival(db, space, issuer, obj, ticket):
    """The same promise must be possible at deposit and at collection.
    A reusable ticket alone can never produce a personal grant."""
    passage = db.execute('SELECT acquire FROM passages WHERE bearer=? AND space_id=?', (obj, space)).fetchone()
    if ticket:
        if not passage or passage[0]:
            raise Problem(*FORBIDDEN)
    elif not passage or not passage[0]:
        authorize(db, issuer, space, 'invite')


def acquire(db, actor, ref, obj, event, issuer=None):
    origin = rights.consume(db, ref, obj, 'enter', event, redeem=True) or issuer
    if not origin:
        raise Problem(*FORBIDDEN)
    rights.issue(db, origin, ref, actor, 'enter', event)


def admit(call, invitation, event, obj):
    # The immutable deposit receipt records which promise was made. A resident
    # may also have deposited a ticket *with* a separate permanent grant.
    row = call.db.execute('''SELECT i.destination_s,i.issuer,json_extract(e.result,'$.ticket') FROM invitations i
                             JOIN events e ON e.id=i.issued_event
                             WHERE i.id=? AND i.destination_s IS NOT NULL''', (invitation,)).fetchone()
    if not row:
        return {}
    space, issuer, ticket = row
    return enter_invitation(call, event, obj, space, issuer, ticket)


def enter_invitation(call, event, obj, space, issuer, ticket):
    check_arrival(call.db, space, issuer, obj, ticket)
    if not ticket:
        acquire(call.db, call.actor, space, obj, event, issuer)
    arrive(call, space, event, not ticket)
    return dict(space_id=space, ticket=True) if ticket else dict(space_id=space)


def require_held(db, actor, obj):
    if not db.execute('SELECT 1 FROM custody WHERE id=? AND holder=?', (obj, actor)).fetchone():
        raise Problem(*FORBIDDEN)


def target(db, actor, data):
    if data.get('shared'):
        return data['space_id']
    if 'via_space_id' in data:
        if not data.get('revoke'):
            inside(db, actor, data['via_space_id'])
        return data['via_space_id']
    if 'member_id' in data:
        bearer = data['member_id']
        if not db.execute('SELECT 1 FROM members WHERE id=?', (bearer,)).fetchone():
            raise Problem(*FORBIDDEN)
    else:
        bearer = data['object_id']
        if not data.get('revoke'):
            require_held(db, actor, bearer)
    return bearer


def check_display(call):
    db, space = call.db, call.data['space_id']
    frame = call.data['reference']
    match = references.PLACEMENT.fullmatch(frame.encode())
    if not match:
        raise Problem(*references.INVALID)
    ref = references.from_frame(match)
    origin = call.guild['node_id'], call.guild['guild_id']
    if not rights.visible(db, call.actor, ref, origin):
        raise Problem(*references.INVALID)
    if call.action == 'place-reference' and ref.kind in 'ZUDQFMV':
        references.check(call, frame)


def display(call, event, space, check=check_display):
    db, frame = call.db, call.data['reference']
    inside(db, call.actor, space)
    authorize(db, call.actor, space, 'display')
    check(call)
    if call.action == 'place-reference':
        if not db.execute('''INSERT INTO placements VALUES (?,?,?) ON CONFLICT(space_id,reference) DO NOTHING''',
                          (event, space, frame)).rowcount:
            raise Problem('already_displayed', 'this reference is already here', 409)
    elif not db.execute('DELETE FROM placements WHERE space_id=? AND reference=?', (space, frame)).rowcount:
        raise Problem('not_found', 'check current displays', 404)
    return space, call.data


def shared_since(db, space):
    row = db.execute('''SELECT id FROM events WHERE action=? AND object_id=? AND result->>'shared'
                        AND EXISTS (SELECT 1 FROM spaces WHERE space_id=? AND authority_id=space_id)
                        ORDER BY id DESC LIMIT 1''', (ACTION['transfer-grant'], space, space)).fetchone()
    return row[0] if row else None


def consent(call, space):
    # Only the latest instruction of each present holder during this mandate counts.
    # Leaving or withdrawing never triggers a transfer. The final signature does.
    db, data = call.db, call.data
    since = shared_since(db, space)
    if not since or data['shared_since'] != since:
        raise Problem(*FORBIDDEN)
    nominee = data.get('member_id')
    if nominee is not None:
        target(db, call.actor, data)
    pending = db.execute('''SELECT 1 FROM space_members s WHERE space_id=? AND member_id<>?
        AND (SELECT e.result->>'member_id' FROM events e WHERE e.action=? AND e.object_id=s.space_id
             AND e.actor=s.member_id AND e.id>max(?,s.membership_id) ORDER BY e.id DESC LIMIT 1) IS NOT ? LIMIT 1''',
                         (space, call.actor, ACTION['transfer-grant'], since, nominee)).fetchone()
    moved = nominee is not None and not pending
    if moved:
        db.execute('UPDATE spaces SET authority_id=? WHERE space_id=?', (nominee, space))
    return space, data | dict(transferred=moved)


def mutate(call, event):
    db, actor, data = call.db, call.actor, call.data
    if call.action == 'create-space':
        # A place without a movable exterior needs no new object or payment.
        create(call, event, actor)
        arrive(call, event, event)
        return event, dict(space_id=event, membership_id=event, authority_id=actor)
    ref = data['space_id']
    if call.action in ('place-reference', 'take-reference'):
        return display(call, event, ref)
    if call.action in ('grant-entry', 'transfer-grant'):
        authorize(db, actor, ref)
        if 'shared_since' in data:
            return consent(call, ref)
        bearer = target(db, actor, data)
        if call.action == 'transfer-grant':
            # A unilateral transfer needs exclusive authority.
            moved = db.execute('''UPDATE spaces SET authority_id=? WHERE space_id=?
                                  AND authority_id<>space_id AND authority_id<>?''', (bearer, ref, bearer))
            if not moved.rowcount:
                raise Problem(*FORBIDDEN)
        else:
            permission = data.get('right', 'enter')
            if data.get('acquire') and (permission != 'enter' or data.get('revoke')):
                raise Problem('invalid_fields', 'only new entry grants can be redeemed')
            if data.get('revoke'):
                if not rights.consume(db, ref, bearer, permission, event):
                    raise Problem(*FORBIDDEN)
            else:
                rights.issue(db, actor, ref, bearer, permission, event, data.get('acquire', False))
        return ref, data

    bearer = data.get('object_id', actor)
    if 'object_id' in data:
        require_held(db, actor, bearer)
    acquiring = data.get('acquire_only', False)
    reside = data.get('reside', False)
    stay = None if acquiring else db.execute('''SELECT membership_id,residential FROM space_members
        WHERE space_id=? AND member_id=?''', (ref, actor)).fetchone()
    if stay and stay['residential'] == reside:
        raise Problem('already_inside', 'already in this mode', 409)
    if stay and not reside:
        # Releasing a physical edge needs no new grant, even if the ticket moved.
        return change_mode(db, ref, stay['membership_id'], data)
    # Prefer a personal grant, then the first uninterrupted stay. A portable
    # mandate is never used implicitly, even if it is the only possible route.
    passage = db.execute(f'''SELECT acquire,bearer FROM ({rights.ROUTES}) WHERE space_id=?2
        AND (bearer=?3 OR (?3=?1 AND via_space_id IS NOT NULL))
        ORDER BY bearer=?3 DESC,bearer LIMIT 1''', (actor, ref, bearer)).fetchone()
    if not passage or (acquiring and not passage[0]):
        raise Problem(*FORBIDDEN)
    receipt = data | dict(acquired=bool(passage[0]))
    if passage['bearer'] != bearer:
        receipt['via_space_id'] = passage['bearer']
    if stay:
        # Changing mode does not redeem an invitation or start another stay.
        return change_mode(db, ref, stay['membership_id'], receipt)
    if not acquiring:
        receipt['membership_id'] = arrive(call, ref, event, reside)
    if passage[0]:
        acquire(db, actor, ref, bearer, event)
    return ref, receipt


def change_mode(db, ref, membership_id, data):
    db.execute('UPDATE stays SET residential=? WHERE space_id=? AND membership_id=?',
               (data.get('reside', False), ref, membership_id))
    return ref, data | dict(acquired=False, membership_id=membership_id)


def query(call):
    before = call.data['before']
    if call.action == 'displays':
        space = call.data['space_id']
        inside(call.db, call.actor, space)
        from . import originals
        from .parameters import page_size
        rows = call.db.execute('''SELECT d.seq,d.reference,e.actor member_id FROM placements d JOIN events e ON e.id=d.seq
            WHERE d.space_id=? AND (?=0 OR d.seq<?) ORDER BY d.seq DESC''', (space, before, before))
        origin = call.guild['node_id'], call.guild['guild_id']

        def visible(row):
            ref = references.from_frame(references.PLACEMENT.fullmatch(row['reference'].encode()))
            if rights.visible(call.db, call.actor, ref, origin):
                return dict(row)

        return originals.matching_page(rows, visible, limit=page_size(call.data))
    obj = call.data.get('object_id')
    if obj is not None:
        require_held(call.db, call.actor, obj)
    args = call.actor, before, obj
    if call.action == 'authorities':
        result = call.page(call.db, f'''SELECT a.space_id seq,a.space_id,a.title,
            CASE WHEN authority_id NOT IN (?1,a.space_id) THEN authority_id END object_id,
            authority_id=a.space_id shared FROM ({rights.MANAGED}) a
            WHERE (?2=0 OR a.space_id<?2) AND (?3 IS NULL OR authority_id=?3)
            ORDER BY a.space_id DESC LIMIT ?''', args)
        for row in result['items']:
            row['shared'] = bool(row['shared'])
        return result
    result = call.page(call.db, f'''SELECT seq,space_id,title,acquire,
        CASE WHEN via_space_id IS NULL THEN nullif(bearer,?1) END object_id,via_space_id FROM ({rights.ROUTES})
        WHERE (?2=0 OR seq<?2) AND (?3 IS NULL OR bearer=?3) ORDER BY seq DESC LIMIT ?''', args)
    for row in result['items']:
        row['acquire'] = bool(row['acquire'])
        if row['via_space_id'] is None:
            del row['via_space_id']
    return result


def move(call, event):
    db, actor, data = call.db, call.actor, call.data
    obj, letter = data['object_id'], data.get('message_id')
    if call.action == 'give-object':
        peer = data['member_id']
        if peer == actor or not db.execute('SELECT 1 FROM members WHERE id=?', (peer,)).fetchone():
            raise Problem('invalid_recipient', 'choose another resident')
        change = Move(obj, At(holder=actor), At(holder=peer))
    elif call.action == 'refuse-object':
        change, receipt = custody.refusal(db, obj, letter, actor)
        data = data | receipt
    elif letter is not None:
        change = custody.parcel(db, obj, letter).collect(actor)
    else:
        space = data.get('space_id', call.guild['entry_s'])
        inside(db, actor, space)
        hand, floor = At(holder=actor), At(space=space)
        change = Move(obj, hand, floor) if call.action == 'place-object' else Move(obj, floor, hand)
    change.apply(db, event)
    return obj, data
