"""Being able to carry a place, visit it and invite others are three independent facts."""
from . import references
from .codes import ACTION
from .store import FORBIDDEN, HALL, Problem, object_mark
from .transaction import Source


def inside(db, actor, space):
    row = db.execute('''SELECT object_id FROM spaces JOIN space_members USING(space_id)
                        WHERE member_id=? AND space_id=?''', (actor, space)).fetchone()
    if not row:
        raise Problem(*FORBIDDEN)
    return HALL if space == HALL else row[0]


# Only direct custody counts. A loose credential on a floor is not a public mandate.
AUTHORITIES = '''SELECT i.space_id,i.title,i.authority_id FROM spaces i WHERE
    i.authority_id=?1 OR i.authority_id IN (SELECT id FROM objects WHERE holder=?1) OR
    (i.authority_id=i.space_id AND i.space_id IN (SELECT space_id FROM space_members WHERE member_id=?1))'''


def can_grant(db, actor, space):
    return db.execute(f'SELECT 1 FROM ({AUTHORITIES}) WHERE space_id=?2', (actor, space)).fetchone() is not None


def authorize(db, actor, space):
    if not can_grant(db, actor, space):
        raise Problem(*FORBIDDEN)


def describe(call, space):
    result = dict(can_grant=can_grant(call.db, call.actor, space))
    if obj := inside(call.db, call.actor, space):
        result.update(object_id=obj, mark=object_mark(call.guild['node_id'], call.guild['guild_id'], obj))
    return result


def create(call, space, authority, exterior=None):
    call.db.execute('''INSERT INTO spaces(space_id,title,version,object_id,authority_id) VALUES (?,?,1,?,?)''',
                    (space, call.data.get('title', ''), exterior, authority))
    grant(call.db, space, call.actor)


def grant(db, space, bearer, acquire=False):
    if not db.execute('''INSERT INTO passages(space_id,bearer,acquire) VALUES (?,?,?)
                         ON CONFLICT(bearer,space_id) DO NOTHING''', (space, bearer, acquire)).rowcount:
        raise Problem('already_granted', 'this bearer already has a passage', 409)


def arrive(call, space, event):
    db, actor = call.db, call.actor
    if db.execute('SELECT 1 FROM space_members WHERE member_id=? AND space_id=?', (actor, space)).fetchone():
        raise Problem('already_inside', 'use space to read your current stay', 409)
    version, = db.execute('UPDATE spaces SET version=version+1 WHERE space_id=? RETURNING version', (space,)).fetchone()
    db.execute('INSERT INTO space_members VALUES (?,?,?,?,?)', (space, actor, event, call.now, version))
    db.changed(Source.SPACE, space)
    return version


def check_arrival(call, space):
    # A messenger may deposit a pre-authorized object. A reusable ticket must
    # never be sufficient to give the recipient a permanent personal passage.
    passage = call.db.execute('SELECT acquire FROM passages WHERE bearer=? AND space_id=?',
                              (call.data.get('object_id'), space)).fetchone()
    if call.data.get('ticket'):
        if not passage or passage[0]:
            raise Problem(*FORBIDDEN)
    elif not passage or not passage[0]:
        authorize(call.db, call.actor, space)


def acquire(db, actor, ref, obj):
    grant(db, ref, actor)
    db.execute('DELETE FROM passages WHERE bearer=? AND space_id=? AND acquire=1', (obj, ref))


def admit(call, invitation, event, obj):
    # The immutable deposit receipt records which promise was made. A resident
    # may also have deposited a ticket *with* a separate permanent grant.
    row = call.db.execute(f'''SELECT a.space_id,json_extract(e.result,'$.ticket') FROM arrivals a
                              LEFT JOIN events e ON e.object_id=a.invitation AND e.action={ACTION['invite']}
                              WHERE a.invitation=?''', (invitation,)).fetchone()
    if not row:
        return {}
    space, ticket = row
    if ticket:
        if not call.db.execute('SELECT 1 FROM passages WHERE bearer=? AND space_id=? AND acquire=0',
                               (obj, space)).fetchone():
            raise Problem(*FORBIDDEN)
    else:
        acquire(call.db, call.actor, space, obj)
    arrive(call, space, event)
    return dict(space_id=space, ticket=True) if ticket else dict(space_id=space)


def require_held(db, actor, obj):
    if not db.execute('SELECT 1 FROM objects WHERE id=? AND holder=?', (obj, actor)).fetchone():
        raise Problem(*FORBIDDEN)


def target(db, actor, data):
    if data.get('shared'):
        return data['space_id']
    if 'via_space_id' in data:
        inside(db, actor, data['via_space_id'])
        return data['via_space_id']
    if 'member_id' in data:
        bearer = data['member_id']
        if not db.execute('SELECT 1 FROM members WHERE id=?', (bearer,)).fetchone():
            raise Problem(*FORBIDDEN)
    else:
        bearer = data['object_id']
        require_held(db, actor, bearer)
    return bearer


def display(call, event, space):
    db = call.db
    inside(db, call.actor, space)
    frame = call.data['reference']
    match = references.FRAME.fullmatch(frame.encode())
    if not match or references.from_frame(match).kind not in 'ZUDVKAQ':
        raise Problem(*references.INVALID)
    if call.action == 'place-reference':
        references.check(call, frame)
        if not db.execute('''INSERT INTO displays VALUES (?,?,?) ON CONFLICT(space_id,reference) DO NOTHING''',
                          (event, space, frame)).rowcount:
            raise Problem('already_displayed', 'this reference is already here', 409)
    elif not db.execute('DELETE FROM displays WHERE space_id=? AND reference=?', (space, frame)).rowcount:
        raise Problem('not_found', 'check current displays', 404)
    return space, call.data


def mutate(call, event):
    db, actor, data = call.db, call.actor, call.data
    if call.action == 'create-space':
        # A place without a movable exterior needs no new object or payment.
        create(call, event, actor)
        db.execute('INSERT INTO space_members VALUES (?,?,?,?,1)', (event, actor, event, call.now))
        return event, dict(space_id=event, version=1, authority_id=actor)
    ref = data['space_id']
    if call.action in ('place-reference', 'take-reference'):
        return display(call, event, ref)
    if call.action in ('grant-entry', 'transfer-grant'):
        authorize(db, actor, ref)
        bearer = target(db, actor, data)
        if call.action == 'transfer-grant':
            # Shared use does not include taking the grant away from other users.
            moved = db.execute('''UPDATE spaces SET authority_id=? WHERE space_id=?
                                  AND authority_id<>space_id AND authority_id<>?''', (bearer, ref, bearer))
            if not moved.rowcount:
                raise Problem(*FORBIDDEN)
        else:
            grant(db, ref, bearer, data.get('acquire', False))
        return ref, data

    bearer = data.get('object_id', actor)
    if 'object_id' in data:
        require_held(db, actor, bearer)
    passage = db.execute('SELECT acquire,bearer FROM passages WHERE space_id=? AND bearer=?', (ref, bearer)).fetchone()
    if not passage and bearer == actor:
        # This stay authorizes a visit, not a new personal passage. Record the route for replay.
        passage = db.execute('''SELECT p.acquire,p.bearer FROM space_members m JOIN passages p ON p.bearer=m.space_id
                                WHERE m.member_id=? AND p.space_id=? ORDER BY p.bearer LIMIT 1''', (actor, ref)).fetchone()
    acquiring = data.get('acquire_only', False)
    if not passage or (acquiring and not passage[0]):
        raise Problem(*FORBIDDEN)
    receipt = data | dict(acquired=bool(passage[0]))
    if passage['bearer'] != bearer:
        receipt['via_space_id'] = passage['bearer']
    if not acquiring:
        receipt['version'] = arrive(call, ref, event)
    if passage[0]:
        acquire(db, actor, ref, bearer)
    return ref, receipt


def query(call):
    before = call.data['before']
    if call.action == 'displays':
        space = call.data['space_id']
        inside(call.db, call.actor, space)
        return call.page(call.db, '''SELECT d.seq,d.reference,e.actor member_id FROM displays d JOIN events e ON e.id=d.seq
            WHERE d.space_id=? AND (?=0 OR d.seq<?) ORDER BY d.seq DESC LIMIT ?''', (space, before, before))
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
        WHERE (p.bearer=?1 OR p.bearer IN (SELECT id FROM objects WHERE holder=?1)
               OR p.bearer IN (SELECT space_id FROM space_members WHERE member_id=?1))
        AND (?2=0 OR p.seq<?2) AND (?3 IS NULL OR p.bearer=?3) ORDER BY p.seq DESC LIMIT ?''', args)
    for row in result['items']:
        row['acquire'] = bool(row['acquire'])
        if row['via_space_id'] is None:
            del row['via_space_id']
    return result


def check_parent(db, obj, space):
    # Walk upwards, including attached keys. No depth limit and no scan of descendants.
    if db.execute('''WITH RECURSIVE parents(id) AS (
                         SELECT object_id FROM spaces WHERE space_id=?
                         UNION SELECT coalesce(o.attached_to,i.object_id) FROM parents p
                         JOIN objects o ON o.id=p.id LEFT JOIN spaces i ON i.space_id=o.space_id
                     ) SELECT 1 FROM parents WHERE id=?''', (space, obj)).fetchone():
        raise Problem('containment_cycle', 'choose a place outside this object', 409)


def place(db, actor, obj, space):
    if not db.execute('UPDATE objects SET holder=NULL,space_id=? WHERE id=? AND holder=?',
                      (space, obj, actor)).rowcount:
        raise Problem(*FORBIDDEN)
    check_parent(db, obj, space)


def take(db, actor, obj, space):
    if not db.execute('''UPDATE objects SET holder=?,space_id=NULL WHERE id=? AND space_id=?
                         AND NOT EXISTS (SELECT 1 FROM fixed WHERE object_id=objects.id)''',
                      (actor, obj, space)).rowcount:
        raise Problem(*FORBIDDEN)


def move(call):
    db, actor, data = call.db, call.actor, call.data
    obj, letter = data['object_id'], data.get('message_id')
    space = data.get('space_id', HALL)
    if call.action == 'give-object':
        peer = data['member_id']
        if peer == actor or not db.execute('SELECT 1 FROM members WHERE id=?', (peer,)).fetchone():
            raise Problem('invalid_recipient', 'choose another resident')
        moved = db.execute('UPDATE objects SET holder=? WHERE id=? AND holder=?', (peer, obj, actor))
    elif letter is not None:
        moved = db.execute('''UPDATE objects SET holder=?1,message_id=NULL WHERE id=?2 AND message_id=?3
            AND EXISTS (SELECT 1 FROM main.letters m JOIN rooms r ON r.id=m.room_id
                        WHERE m.message_id=?3 AND r.kind=1 AND m.sender<>?1 AND ?1 IN (r.dm_low_id,r.dm_high_id))''',
                           (actor, obj, letter))
    else:
        inside(db, actor, space)
        if call.action == 'place-object':
            place(db, actor, obj, space)
        else:
            take(db, actor, obj, space)
        return obj, data
    if not moved.rowcount:
        raise Problem(*FORBIDDEN)
    return obj, data
