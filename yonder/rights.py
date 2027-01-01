"""Finite subjects: a person, direct custody or an uninterrupted stay. No delegation."""
from .store import Problem

SUBJECTS = '''SELECT ?1 UNION ALL SELECT id FROM custody WHERE holder=?1
    UNION ALL SELECT space_id FROM stays WHERE member_id=?1 AND left_event IS NULL'''
EFFECTIVE = f'SELECT * FROM live_grants WHERE subject IN ({SUBJECTS})'
MANAGED = f'SELECT space_id,title,authority_id FROM spaces WHERE authority_id IN ({SUBJECTS})'
KNOWN = f'''SELECT space_id FROM ({MANAGED}) UNION SELECT resource FROM ({EFFECTIVE}) WHERE permission='enter'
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


def change(db, actor, resource, subject, permission, event):
    # Guest access and inlet readership have just one right per resource.
    db.execute('''UPDATE grants SET revoked_event=? WHERE resource=? AND subject IS ?
                  AND revoked_event IS NULL AND permission IN ('read','guest')''',
               (event, resource, subject))
    if permission not in ('none', 'revoke'):
        issue(db, actor, resource, subject, permission, event)


def check_parent(db, child, parent):
    # UNION visits each reachable node once, including where physical paths converge.
    if db.execute('''WITH RECURSIVE ancestors(node) AS (
            VALUES (?)
            UNION SELECT interior_of FROM ancestors JOIN spaces ON space_id=node
            UNION SELECT coalesce(holder,space_id,attached_to) FROM ancestors JOIN custody ON id=node
            UNION SELECT space_id FROM ancestors JOIN space_members ON member_id=node WHERE residential
        ) SELECT 1 FROM ancestors WHERE node=? LIMIT 1''', (parent, child)).fetchone():
        raise Problem('containment_cycle', 'choose a different destination', 409)
