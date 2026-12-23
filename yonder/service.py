"""Authenticated operations. The caller supplies neither actor nor clock."""

from functools import partial

from . import access, board, dashboard, kernel, members, opportunities, originals
from .domains import BY_ACTION, TRANSIENT
from .parameters import PAGE_SIZE
from .projection import limit_page
from .store import utc_now, wallet
from .validation import validate


def execute(directory, key_hash, action, data, key='', *, clock=utc_now, connection=None, relays=None, source=None):
    """One operation under a verified credential. Source selection never bypasses the query."""
    limit = data.get('page_size') if isinstance(data, dict) else None
    parsed = validate(action, data, key)
    parsed.pop('page_size', None)
    return kernel.invoke(directory, key_hash, action, parsed, key, clock=clock, connection=connection,
                         access=access, read=partial(_read, relays=relays, source=source, limit=limit), write=_write,
                         transient=action in TRANSIENT)


def _read(call, relays, source, limit):
    db, actor, action, data, now = call.db, call.actor, call.action, call.data, call.now
    if action in TRANSIENT:
        result = TRANSIENT[action].transient(call, relays)
    else:
        result = query(db, actor, action, data, now, credential=call.credential)
    if limit is not None:
        limit_page(action, result, limit)
    if action in ('show', 'failures', 'reports', 'restrictions'):
        originals.evidence(result, action, data.get('preview'))
    return originals.project(db, result, source)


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
