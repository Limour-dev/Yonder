"""Access follows rights, never visits. Grant authority and custody are independent."""
from . import custody, references, rights
from .custody import At, Move
from .store import FORBIDDEN, Problem, object_mark


def destination(db, data):
    from .store import public_stream
    return data.get('space_id') or public_stream(db)

def inside(db, actor, space):
    row = db.execute('''SELECT space_id FROM accessible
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


def outside(db, actor, obj):
    row = db.execute('SELECT holder,space_id,message_id,attached_to FROM custody WHERE id=?', (obj,)).fetchone()
    if not row:
        return {}  # U has no physical location.
    holder, space, letter, attached = row
    if letter:
        visible = db.execute('''SELECT 1 FROM readable_letters WHERE reader=?1 AND message_id=?2
            UNION ALL SELECT 1 FROM readable_space_letters WHERE reader=?1 AND message_id=?2''', (actor, letter)).fetchone()
        return dict(in_transit=True, message_id=letter) if visible else dict(in_transit=True)
    if attached:
        return dict(attached_to=attached)
    can_enter = db.execute('SELECT 1 FROM accessible WHERE member_id=? AND space_id=?', (actor, space or holder)).fetchone()
    if holder and not can_enter:
        return {}  # Knowing the mark is not a pass to someone's possessions.
    return (dict(holder_id=holder) if holder else dict(outside_space_id=space)) | dict(can_enter_outside=bool(can_enter))

def describe(call, space):
    result = outside(call.db, call.actor, space) | dict(can_grant=can_grant(call.db, call.actor, space))
    if obj := inside(call.db, call.actor, space):
        result.update(object_id=obj, mark=object_mark(call.guild['node_id'], call.guild['guild_id'], obj))
    return result


def create(call, space, event):
    call.db.execute('INSERT INTO spaces VALUES (?,?,?)', (space, call.data.get('title', ''), call.actor))
    for permission in ('enter', 'grant'):
        rights.issue(call.db, call.actor, space, call.actor, permission, event)
    rights.issue(call.db, call.actor, space, space, 'display', event, via=True)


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


def transfer(call, event, ref, bearer):
    db, actor, data = call.db, call.actor, call.data
    # Choose one of my mandates, not every mandate over this resource.
    if 'from_object_id' in data and 'from_space_id' in data:
        raise Problem('invalid_fields', 'choose one mandate')
    rows = db.execute(f'''SELECT seq,subject,via FROM ({rights.MANAGED}) WHERE space_id=?2
        AND (?3 IS NULL OR subject=?3 AND via=?4) ORDER BY subject=?1 AND NOT via DESC LIMIT 2''',
        (actor, ref, data.get('from_object_id', data.get('from_space_id')), 'from_space_id' in data)).fetchall()
    if not rows or (len(rows) > 1 and (rows[0]['via'] or rows[0]['subject'] != actor)):
        raise Problem(*FORBIDDEN)
    seq, source, via = rows[0]
    indirect = 'via_space_id' in data or 'shared' in data
    if (source, via) == (bearer, indirect):
        raise Problem(*FORBIDDEN)
    db.execute('UPDATE grants SET redeemed_event=? WHERE seq=?', (event, seq))
    rights.issue(db, actor, ref, bearer, 'grant', event, via=indirect)


def mutate(call, event):
    db, actor, data = call.db, call.actor, call.data
    ref = data.get('space_id', data.get('resource_id'))
    if call.action in ('place-reference', 'take-reference'):
        return display(call, event, ref)
    permission = data.get('right', 'enter')
    if call.action in ('grant-entry', 'transfer-grant'):
        if permission == 'spend':
            require_held(db, actor, ref)
        elif permission == 'unfix':
            if not db.execute("SELECT 1 FROM effective_rights WHERE resource=? AND member_id=? AND permission='unfix'",
                              (ref, actor)).fetchone():
                raise Problem(*FORBIDDEN)
        else:
            authorize(db, actor, ref)
        bearer = None if data.get('public') else target(db, actor, data)
        if call.action == 'transfer-grant':
            transfer(call, event, ref, bearer)
        else:
            rights.issue(db, actor, ref, bearer, permission, event, data.get('acquire', False), via='via_space_id' in data)
        return ref, data

    bearer = data.get('object_id')
    if bearer:
        require_held(db, actor, bearer)
        issuer = rights.redeem(db, ref, bearer, event, permission)
        if issuer:
            rights.issue(db, issuer, ref, actor, permission, event)
            return ref, data | dict(acquired=True)
    if data.get('acquire_only'):
        raise Problem(*FORBIDDEN)
    route = db.execute(f'''SELECT via_space_id FROM ({rights.ROUTES}) WHERE space_id=?2 AND NOT acquire
        AND (?3 IS NULL OR bearer=?3 AND via_space_id IS NULL)
        ORDER BY bearer IS ?1 DESC,seq LIMIT 1''', (actor, ref, bearer)).fetchone()
    if not route:
        raise Problem(*FORBIDDEN)
    receipt = data | dict(acquired=False)
    if route[0]:
        receipt['via_space_id'] = route[0]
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
        result = call.page(call.db, f'''SELECT seq,space_id,title,
            CASE WHEN NOT via THEN nullif(subject,?1) END object_id,via shared,
            CASE WHEN via THEN subject END via_space_id FROM ({rights.MANAGED})
            WHERE (?2=0 OR seq<?2) AND (?3 IS NULL OR (NOT via AND subject=?3))
            ORDER BY seq DESC LIMIT ?''', args)
        rights.identify_residents(call.db, call.actor, result['items'])
        for row in result['items']:
            row['shared'] = bool(row['shared'])
            if not row['shared']:
                del row['via_space_id']
        return result
    result = call.page(call.db, f'''SELECT seq,space_id,title,acquire,
        CASE WHEN via_space_id IS NULL THEN nullif(bearer,?1) END object_id,via_space_id FROM ({rights.ROUTES})
        WHERE (?2=0 OR seq<?2) AND (?3 IS NULL OR bearer=?3) {rights.directory(call.data)} ORDER BY seq DESC LIMIT ?''', args)
    rights.identify_residents(call.db, call.actor, result['items'])
    for row in result['items']:
        row['acquire'] = bool(row['acquire'])
        if row['via_space_id'] is None:
            del row['via_space_id']
    return result


def move(call, event):
    db, actor, data = call.db, call.actor, call.data
    obj, letter = data['object_id'], data.get('message_id')
    if call.action == 'refuse-object':
        change, receipt = custody.refusal(db, obj, letter, actor)
        data = data | receipt
    elif letter is not None:
        change = custody.parcel(db, obj, letter, actor).collect(actor)
    else:
        space = destination(db, data)
        inside(db, actor, space)
        row = db.execute('''SELECT o.message_id FROM custody o JOIN floor f USING(id)
                            WHERE id=? AND f.space_id=?''', (obj, space)).fetchone()
        if not row:
            raise Problem(*FORBIDDEN)
        change = (custody.parcel(db, obj, row[0], actor).collect(actor) if row[0]
                  else Move(obj, At.inside(db, space), At(holder=actor)))
    change.apply(db, event)
    return obj, data
