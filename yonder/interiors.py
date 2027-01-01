"""Being able to carry a place, visit it and invite others are three independent facts."""
from . import custody, references, rights
from .codes import ACTION
from .custody import At, Move
from .store import FORBIDDEN, Problem, object_mark
from .transaction import Source


def inside(db, actor, space):
    row = db.execute('''SELECT space_id FROM space_members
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


def create(call, space, event):
    call.db.execute('INSERT INTO spaces VALUES (?,?,?,0,?)',
                    (space, call.data.get('title', ''), call.actor, call.actor))
    rights.issue(call.db, call.actor, space, call.actor, 'enter', event)
    rights.issue(call.db, call.actor, space, space, 'display', event, via=True)


def arrive(call, space, event):
    db, actor = call.db, call.actor
    db.execute('INSERT INTO stays VALUES (?,?,?,?,NULL)', (space, actor, event, call.now))
    db.changed(Source.SPACE, space)
    return event


def check_arrival(db, space, issuer, obj, ticket):
    """Check authority when the invitation creates the new subject, not at binding."""
    passage = db.execute('SELECT acquire FROM passages WHERE bearer=? AND space_id=?', (obj, space)).fetchone()
    if ticket:
        if not passage or passage[0]:
            raise Problem(*FORBIDDEN)
    elif not passage or not passage[0]:
        authorize(db, issuer, space, 'invite')


def acquire(db, actor, ref, obj, event, issuer=None):
    origin = rights.redeem(db, ref, obj, event) or issuer
    if not origin:
        raise Problem(*FORBIDDEN)
    rights.issue(db, origin, ref, actor, 'enter', event)


def admit(call, invitation, event):
    row = call.db.execute('''SELECT i.destination_s,json_extract(e.result,'$.ticket') FROM invitations i
                             JOIN events e ON e.id=i.issued_event
                             WHERE i.id=? AND i.destination_s IS NOT NULL''', (invitation,)).fetchone()
    if not row:
        return {}
    return enter_invitation(call, event, *row)


def enter_invitation(call, event, space, ticket):
    # Entry was granted at birth. Binding cannot depend on the issuer's later rights.
    arrive(call, space, event)
    return dict(space_id=space, ticket=True) if ticket else dict(space_id=space)


def require_held(db, actor, obj):
    if not db.execute('SELECT 1 FROM custody WHERE id=? AND holder=?', (obj, actor)).fetchone():
        raise Problem(*FORBIDDEN)


def target(db, actor, data):
    if data.get('shared'):
        return data['space_id']
    if 'via_space_id' in data:
        inside(db, actor, data['via_space_id'])
        return data['via_space_id']
    if 'member_id' in data:
        bearer = data['member_id']
        if not db.execute('SELECT 1 FROM identities JOIN spaces ON space_id=id WHERE id=?', (bearer,)).fetchone():
            raise Problem(*FORBIDDEN)
    else:
        bearer = data['object_id']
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
                        AND EXISTS (SELECT 1 FROM spaces WHERE space_id=? AND shared)
                        ORDER BY id DESC LIMIT 1''', (ACTION['transfer-grant'], space, space)).fetchone()
    return row[0] if row else None


def consent(call, space):
    # Only the latest instruction of each present holder during this mandate counts.
    # Leaving never triggers a transfer. The final signature does.
    db, data = call.db, call.data
    since = shared_since(db, space)
    if not since or data['shared_since'] != since:
        raise Problem(*FORBIDDEN)
    nominee = target(db, call.actor, data)
    pending = db.execute('''SELECT 1 FROM space_members s WHERE space_id=? AND member_id<>?
        AND (SELECT e.result->>'member_id' FROM events e WHERE e.action=? AND e.object_id=s.space_id
             AND e.actor=s.member_id AND e.id>max(?,s.membership_id) ORDER BY e.id DESC LIMIT 1) IS NOT ? LIMIT 1''',
                         (space, call.actor, ACTION['transfer-grant'], since, nominee)).fetchone()
    moved = not pending
    if moved:
        db.execute('UPDATE spaces SET shared=0,authority_id=? WHERE space_id=?', (nominee, space))
    return space, data | dict(transferred=moved)


def mutate(call, event):
    db, actor, data = call.db, call.actor, call.data
    ref = data['space_id']
    if call.action in ('place-reference', 'take-reference'):
        return display(call, event, ref)
    if call.action in ('grant-entry', 'transfer-grant'):
        authorize(db, actor, ref)
        # Independent grants never authorize seizing or transferring another mandate.
        if call.action == 'transfer-grant' and (ref == actor or not db.execute(
                f'SELECT 1 FROM ({rights.PRIMARY}) WHERE space_id=?2', (actor, ref)).fetchone()):
            raise Problem(*FORBIDDEN)
        if 'shared_since' in data:
            return consent(call, ref)
        bearer = target(db, actor, data)
        if call.action == 'transfer-grant':
            # A unilateral transfer needs exclusive authority.
            moved = db.execute('''UPDATE spaces SET authority_id=?,shared=? WHERE space_id=?
                                  AND NOT shared AND (authority_id<>? OR ?)''',
                               (bearer, bool(data.get('shared')), ref, bearer, bool(data.get('shared'))))
            if not moved.rowcount:
                raise Problem(*FORBIDDEN)
        else:
            permission = data.get('right', 'enter')
            if data.get('acquire') and permission != 'enter':
                raise Problem('invalid_fields', 'only entry grants can be redeemed')
            rights.issue(db, actor, ref, bearer, permission, event, data.get('acquire', False), via='via_space_id' in data)
        return ref, data

    bearer = data.get('object_id', actor)
    if 'object_id' in data:
        require_held(db, actor, bearer)
    acquiring = data.get('acquire_only', False)
    if not acquiring and db.execute('SELECT 1 FROM space_members WHERE space_id=? AND member_id=?',
                                    (ref, actor)).fetchone():
        raise Problem('already_inside', 'already visiting', 409)
    if ref == actor and bearer == actor and not acquiring:
        return ref, data | dict(acquired=False, membership_id=arrive(call, ref, event))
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
    if not acquiring:
        receipt['membership_id'] = arrive(call, ref, event)
    if passage[0]:
        acquire(db, actor, ref, bearer, event)
    return ref, receipt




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
            CASE WHEN NOT shared AND authority_id<>?1 THEN authority_id END object_id,
            shared FROM ({rights.MANAGED}) a
            WHERE (?2=0 OR a.space_id<?2) AND (?3 IS NULL OR authority_id=?3) GROUP BY a.space_id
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
        if peer == actor or not db.execute('SELECT 1 FROM identities JOIN spaces ON space_id=id WHERE id=?', (peer,)).fetchone():
            raise Problem('invalid_recipient', 'choose another resident')
        change = Move(obj, At(holder=actor), At(holder=peer))
    elif call.action == 'refuse-object':
        change, receipt = custody.refusal(db, obj, letter, actor)
        data = data | receipt
    elif letter is not None:
        change = custody.parcel(db, obj, letter, actor).collect(actor)
    else:
        space = data.get('space_id', call.guild['host_u'])
        inside(db, actor, space)
        row = db.execute('''SELECT o.message_id FROM custody o JOIN floor f USING(id)
                            WHERE id=? AND f.space_id=?''', (obj, space)).fetchone()
        if not row:
            raise Problem(*FORBIDDEN)
        change = (custody.parcel(db, obj, row[0], actor).collect(actor) if row[0]
                  else Move(obj, At.inside(db, space), At(holder=actor)))
    change.apply(db, event)
    return obj, data
