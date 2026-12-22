"""Authenticated operations. The caller supplies neither actor nor clock."""

from functools import partial

from . import access, board, dashboard, kernel, members, opportunities, originals
from .domains import BY_ACTION, TRANSIENT
from .parameters import PAGE_SIZE
from .store import Problem, utc_now, wallet
from .validation import validate


def execute(directory, key_hash, action, data, key='', *, clock=utc_now, connection=None, presence=None):
    """Internal API. Pass a verified fingerprint, directly or via a scoped read session."""
    evidence = None
    if action in ('show', 'failures', 'reports', 'restrictions') and isinstance(data, dict) and 'evidence_id' in data:
        data = data.copy()
        evidence = (data.pop('evidence_id'), data.pop('evidence_offset', None))
    parsed = validate(action, data, key)
    return kernel.invoke(directory, key_hash, action, parsed, key, clock=clock, connection=connection,
                         access=access, read=partial(_read, presence=presence, evidence=evidence), write=_write,
                         transient=action in TRANSIENT)


def _read(call, presence, evidence):
    db, actor, action, data, now = call.db, call.actor, call.action, call.data, call.now
    if action in TRANSIENT:
        return TRANSIENT[action].transient(call, presence)
    result = query(db, actor, action, data, now, credential=call.credential)
    if action in ('show', 'failures', 'reports', 'restrictions'):
        return originals.evidence(db, result, action, evidence, data.get('preview'))
    if action == 'lobby' and 'context_room_id' in data:
        if presence is None:
            raise Problem('unavailable', 'use a running node', 503)
        if data['context_member_id'] != actor or data['context_guild_id'] != call.guild['guild_id']:
            raise Problem('context_owner_mismatch', 'verify guild, member and room before opting in', 403)
        result['context'] = presence.context(db, actor, data['context_room_id'], now,
                                             prefetch=data.get('context_prefetch', False))
    if presence and action in ('people', 'profile'):
        presence.decorate(db, result['items'] if action == 'people' else [result], now)
    return result


def _write(call, event):
    domain = BY_ACTION[call.action]
    if domain is members:
        return members.mutate_authenticated(call, event)
    return domain.mutate(call.db, call.actor, call.action, call.data, event, call.now)


def page(db, sql, params, *, cursor='seq', limit=None):
    if limit is None:
        limit = PAGE_SIZE
    rows = [dict(row) for row in db.execute(sql, (*params, limit + 1))]
    more = rows[limit - 1][cursor] if len(rows) > limit else None
    return {'items': rows[:limit], 'next_before': more}


def query(db, actor, action, data, now, *, credential):
    domain = BY_ACTION[action]
    if domain is dashboard:
        return dashboard.query(db, actor, action, data, now, board.task_page, credential=credential)

    # Reuse the same wallet for eligibility and the optional account header.
    funds = None
    if data.get('with_account'):
        data = data.copy()
        del data['with_account']
        funds = wallet(db, actor)
    if domain in (board, opportunities):
        result = domain.query(db, actor, action, data, now, page, funds=funds)
    else:
        result = domain.query(db, actor, action, data, now, page)
    if funds is not None:
        return result | {'account': dashboard.account(db, actor, now), 'wallet': funds}
    return result
