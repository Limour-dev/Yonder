"""Private reports, independent review and temporary, narrowly scoped write restrictions."""

import json

from .codes import SCOPE, label
from .common import deadline_after
from . import originals
from .parameters import check_fields
from .store import Problem

FIELDS = {
    'set-duty': {'duty': 10, 'member_id': 16},
    'report': {'member_id': 16, 'body': originals.validate}, 'reports': {'before': int},
    'restrict': {'report_id': 16, 'scope': 6, 'duration_seconds': int, 'body': originals.validate},
    'dismiss-report': {'report_id': 16, 'body': originals.validate}, 'restrictions': {'before': int},
    'lift-restriction': {'ruling_id': 16, 'body': originals.validate},
    'appeal-restriction': {'ruling_id': 16, 'body': originals.validate},
}
REQUIRED = {'set-duty': 'admin', 'invite': 'invite', 'invites': 'invite', 'revoke-invite': 'invite',
            'open-budget': 'budget', 'close-budget': 'budget', 'restrict': 'moderate',
            'dismiss-report': 'moderate', 'lift-restriction': 'appeals'}
DUTIES = {'admin': 1, 'invite': 2, 'budget': 3, 'moderate': 4, 'appeals': 5}
# Do not bar fulfilment, closing, withdrawal, data access or personal redress.
SCOPES = {
    'social': {'chat', 'dm', 'group', 'send', 'open-poll', 'open-space-poll', 'poll-vote', 'request-review', 'respond',
               'offer-handoff', 'decide-handoff',
               'create-space', 'offer-space', 'decide-space', 'use-backup', 'send-space', 'write-draft', 'draft-access',
               'record-experiment', 'review-experiment',
               'open-window', 'consent-window', 'record-window',  # Text-free objections remain available.
               'open-work', 'claim-work', 'renew-work', 'update-work', 'review-work', 'work-dependency',
               'invite-work', 'join-work', 'checkpoint-work', 'offer-transfer', 'accept-transfer',
               'publish-profile', 'publish-article', 'article-access', 'ask', 'answer', 'discuss', 'reply-discussion'},
    'trade': {'post', 'take', 'sponsor', 'gift', 'post-bounty', 'enter-bounty',
              'delegate', 'proxy-submit', 'proxy-extend'},
}
JOINS = ''' FROM reports r LEFT JOIN rulings d USING(report_id)
            LEFT JOIN events v ON v.id=d.ruling_id
            LEFT JOIN events l ON l.object_id=d.ruling_id AND l.action=24
            LEFT JOIN events a ON a.object_id=d.ruling_id AND a.action=25 '''


def validate(action, data, key):
    fields = FIELDS[action].copy()
    if action in ('reports', 'restrictions') and 'with_account' in data:
        fields['with_account'] = bool
    check_fields(data, fields)


def officer(db, duty):
    row = db.execute("SELECT result FROM events WHERE action=21 AND object_id=? ORDER BY rowid DESC LIMIT 1",
                     (DUTIES[duty],)).fetchone()
    if row:
        return json.loads(row[0])['member_id']
    if duty != 'appeals':
        return db.execute('SELECT m.id FROM members m JOIN invites i ON i.id=m.invite_id WHERE i.issuer IS NULL').fetchone()[0]


def restricted(db, actor, action, now):
    for scope, actions in SCOPES.items():
        if action in actions and db.execute('''SELECT 1 FROM reports r JOIN rulings d USING(report_id)
                WHERE r.member_id=? AND d.scope=? AND d.expires_at>?
                AND NOT EXISTS (SELECT 1 FROM events WHERE object_id=d.ruling_id AND action=24)''',
                                             (actor, SCOPE.index(scope), now)).fetchone():
            return True
    return False


def enforce(db, actor, action, now, response=None):
    if action in ('respond', 'decide-handoff', 'decide-space') and response in ('withdraw', 'decline', 'return'):
        return  # No text; allow either member to disengage.
    if restricted(db, actor, action, now):
        raise Problem('restricted', 'check restrictions for reasons, expiry and appeal', 403)


def mutate(db, actor, action, data, event, now):
    if action == 'set-duty':
        duty, member = data['duty'], data['member_id']
        if duty not in DUTIES or not db.execute('SELECT 1 FROM members WHERE id=?', (member,)).fetchone():
            raise Problem('invalid_fields', 'check duty and member ID')
        previous = officer(db, duty)
        if member == previous:
            raise Problem('state_changed', 'already assigned', 409)
        return DUTIES[duty], data | {'previous_member_id': previous}
    if action == 'report':
        target = data['member_id']
        if actor == target or not db.execute('SELECT 1 FROM members WHERE id=?', (target,)).fetchone():
            raise Problem('invalid_recipient', 'choose another member of this guild')
        db.execute('INSERT INTO reports(report_id,reporter_id,member_id,body_bytes) VALUES (?,?,?,?)',
                   (event, actor, target, originals.save(db, event, data['body'])))
        return event, dict(report_id=event, member_id=target)
    if action in ('restrict', 'dismiss-report'):
        report = data['report_id']
        row = db.execute('SELECT r.member_id,r.reporter_id,d.ruling_id' + JOINS + 'WHERE r.report_id=?', (report,)).fetchone()
        if not row or row['ruling_id']:
            raise Problem('state_changed', 'check pending reports', 409)
        if actor in (row['member_id'], row['reporter_id']):
            raise Problem('forbidden', 'parties cannot rule on their own reports', 403)
        scope, expiry = 'dismissed', None
        if action == 'restrict':
            scope = data['scope']
            if scope not in SCOPES:
                raise Problem('invalid_fields', 'choose social or trade')
            if officer(db, 'appeals') in (None, actor, row['member_id'], row['reporter_id']):
                raise Problem('no_reviewer', 'assign an independent appeals officer first', 409)
            expiry = deadline_after(now, data['duration_seconds'])
        db.execute('INSERT INTO rulings VALUES (?,?,?,?,?)', (report, event, SCOPE.index(scope), originals.save(db, event, data['body']), expiry))
        return report, dict(report_id=report, ruling_id=event, member_id=row['member_id'], scope=scope, expires_at=expiry)
    ruling = data['ruling_id']
    row = db.execute('SELECT r.member_id,r.reporter_id,v.actor,d.expires_at,l.id lifted,a.id appealed' + JOINS +
                     'WHERE d.ruling_id=?', (ruling,)).fetchone()
    appeal = action == 'appeal-restriction'
    if not row or (appeal and row['member_id'] != actor):
        raise Problem('not_found', 'check restriction ID', 404)
    if not appeal and actor in (row['member_id'], row['reporter_id'], row['actor']):
        raise Problem('forbidden', 'independent reviewer required', 403)
    if not row['expires_at'] or now >= row['expires_at'] or row['lifted'] or (appeal and row['appealed']):
        raise Problem('state_changed', 'refresh restrictions', 409)
    return ruling, dict(ruling_id=ruling, body_bytes=originals.save(db, event, data['body']))


def query(db, actor, action, data, now, page):
    # Never include the reporter or the allegation in the subject's view, nor an
    # appeal or reviewer's private explanation in the reporter's view.
    before = data['before']
    reports = action == 'reports'
    moderator = reports and officer(db, 'moderate') == actor
    appeals = reports and officer(db, 'appeals') == actor
    reviewer = moderator or appeals
    fields = f'''r.seq,r.member_id,{label('d.scope', SCOPE)} scope,d.expires_at,
                 v.created_at decided_at,l.created_at lifted_at'''
    if reports:
        fields += ',r.report_id,r.reporter_id,r.body_bytes,e.created_at'
    if reviewer or not reports:
        fields += ',d.ruling_id,d.body_bytes reason,a.created_at appealed_at,a.result appeal,l.result lift_reason'
    if reviewer:
        fields += ',v.actor decided_by'
    sql = 'SELECT ' + fields + JOINS + 'JOIN events e ON e.id=r.report_id WHERE (?=0 OR r.seq<?)'
    params = (before, before)
    if not reviewer:
        sql += ' AND r.reporter_id=?' if reports else ' AND r.member_id=? AND d.expires_at IS NOT NULL'
        params += (actor,)
    else:
        sql += ' AND r.member_id<>?'
        params += (actor,)
    rows = page(db, sql + ' ORDER BY r.seq DESC LIMIT ?', params)
    for row in rows['items']:
        row['active'] = bool(row['expires_at'] and now < row['expires_at'] and not row['lifted_at'])
        if reviewer:
            own = row['reporter_id'] == actor
            row['can_rule'] = moderator and not own
            original = row.pop('decided_by')
            row['can_lift'] = appeals and not own and original != actor
            if own:
                for key in ('ruling_id', 'reason', 'appealed_at', 'appeal', 'lift_reason'):
                    row.pop(key, None)
        for key in ('appeal', 'lift_reason'):
            if row.get(key):
                receipt = json.loads(row.pop(key))
                row[key + '_id'] = receipt['event_id']
                row[key + '_bytes'] = receipt['body_bytes']
    return rows | {'reviewer': reviewer}
