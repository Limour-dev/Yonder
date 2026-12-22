"""Member summaries composed from the caller's read snapshot, never separate RPCs."""

from . import (arbitration, attempts, bounties, delegation, handoffs, library, moderation, names, opportunities,
               peer_review, polls, social, spaces)
from .parameters import PAGE_SIZE, check_fields
from .store import wallet

FIELDS = {'me': {}, 'lobby': {}}


def validate(action, data, key):
    fields = FIELDS[action].copy()
    if action == 'lobby':
        if 'context_room_id' in data:
            fields.update(context_room_id=16, context_guild_id=16, context_member_id=16)
            if 'context_prefetch' in data:
                fields['context_prefetch'] = bool
        if 'chat_limit' in data:
            fields['chat_limit'] = int
        if 'skip_tasks' in data:
            fields['skip_tasks'] = bool
    check_fields(data, fields, bounds={'chat_limit': (0, PAGE_SIZE)})


def account(db, actor, now):
    """Safe for nested headers and the lobby: credentials are exclusive to me."""
    row = db.execute('''SELECT m.id member_id,m.joined_at,i.issuer invited_by
                        FROM members m JOIN invites i ON m.invite_id=i.id WHERE m.id=?''',
                     (actor,)).fetchone()
    return dict(row) | names.identity(db, actor, now) | {
        'duties': {role: moderation.officer(db, role) for role in moderation.DUTIES},
        'has_accepted_task': attempts.has_accepted_task(db, actor),
        'jury_count': arbitration.pending_count(db, actor, now),
        'pending_poll_count': polls.pending_count(db, actor, now),
        'request_counts': peer_review.counts(db, actor, now),
        'pending_handoff_count': handoffs.pending_count(db, actor, now),
        'pending_space_count': spaces.pending_count(db, actor, now),
        'review_counts': attempts.review_counts(db, actor),
        **attempts.worker_counts(db, actor),
    }


def collaboration(db, actor, now, identity):
    """Only the first ID and time per nonempty queue, from the same snapshot as the counts."""
    first = {}
    if identity['jury_count']:
        first['jury'] = arbitration.first_pending(db, actor, now)
    if grant := delegation.first_pending(db, actor, now):
        first['delegation'] = grant
    if bounty := bounties.first_pending(db, actor, now):
        first['bounty'] = bounty
    if identity['pending_poll_count']:
        first['poll'] = polls.first_pending(db, actor, now)
    if identity['pending_handoff_count']:
        first['handoff'] = handoffs.first_pending(db, actor, now)
    if identity['pending_space_count']:
        first['space'] = spaces.first_pending(db, actor, now)
    for status, count in identity['request_counts'].items():
        if count:
            first[status] = peer_review.first_request(db, actor, now, status)
    return first


def query(db, actor, action, data, now, task_page, *, credential):
    identity = account(db, actor, now)
    if action == 'me':
        identity['credential_id'] = credential
        recovery = db.execute('SELECT id FROM credentials WHERE member_id=? AND purpose=1 AND revoked_at IS NULL',
                              (actor,)).fetchone()
        if recovery:
            identity['recovery_id'] = recovery[0]
        return identity
    funds = wallet(db, actor)
    if not data.get('skip_tasks'):
        identity['tasks'] = task_page(db, actor, 'list', {'before': 0}, now, funds)
        if first := collaboration(db, actor, now, identity):
            identity['collaboration'] = first
    if 'context_room_id' in data:
        identity['context'] = social.dm_context(db, actor, data['context_room_id'], now,
                                                prefetch=data.get('context_prefetch', False))
    return identity | {'wallet': funds,
                       'opportunities': opportunities.alerts(db, actor, now, before=0, limit=0, funds=funds),
                       'work': opportunities.work_summary(db, actor, now),
                       'review_windows': attempts.review_windows(db, actor, now, identity),
                       'questions': library.question_counts(db, actor),
                       'chat': social.preview(db, actor, now, data.get('chat_limit', 10))}
