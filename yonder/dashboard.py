"""Member summaries composed from the caller's read snapshot, never separate RPCs."""

from . import (arbitration, attempts, bounties, delegation, moderation, names, opportunities,
               polls, social, spaces, task_state)
from .common import DAY_MS
from .parameters import CHAT_PREVIEW
from .store import wallet

BOARD_PREVIEW = 20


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
        'pending_space_count': spaces.pending_count(db, actor, now),
        'review_counts': attempts.review_counts(db, actor),
        **attempts.worker_counts(db, actor),
    }


def collaboration(db, actor, now, identity):
    """Keep pointers, not originals. Public board and chat options never filter these queues."""
    first = {}
    if disputes := attempts.dispute_windows(db, actor, now, identity):
        first['disputes'] = disputes
    if identity['jury_count']:
        first['jury'] = arbitration.first_pending(db, actor, now)
    if grant := delegation.first_pending(db, actor, now):
        first['delegation'] = grant
    if bounty := bounties.first_pending(db, actor, now):
        first['bounty'] = bounty
    if identity['pending_poll_count']:
        first['poll'] = polls.first_pending(db, actor, now)
    if identity['pending_space_count']:
        first['space'] = spaces.first_pending(db, actor, now)
    return first


def query(db, actor, action, data, now, task_page, *, credential):
    identity = account(db, actor, now)
    if action == 'me':
        identity['credential_id'] = credential
        identity['dm_retention'], = db.execute('SELECT dm_retention FROM members WHERE id=?', (actor,)).fetchone()
        recovery = db.execute('SELECT id FROM credentials WHERE member_id=? AND purpose=1 AND revoked_at IS NULL',
                              (actor,)).fetchone()
        if recovery:
            identity['recovery_id'] = recovery[0]
        return identity
    funds = wallet(db, actor)
    if not data.get('skip_tasks'):
        identity['rules'] = dict(contract=task_state.periods({}) | task_state.windows() |
                                 dict(appeal_seconds=arbitration.APPEAL_SECONDS),
                                 lease_days=names.TERM // DAY_MS, renewal_days=names.PRIORITY // DAY_MS)
        identity['tasks'] = task_page(db, actor, 'list', {'before': 0, 'page_size': BOARD_PREVIEW}, now, funds)
    if first := collaboration(db, actor, now, identity):
        identity['collaboration'] = first
    if 'context_room_id' in data:
        identity['context'] = social.dm_context(db, actor, data['context_room_id'], now,
                                                prefetch=data.get('context_prefetch', False))
    return identity | {'wallet': funds,
                       'opportunities': opportunities.alerts(db, actor, now, before=0, limit=0, funds=funds),
                       'work': opportunities.work_summary(db, actor, now),
                       'review_windows': attempts.review_windows(db, actor, now, identity),
                       'chat': social.preview(db, actor, now, data.get('chat_limit', CHAT_PREVIEW))}
