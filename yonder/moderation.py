"""Private originals and unexpired terms on older ledgers only. No new rulings.

Keep the original scopes, lift and wall-clock boundary. A private statement by
itself has no effect, financial or otherwise. Enforcement never reads evidence.
"""
from . import originals
from .codes import SCOPE
from .store import Problem

SCOPES = {
    'social': {'introduce', 'meet', 'group', 'send', 'open-poll', 'open-space-poll', 'poll-vote',
               'post-issue', 'define-relation', 'relate', 'create-clause', 'edit-clause',
               'register-question', 'make-promise', 'attach-promise', 'back-promise',
               'resolve-chat', 'propose-record', 'approve-record',
               'grant-entry', 'transfer-grant', 'place-reference', 'create-space', 'write-draft', 'draft-access',
               'publish-article', 'article-access'},
    'trade': {'create-object', 'create-fund', 'give-object', 'offer-key', 'place-object', 'open-interior',
              'fix-object', 'invite', 'back-promise'},
}


def enforce(call, *, action=None, actor=None):
    db, data, now = call.db, call.data, call.now
    actor = call.actor if actor is None else actor
    action = action or call.action
    if ((action == 'article-access' and data.get('guild_only')) or
            (action == 'draft-access' and ('space_only' in data or 'revoke_member_id' in data
                                           or data.get('space_access') == 'none'))):
        return
    if action == 'say':
        action = 'send'
    if action == 'send' and 'object_ids' in data:
        enforce(call, action='give-object', actor=actor)
    for scope, actions in SCOPES.items():
        if action in actions and db.execute('''SELECT 1 FROM reports r JOIN rulings d USING(report_id)
                WHERE r.member_id=? AND d.scope=? AND d.expires_at>?
                AND NOT EXISTS (SELECT 1 FROM events WHERE object_id=d.ruling_id AND action=24) LIMIT 1''',
                (actor, SCOPE.index(scope), now)).fetchone():
            raise Problem('restricted', 'an earlier term is still in force', 403)


def query(call, ref, action):
    """Exact private receipt only. Filter the audience before resolving any text."""
    if action == 'report':
        sql = '''SELECT r.body_bytes,d.scope,d.expires_at,l.created_at lifted_at
                 FROM reports r LEFT JOIN rulings d USING(report_id)
                 LEFT JOIN events l ON l.object_id=d.ruling_id AND l.action=24
                 WHERE r.report_id=? AND r.reporter_id=?'''
    else:
        sql = '''SELECT d.body_bytes,d.scope,d.expires_at,l.created_at lifted_at,
                        a.id reply_id,a.result->>'body_bytes' reply_bytes,
                        l.id release_id,l.result->>'body_bytes' release_bytes
                 FROM reports r JOIN rulings d USING(report_id)
                 LEFT JOIN events l ON l.object_id=d.ruling_id AND l.action=24
                 LEFT JOIN events a ON a.object_id=d.ruling_id AND a.action=25
                 WHERE d.ruling_id=? AND r.member_id=? AND d.expires_at IS NOT NULL'''
    row = call.db.execute(sql, (ref, call.actor)).fetchone()
    if not row:
        raise Problem('not_found', 'check the receipt and its audience', 404)
    result = dict(view='sealed', entry_id=ref, body=originals.Span(ref, 0, row['body_bytes']),
                  scope=SCOPE[row['scope']] if row['scope'] is not None else None,
                  expires_at=row['expires_at'], lifted_at=row['lifted_at'])
    if action == 'restrict':
        for field in ('reply', 'release'):
            if event := row[field + '_id']:
                result[field] = originals.Span(event, 0, row[field + '_bytes'])
    return result
