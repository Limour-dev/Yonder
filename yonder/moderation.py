"""Private first-person reports and redress for recorded restrictions."""

from . import originals
from .codes import SCOPE, label
from .store import Problem

# Do not bar fulfilment, closing, withdrawal, data access or personal redress.
SCOPES = {
    'social': {'introduce', 'meet', 'group', 'send', 'open-poll', 'open-space-poll', 'poll-vote',
               'post-issue', 'define-relation', 'relate', 'create-clause', 'edit-clause',
               'register-question',
               'make-promise', 'attach-promise', 'back-promise',
               'resolve-chat', 'propose-record', 'approve-record',
               'grant-entry', 'transfer-grant', 'place-reference', 'create-space', 'offer-space', 'decide-space', 'use-backup', 'write-draft', 'draft-access',
               'publish-article', 'article-access'},
    'trade': {'create-object', 'create-fund', 'give-object', 'offer-key', 'place-object', 'open-interior', 'fix-object', 'invite', 'back-promise'},
}

# The same window governs enforcement, the right to appeal and both parties' views.
LIFT = ' LEFT JOIN events l ON l.object_id=d.ruling_id AND l.action=24 '
APPEAL = ' LEFT JOIN events a ON a.object_id=d.ruling_id AND a.action=25 '
ACTIVE = 'd.expires_at>? AND l.id IS NULL'


def restricted(db, actor, action, now):
    for scope, actions in SCOPES.items():
        if action in actions and db.execute(f'''SELECT 1 FROM reports r JOIN rulings d USING(report_id)
                {LIFT} WHERE r.member_id=? AND d.scope=? AND {ACTIVE} LIMIT 1''',
                                             (actor, SCOPE.index(scope), now)).fetchone():
            return True
    return False


def enforce(db, actor, action, now, response=None):
    if action == 'decide-space' and response in ('withdraw', 'decline', 'return'):
        return  # No text; allow either member to disengage.
    if restricted(db, actor, action, now):
        raise Problem('restricted', 'check restrictions for reasons, expiry and appeal', 403)


def mutate(call, event):
    db, actor, data = call.db, call.actor, call.data
    if call.action == 'report':
        target = data['member_id']
        if actor == target or not db.execute('SELECT 1 FROM members WHERE id=?', (target,)).fetchone():
            raise Problem('invalid_recipient', 'choose another member of this guild')
        db.execute('INSERT INTO reports(report_id,reporter_id,member_id,body_bytes) VALUES (?,?,?,?)',
                   (event, actor, target, originals.save(db, event, data['body'])))
        return event, dict(report_id=event, member_id=target)

    ruling = data['ruling_id']
    row = db.execute(f'''SELECT {ACTIVE} AS active,a.id appealed
        FROM reports r JOIN rulings d USING(report_id) {LIFT} {APPEAL}
        WHERE d.ruling_id=? AND r.member_id=? AND d.expires_at IS NOT NULL''',
                     (call.now, ruling, actor)).fetchone()
    if not row:
        raise Problem('not_found', 'check restriction ID', 404)
    if not row['active'] or row['appealed']:
        raise Problem('state_changed', 'refresh restrictions', 409)
    return ruling, dict(ruling_id=ruling, body_bytes=originals.save(db, event, data['body']))


def query(call):
    # Select only the originals in this audience. A report ID or a stream cursor
    # can narrow the result, never give the other party's view.
    db, data = call.db, call.data
    reports = call.action == 'reports'
    sql = f'''SELECT r.seq,r.member_id,{label('d.scope', SCOPE)} scope,d.expires_at,
                     v.created_at decided_at,l.created_at lifted_at,{ACTIVE} AS active,'''
    if reports:
        sql += f'''r.report_id,r.reporter_id,r.body_bytes,e.created_at
            FROM reports r JOIN events e ON e.id=r.report_id LEFT JOIN rulings d USING(report_id)
            LEFT JOIN events v ON v.id=d.ruling_id {LIFT} WHERE r.reporter_id=?'''
        ref, column = 'report_id', 'r.report_id'
    else:
        sql += f'''d.ruling_id,d.body_bytes,a.created_at appealed_at,
                   a.id appeal_id,json_extract(a.result,'$.body_bytes') appeal_bytes,
                   l.id lift_reason_id,json_extract(l.result,'$.body_bytes') lift_reason_bytes
            FROM reports r JOIN rulings d USING(report_id) JOIN events v ON v.id=d.ruling_id
            {LIFT} {APPEAL} WHERE r.member_id=? AND d.expires_at IS NOT NULL'''
        ref, column = 'ruling_id', 'd.ruling_id'
    params = (call.now, call.actor)
    if ref in data:
        sql += f' AND {column}=?'
        params += (data[ref],)
    if data['before']:
        sql += ' AND r.seq<?'
        params += (data['before'],)
    rows = call.page(db, sql + ' ORDER BY r.seq DESC LIMIT ?', params)
    preview = data.get('preview')
    originals.fill(db, rows['items'], ref=ref, field='body' if reports else 'reason', preview=preview, cursor='seq')
    for row in rows['items']:
        row['active'] = bool(row['active'])
        if not reports:
            for field in ('appeal', 'lift_reason'):
                event, size = row.pop(field + '_id'), row.pop(field + '_bytes')
                if event is not None:
                    if preview:
                        row.update(originals.prefix(db, event, size, field))
                    else:
                        row[field] = originals.Span(event, 0, size, position=row['seq'])
    return rows
