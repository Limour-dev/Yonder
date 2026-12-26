"""Member summaries composed from the caller's read snapshot, never separate RPCs."""

from dataclasses import replace
from . import inbox, moderation, names, notices, polls, spaces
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


def outstanding(db, actor):
    return db.execute('''SELECT count(*) FROM promises WHERE issuer=? AND completion_id IS NULL
                         AND (space_id IS NULL OR space_id IN (SELECT space_id FROM space_members WHERE member_id=?))''',
                      (actor, actor)).fetchone()[0]

def account(db, actor, now):
    """Identity and personal queues, never credentials."""
    return identity(db, actor, now) | {
        'outstanding_promises': outstanding(db, actor),
        'pending_poll_count': polls.pending_count(db, actor, now),
        'pending_space_count': spaces.pending_count(db, actor, now),
    }


def collaboration(db, actor, now, identity):
    """Keep pointers, not originals. Public board and chat options never filter these queues."""
    first = {}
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
                    outstanding_promises=outstanding(db, actor))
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
        info['rules'] = dict(lease_days=names.TERM // DAY_MS, renewal_days=names.PRIORITY // DAY_MS)
        if limit := data.get('issue_limit', QUERY_PAGE_SIZE):
            board = replace(call, action='issues', data={'before': 0, 'page_size': limit})
            info['issues'] = notices.query(board)
    if first := collaboration(db, actor, now, info):
        info['collaboration'] = first
    if 'context_room_id' in data:
        info['context'] = inbox.dm_context(db, actor, data['context_room_id'], now,
                                                prefetch=data.get('context_prefetch', False))
    return info | {
        'wallet': funds,
        'chat': inbox.preview(db, actor, now, data.get('chat_limit', CHAT_PREVIEW) if action == 'lobby' else 0),
    }
