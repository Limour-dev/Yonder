"""Standing rights follow the actor, direct custody and reachable interiors."""
from .store import FORBIDDEN, Problem
from .transaction import Source

ACCESSIBLE = 'SELECT space_id FROM accessible WHERE member_id=?1'
EFFECTIVE = 'SELECT * FROM effective_rights WHERE member_id=?1'
MANAGED = f'''SELECT space_id,title,subject,via,seq FROM ({EFFECTIVE})
    JOIN spaces ON resource=space_id WHERE permission='grant' '''
ROUTES = f'''SELECT g.seq,g.resource space_id,s.title,g.acquire,g.subject bearer,
    CASE WHEN g.via THEN g.subject END via_space_id
    FROM live_grants g JOIN spaces s ON s.space_id=g.resource WHERE g.permission='enter' AND
    (g.seq IN (SELECT seq FROM ({EFFECTIVE})) OR (g.acquire AND g.subject IN (SELECT id FROM custody WHERE holder=?1)))'''
KNOWN = f'''SELECT space_id FROM ({MANAGED}) UNION SELECT space_id FROM ({ROUTES})'''


# A public permission names nobody. An actual passage via another space is
# itself a discoverable route, as are personal invitations and carried keys.
def directory(data):
    return '' if data.get('explore') else 'AND (bearer IS NOT NULL OR space_id IN world_interior)'


def require_payment(db, actor, source):
    if not db.execute('SELECT 1 FROM payers WHERE resource=? AND member_id=?', (source, actor)).fetchone():
        raise Problem(*FORBIDDEN)


def identify_residents(db, actor, places):
    """Only annotate already-visible interiors, never enumerate the roster."""
    if not places:
        return
    ids = [place['space_id'] for place in places]
    slots = ','.join('?' for _ in ids)
    residents = dict(db.execute(f'SELECT id,name FROM identities WHERE id IN ({slots})', ids))
    for place in places:
        ref = place['space_id']
        if ref in residents:
            place['resident'] = dict(member_id=ref, name=residents[ref] or ref, is_self=ref == actor)


def personal(db, actor):
    db.execute("INSERT INTO spaces VALUES (?,'',?)", (actor, actor))
    for permission in ('enter', 'grant'):
        issue(db, actor, actor, actor, permission, actor)
    issue(db, actor, actor, actor, 'display', actor, via=True)
    if db.execute('SELECT 1 FROM world WHERE host_u=?', (actor,)).fetchone():
        issue(db, actor, actor, None, 'enter', actor)


def visible(db, actor, ref, origin):
    kind, node, guild, key = ref.address
    if (node, guild) != origin:
        return kind in 'ZzUDVQMFS'
    if kind == 'S':
        return db.execute('SELECT 1 FROM spaces WHERE space_id=?', (key,)).fetchone()
    if kind == 'M':
        return db.execute('''SELECT 1 FROM deliveries JOIN audiences ON id=stream WHERE message_id=?2 AND sender=?1
            UNION ALL SELECT 1 FROM readable_space_letters WHERE reader=?1 AND message_id=?2
            UNION ALL SELECT 1 FROM readable_right_letters WHERE reader=?1 AND message_id=?2
            UNION ALL SELECT 1 FROM object_letters WHERE message_id=?2
            UNION ALL SELECT 1 FROM readable_letters WHERE reader=?1 AND message_id=?2''', (actor, key)).fetchone()
    if kind == 'F':
        return db.execute('''SELECT 1 FROM restricted JOIN events ON id=draft_id WHERE draft_id=?2
            AND (actor=?1 OR EXISTS(SELECT 1 FROM effective_rights WHERE member_id=?1 AND resource=?2 AND permission='read'))''',
            (actor, key)).fetchone()
    if kind == 'V':
        return db.execute('''SELECT 1 FROM promises WHERE promise_id=?2 AND (space_id IS NULL OR space_id IN
            (SELECT space_id FROM accessible WHERE member_id=?1) OR EXISTS
            (SELECT 1 FROM parties WHERE promise_id=?2 AND member_id=?1))''', (actor, key)).fetchone()
    if kind == 'O':
        return db.execute('SELECT 1 FROM custody WHERE id=?', (key,)).fetchone()
    if kind == 'C':
        return db.execute("SELECT 1 FROM questions WHERE question_id=? AND definition->>0='command'", (key,)).fetchone()
    return kind in 'ZzUDQ'

def issue(db, actor, resource, subject, permission, event, acquire=False, *, via=False):
    if not db.execute('''INSERT INTO grants(issuer_u,resource,subject,permission,granted_event,acquire,via)
                         VALUES (?,?,?,?,?,?,?) ON CONFLICT DO NOTHING''',
                      (actor, resource, subject, permission, event, acquire, via)).rowcount:
        raise Problem('already_granted', 'this right already exists', 409)
    if permission == 'enter' and not acquire and subject != resource and event != actor:
        db.changed(Source.ACCESS, None)


def redeem(db, resource, subject, event, permission='enter'):
    row = db.execute('''UPDATE grants SET redeemed_event=? WHERE resource=? AND subject=? AND permission=?
                        AND redeemed_event IS NULL AND NOT via AND acquire RETURNING issuer_u''',
                     (event, resource, subject, permission)).fetchone()
    return row[0] if row else None
