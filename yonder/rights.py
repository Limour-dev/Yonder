"""Finite subjects: a person, direct custody or an uninterrupted stay. No delegation."""
from .store import Problem

HELD = 'SELECT ?1 UNION ALL SELECT id FROM custody WHERE holder=?1'
VISITED = 'SELECT space_id FROM space_members WHERE member_id=?1'
EFFECTIVE = f'''SELECT * FROM live_grants WHERE CASE via WHEN 1 THEN subject IN ({VISITED})
    ELSE subject IN ({HELD}) END'''
PRIMARY = f'''SELECT space_id,title,authority_id,shared FROM spaces WHERE CASE shared
    WHEN 1 THEN space_id IN ({VISITED}) ELSE authority_id IN ({HELD}) END'''
MANAGED = f'''{PRIMARY} UNION SELECT space_id,title,subject,via FROM ({EFFECTIVE})
    JOIN spaces ON resource=space_id WHERE permission='grant' '''
ROUTES = f'''SELECT g.seq,g.resource space_id,s.title,g.acquire,g.subject bearer,
    CASE WHEN g.via THEN g.subject END via_space_id
    FROM ({EFFECTIVE}) g JOIN spaces s ON s.space_id=g.resource
    WHERE g.permission='enter' '''
KNOWN = f'''SELECT space_id FROM ({MANAGED}) UNION SELECT space_id FROM ({ROUTES})
    UNION SELECT space_id FROM stays WHERE member_id=?1 AND left_event IS NULL'''


def visible(db, actor, ref, origin):
    kind, node, guild, key = ref.address
    if (node, guild) != origin:
        return kind in 'ZzUDVQMF'
    if kind == 'S':
        return db.execute(f'SELECT 1 FROM ({KNOWN}) WHERE space_id=?2', (actor, key)).fetchone()
    if kind == 'M':
        return db.execute('''SELECT 1 FROM deliveries WHERE message_id=?2 AND sender=?1
            UNION ALL SELECT 1 FROM readable_space_letters WHERE reader=?1 AND message_id=?2
            UNION ALL SELECT 1 FROM object_letters WHERE reader=?1 AND message_id=?2
            UNION ALL SELECT 1 FROM readable_letters WHERE reader=?1 AND message_id=?2''', (actor, key)).fetchone()
    if kind == 'F':
        return db.execute('''SELECT 1 FROM restricted d JOIN events e ON e.id=d.draft_id
            LEFT JOIN space_members m ON m.space_id=d.space_id AND m.member_id=?1
            WHERE d.draft_id=?2 AND (e.actor=?1 OR EXISTS(SELECT 1 FROM live_grants WHERE resource=?2
                AND permission='read' AND (subject IS NULL OR subject IN (?1,m.space_id))))''', (actor, key)).fetchone()
    if kind == 'V':
        return db.execute('''SELECT 1 FROM promises WHERE promise_id=?2 AND (space_id IS NULL OR space_id IN
            (SELECT space_id FROM space_members WHERE member_id=?1) OR EXISTS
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


def redeem(db, resource, subject, event):
    """Spend only a single-use entry token, never a standing grant."""
    row = db.execute('''UPDATE grants SET redeemed_event=? WHERE resource=? AND subject=? AND permission='enter'
                        AND redeemed_event IS NULL AND NOT via AND acquire RETURNING issuer_u''',
                     (event, resource, subject)).fetchone()
    return row[0] if row else None
