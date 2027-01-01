"""Being able to carry a place, visit it and invite others are three independent facts."""
from . import references, rights
from .rights import check_parent
from .store import FORBIDDEN, Problem, object_mark
from .transaction import Source


from .codes import ACTION

def inside(db, actor, space):
    row = db.execute('''SELECT interior_of FROM spaces JOIN space_members USING(space_id)
                        WHERE member_id=? AND space_id=?''', (actor, space)).fetchone()
    if not row:
        raise Problem(*FORBIDDEN)
    return row[0]


# Only direct custody counts. A loose credential on a floor is not a public mandate.
AUTHORITIES = rights.MANAGED


def can_grant(db, actor, space):
    return db.execute(f'SELECT 1 FROM ({AUTHORITIES}) WHERE space_id=?2', (actor, space)).fetchone() is not None


def authorize(db, actor, space):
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
    if residential:
        check_parent(db, actor, space)
    db.execute('INSERT INTO stays VALUES (?,?,?,?,?,NULL)', (space, actor, event, call.now, residential))
    db.changed(Source.SPACE, space)
    return event


def authorize_invitation(db, actor, space):
    if not db.execute(f"SELECT 1 FROM ({rights.EFFECTIVE}) WHERE permission='invite' AND resource=?2",
                      (actor, space)).fetchone():
        authorize(db, actor, space)


def check_arrival(call, space):
    # A messenger may deposit a pre-authorized object. A reusable ticket must
    # never be sufficient to give the recipient a permanent personal passage.
    passage = call.db.execute('SELECT acquire FROM passages WHERE bearer=? AND space_id=?',
                              (call.data.get('object_id'), space)).fetchone()
    if call.data.get('ticket'):
        if not passage or passage[0]:
            raise Problem(*FORBIDDEN)
    elif not passage or not passage[0]:
        authorize_invitation(call.db, call.actor, space)


def acquire(db, actor, ref, obj, event, issuer=None):
    grant = db.execute('''UPDATE grants SET revoked_event=? WHERE subject=? AND resource=? AND acquire=1
                          AND revoked_event IS NULL RETURNING issuer_u''', (event, obj, ref)).fetchone()
    rights.issue(db, grant[0] if grant else issuer, ref, actor, 'enter', event)


def admit(call, invitation, event, obj):
    # The immutable deposit receipt records which promise was made. A resident
    # may also have deposited a ticket *with* a separate permanent grant.
    row = call.db.execute('''SELECT i.destination_s,i.issuer,json_extract(e.result,'$.ticket') FROM invitations i
                             JOIN events e ON e.id=i.issued_event
                             WHERE i.id=? AND i.destination_s IS NOT NULL''', (invitation,)).fetchone()
    if not row:
        return {}
    space, issuer, ticket = row
    passage = call.db.execute('SELECT acquire FROM passages WHERE bearer=? AND space_id=?', (obj, space)).fetchone()
    if ticket:
        if not passage or passage[0]:
            raise Problem(*FORBIDDEN)
    else:
        if not passage or not passage[0]:
            authorize_invitation(call.db, issuer, space)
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
        if not data.get('revoke') and not db.execute('''SELECT 1 FROM stays WHERE member_id=? AND space_id=?
                AND left_event IS NULL''', (actor, data['via_space_id'])).fetchone():
            raise Problem(*FORBIDDEN)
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


def display(call, event, space):
    db = call.db
    inside(db, call.actor, space)
    if not can_grant(db, call.actor, space) and not db.execute(
            f"SELECT 1 FROM ({rights.EFFECTIVE}) WHERE permission='display' AND resource=?2",
            (call.actor, space)).fetchone():
        raise Problem(*FORBIDDEN)
    frame = call.data['reference']
    match = references.PLACEMENT.fullmatch(frame.encode())
    if not match:
        raise Problem(*references.INVALID)
    ref = references.from_frame(match)
    origin = call.guild['node_id'], call.guild['guild_id']
    if not rights.visible(db, call.actor, ref, origin):
        raise Problem(*references.INVALID)
    if call.action == 'place-reference':
        if ref.kind in 'ZUDQFMV':
            references.check(call, frame)
        if not db.execute('''INSERT INTO placements VALUES (?,?,?) ON CONFLICT(space_id,reference) DO NOTHING''',
                          (event, space, frame)).rowcount:
            raise Problem('already_displayed', 'this reference is already here', 409)
    elif not db.execute('DELETE FROM placements WHERE space_id=? AND reference=?', (space, frame)).rowcount:
        raise Problem('not_found', 'check current displays', 404)
    return space, call.data


def shared_since(db, space):
    from .codes import ACTION
    row = db.execute('''SELECT id FROM events WHERE action=? AND object_id=? AND result->>'shared'
                        AND EXISTS (SELECT 1 FROM spaces WHERE space_id=? AND authority_id=space_id)
                        ORDER BY id DESC LIMIT 1''', (ACTION['transfer-grant'], space, space)).fetchone()
    return row[0] if row else None


def consent(call, space):
    # Only the latest instruction of each present holder during this mandate counts.
    # Leaving or withdrawing never triggers a transfer. The final signature does.
    from .codes import ACTION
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
                if not db.execute('''UPDATE grants SET revoked_event=? WHERE subject=? AND resource=?
                                     AND permission=? AND revoked_event IS NULL''',
                                  (event, bearer, ref, permission)).rowcount:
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
    passage = db.execute('SELECT acquire,bearer FROM passages WHERE space_id=? AND bearer=?', (ref, bearer)).fetchone()
    if not passage and bearer == actor:
        # This stay authorizes a visit, not a new personal passage. Record the route for replay.
        passage = db.execute('''SELECT p.acquire,p.bearer FROM stays m JOIN passages p ON p.bearer=m.space_id
                                WHERE m.member_id=? AND m.left_event IS NULL AND p.space_id=?
                                ORDER BY p.bearer LIMIT 1''', (actor, ref)).fetchone()
    if not passage or (acquiring and not passage[0]):
        raise Problem(*FORBIDDEN)
    receipt = data | dict(acquired=bool(passage[0]))
    if passage['bearer'] != bearer:
        receipt['via_space_id'] = passage['bearer']
    if stay:
        check_parent(db, actor, ref)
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
            authority_id=a.space_id shared FROM ({AUTHORITIES}) a
            WHERE (?2=0 OR a.space_id<?2) AND (?3 IS NULL OR authority_id=?3)
            ORDER BY a.space_id DESC LIMIT ?''', args)
        for row in result['items']:
            row['shared'] = bool(row['shared'])
        return result
    result = call.page(call.db, '''SELECT p.seq,p.space_id,s.title,p.acquire,
            CASE WHEN origin.space_id IS NULL THEN nullif(p.bearer,?1) END object_id,origin.space_id via_space_id
        FROM passages p JOIN spaces s USING(space_id) LEFT JOIN spaces origin ON origin.space_id=p.bearer
        WHERE (p.bearer=?1 OR p.bearer IN (SELECT id FROM custody WHERE holder=?1)
               OR p.bearer IN (SELECT space_id FROM stays WHERE member_id=?1 AND left_event IS NULL))
        AND (?2=0 OR p.seq<?2) AND (?3 IS NULL OR p.bearer=?3) ORDER BY p.seq DESC LIMIT ?''', args)
    for row in result['items']:
        row['acquire'] = bool(row['acquire'])
        if row['via_space_id'] is None:
            del row['via_space_id']
    return result


def place(db, actor, obj, space, event):
    if not db.execute('UPDATE custody SET holder=NULL,space_id=?,changed_event=? WHERE id=? AND holder=?',
                      (space, event, obj, actor)).rowcount:
        raise Problem(*FORBIDDEN)
    check_parent(db, obj, space)


def take(db, actor, obj, space, event):
    if not db.execute('''UPDATE custody SET holder=?,space_id=NULL,changed_event=? WHERE id=? AND space_id=?
                         AND NOT EXISTS (SELECT 1 FROM fixed WHERE object_id=custody.id)''',
                      (actor, event, obj, space)).rowcount:
        raise Problem(*FORBIDDEN)
    check_parent(db, obj, actor)


def move(call, event):
    db, actor, data = call.db, call.actor, call.data
    obj, letter = data['object_id'], data.get('message_id')
    space = data.get('space_id', call.guild['entry_s'])
    if call.action == 'give-object':
        peer = data['member_id']
        if peer == actor or not db.execute('SELECT 1 FROM members WHERE id=?', (peer,)).fetchone():
            raise Problem('invalid_recipient', 'choose another resident')
        moved = db.execute('UPDATE custody SET holder=?,changed_event=? WHERE id=? AND holder=?', (peer, event, obj, actor))
    elif letter is not None:
        row = db.execute('''SELECT m.sender,e.action FROM custody o JOIN letters m USING(message_id)
            JOIN streams r ON r.id=m.room_id JOIN events e ON e.id=o.changed_event
            WHERE o.id=? AND o.message_id=? AND r.kind=1 AND ? IN (r.dm_low_id,r.dm_high_id)''',
                         (obj, letter, actor)).fetchone()
        if not row or (row['action'] == ACTION['refuse-object']) != (actor == row['sender']):
            raise Problem(*FORBIDDEN)
        peer = actor
        if call.action == 'refuse-object':
            if actor == row['sender']:
                raise Problem(*FORBIDDEN)
            peer = row['sender']
            data = data | dict(recipient_id=peer)
            try:
                check_parent(db, obj, peer)
            except Problem as exc:
                if exc.code != 'containment_cycle':
                    raise
                # The return right changes now. Never put a resident inside their own hands.
                db.execute('UPDATE custody SET changed_event=? WHERE id=?', (event, obj))
                return obj, data | dict(pending_return=True)
        moved = db.execute('UPDATE custody SET holder=?,message_id=NULL,changed_event=? WHERE id=? AND message_id=?',
                           (peer, event, obj, letter))
    else:
        inside(db, actor, space)
        (place if call.action == 'place-object' else take)(db, actor, obj, space, event)
        return obj, data
    if not moved.rowcount:
        raise Problem(*FORBIDDEN)
    check_parent(db, obj, peer)
    return obj, data
