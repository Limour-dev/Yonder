"""Finite subjects: a person, direct custody or an uninterrupted stay. No delegation."""
from .store import Problem

SUBJECTS = '''SELECT ?1 UNION ALL SELECT id FROM custody WHERE holder=?1
    UNION ALL SELECT space_id FROM stays WHERE member_id=?1 AND left_event IS NULL'''
EFFECTIVE = f'SELECT * FROM live_grants WHERE subject IN ({SUBJECTS})'
MANAGED = f'SELECT space_id,title,authority_id FROM spaces WHERE authority_id IN ({SUBJECTS})'
ROUTES = f'''SELECT g.seq,g.resource space_id,s.title,g.acquire,g.subject bearer,o.space_id via_space_id
    FROM ({EFFECTIVE}) g JOIN spaces s ON s.space_id=g.resource LEFT JOIN spaces o ON o.space_id=g.subject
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

def issue(db, actor, resource, subject, permission, event, acquire=False):
    if not db.execute('''INSERT INTO grants(issuer_u,resource,subject,permission,granted_event,acquire)
                         VALUES (?,?,?,?,?,?) ON CONFLICT DO NOTHING''',
                      (actor, resource, subject, permission, event, acquire)).rowcount:
        raise Problem('already_granted', 'this right already exists', 409)


def consume(db, resource, subject, permission, event, *, redeem=False):
    """End one exact live fact and return its issuer. Redemption can spend
    only a transferable entry grant, never a reusable ticket."""
    row = db.execute('''UPDATE grants SET revoked_event=? WHERE resource=? AND subject IS ? AND permission=?
                        AND revoked_event IS NULL AND (NOT ? OR acquire) RETURNING issuer_u''',
                     (event, resource, subject, permission, redeem)).fetchone()
    return row[0] if row else None
