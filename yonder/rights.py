"""Finite subjects: a person, direct custody or an uninterrupted stay. No delegation."""
from .store import Problem

SUBJECTS = '''SELECT ?1 UNION ALL SELECT id FROM custody WHERE holder=?1
    UNION ALL SELECT space_id FROM stays WHERE member_id=?1 AND left_event IS NULL'''
EFFECTIVE = f'SELECT * FROM live_grants WHERE subject IN ({SUBJECTS})'
MANAGED = f'SELECT space_id,title,authority_id FROM spaces WHERE space_id<>(SELECT home_s FROM world) AND authority_id IN ({SUBJECTS})'
KNOWN = f'''SELECT space_id FROM ({MANAGED}) UNION SELECT resource FROM ({EFFECTIVE}) WHERE permission='enter'
    UNION SELECT space_id FROM stays WHERE member_id=?1 AND left_event IS NULL'''


def visible(db, actor, ref, origin):
    kind, node, guild, key = ref.address
    if (node, guild) != origin:
        return kind in 'ZzUDVQ'
    if kind == 'S':
        return db.execute(f'SELECT 1 FROM ({KNOWN}) WHERE space_id=?2', (actor, key)).fetchone()
    if kind == 'M':
        return db.execute('''SELECT 1 FROM discussion WHERE reader=?1 AND message_id=?2
            UNION ALL SELECT 1 FROM main.letters WHERE message_id=?2 AND (room_id=3 OR room_id IN
            (SELECT room_id FROM participants WHERE member_id=?1))''', (actor, key)).fetchone()
    if kind == 'V':
        return db.execute('''SELECT 1 FROM promises WHERE promise_id=?2 AND (space_id IS NULL OR space_id IN
            (SELECT space_id FROM space_members WHERE member_id=?1))''', (actor, key)).fetchone()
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
    # One edition, one reader, one current level. Revocation preserves the proof.
    db.execute('''UPDATE grants SET revoked_event=? WHERE resource=? AND subject IS ?
                  AND revoked_event IS NULL AND permission IN ('read','continue','guest')''',
               (event, resource, subject))
    if permission not in ('none', 'revoke'):
        issue(db, actor, resource, subject, permission, event)


def check_parent(db, child, parent):
    # Follow only physical edges; visits have no mass. Bound both fanout and depth.
    seen = set()
    queue = [parent]
    budget = 512
    while queue:
        node = queue.pop()
        if node == child:
            raise Problem('containment_cycle', 'choose a different destination', 409)
        if node in seen:
            continue
        seen.add(node)
        for ancestor, in db.execute('''SELECT interior_of FROM spaces WHERE space_id=?1
                UNION ALL SELECT coalesce(holder,space_id,attached_to) FROM custody WHERE id=?1
                UNION ALL SELECT space_id FROM stays WHERE member_id=?1 AND residential AND left_event IS NULL
                LIMIT ?2''', (node, budget + 1)):
            if not budget:
                raise Problem('containment_exhausted', 'physical ancestry exceeds verification budget', 409)
            budget -= 1
            if ancestor:
                queue.append(ancestor)
