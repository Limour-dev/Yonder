"""Member summaries composed from the caller's read snapshot, never separate RPCs."""

from . import (arbitration, attempts, board, bounties, delegation, inbox, moderation, names, opportunities,
               polls, spaces, task_state)
from .common import DAY_MS
from .parameters import CHAT_PREVIEW, QUERY_PAGE_SIZE
from .store import wallet


def identity(db, actor, now):
    row = db.execute('''SELECT m.id member_id,m.joined_at,i.issuer invited_by
                        FROM members m JOIN invites i ON m.invite_id=i.id WHERE m.id=?''',
                     (actor,)).fetchone()
    return dict(row) | names.identity(db, actor, now) | {
        'duties': {role: moderation.officer(db, role) for role in moderation.DUTIES},
    }


def account(db, actor, now):
    """Identity and personal queues, never credentials."""
    return identity(db, actor, now) | {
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


def query(call):
    db, actor, action, data, now = call.db, call.actor, call.action, call.data, call.now
    if action == 'attention':
        mail = inbox.dm_summary(db, actor)
        return dict(member_id=actor, dm_unread=mail.count, dm_state=mail.state,
                    opportunities=opportunities.alerts(db, actor, now, before=0, limit=0)['total'],
                    submitted=attempts.review_counts(db, actor)['submitted'],
                    jury_count=arbitration.pending_count(db, actor, now))
    if action == 'me':
        info = account(db, actor, now) if data.get('with_queues') else identity(db, actor, now)
        info['credential_id'] = call.credential
        info['dm_retention'], = db.execute('SELECT dm_retention FROM members WHERE id=?', (actor,)).fetchone()
        recovery = db.execute('SELECT id FROM credentials WHERE member_id=? AND purpose=1 AND revoked_at IS NULL',
                              (actor,)).fetchone()
        if recovery:
            info['recovery_id'] = recovery[0]
        return info
    info = account(db, actor, now)
    funds = wallet(db, actor)
    if action == 'lobby':
        info['rules'] = dict(contract=task_state.periods({}) | task_state.windows() |
                                 dict(appeal_seconds=arbitration.APPEAL_SECONDS),
                                 lease_days=names.TERM // DAY_MS, renewal_days=names.PRIORITY // DAY_MS)
        if limit := data.get('task_limit', QUERY_PAGE_SIZE):
            info['tasks'] = board.task_page(db, actor, 'list', {'before': 0, 'page_size': limit}, now, funds)
    if first := collaboration(db, actor, now, info):
        info['collaboration'] = first
    if 'context_room_id' in data:
        info['context'] = inbox.dm_context(db, actor, data['context_room_id'], now,
                                                prefetch=data.get('context_prefetch', False))
    return info | {
        'wallet': funds,
        'opportunities': opportunities.alerts(db, actor, now, before=0, limit=0, funds=funds),
        'work': opportunities.work_summary(db, actor, now),
        'review_windows': attempts.review_windows(db, actor, now, info),
        'chat': inbox.preview(db, actor, now, data.get('chat_limit', CHAT_PREVIEW) if action == 'lobby' else 0),
    }
