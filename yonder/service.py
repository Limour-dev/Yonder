"""Authenticated operations. The caller supplies neither actor nor clock."""

from functools import partial

from . import access, board, dashboard, kernel, members, opportunities
from .domains import BY_ACTION, TRANSIENT
from .parameters import PAGE_SIZE
from .store import utc_now
from .validation import validate


def execute(directory, key_hash, action, data, key='', *, clock=utc_now, connection=None, presence=None):
    """Internal API. Pass a verified fingerprint, directly or via a scoped read session."""
    parsed = validate(action, data, key)
    return kernel.invoke(directory, key_hash, action, parsed, key, clock=clock, connection=connection,
                         access=access, read=partial(_read, presence=presence), write=_write,
                         transient=action in TRANSIENT)


def _read(call, presence):
    db, actor, action, data, now = call.db, call.actor, call.action, call.data, call.now
    if action in TRANSIENT:
        return TRANSIENT[action].transient(call, presence)
    result = query(db, actor, action, data, now, credential=call.credential)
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


def query(db, actor, action, data, now, funds=None, *, credential=None):
    if data.get('with_account'):
        return dashboard.with_account(db, actor, action, data, now, query)
    domain = BY_ACTION[action]
    if domain is dashboard:
        return dashboard.query(db, actor, action, data, now, board.task_page, credential=credential)
    if domain in (board, opportunities):
        return domain.query(db, actor, action, data, now, page, funds=funds)
    return domain.query(db, actor, action, data, now, page)
