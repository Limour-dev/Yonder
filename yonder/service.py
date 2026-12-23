"""Authenticated operations. The caller supplies neither actor nor clock."""

from functools import partial

from . import access, board, dashboard, kernel, members, opportunities, originals
from .domains import BY_ACTION, TRANSIENT
from .common import READ_ACTIONS
from .parameters import PAGE_SIZE
from .projection import describe_originals, limit_page
from .store import Problem, utc_now, wallet
from .validation import validate


def execute(directory, key_hash, action, data, key='', *, clock=utc_now, connection=None, relays=None):
    """Internal API. Pass a verified fingerprint, directly or via a scoped read session."""
    evidence = None
    limit = None
    if action in READ_ACTIONS and isinstance(data, dict) and 'page_size' in data:
        data = data.copy()
        limit = data.pop('page_size')
        if type(limit) is not int or not 1 <= limit <= PAGE_SIZE:
            raise Problem('invalid_fields', f'expected page_size in 1..{PAGE_SIZE}')
    if action in ('show', 'failures', 'reports', 'restrictions') and isinstance(data, dict) and 'evidence_id' in data:
        data = data.copy()
        evidence = (data.pop('evidence_id'), data.pop('body_offset', None))
    parsed = validate(action, data, key)
    return kernel.invoke(directory, key_hash, action, parsed, key, clock=clock, connection=connection,
                         access=access, read=partial(_read, relays=relays, evidence=evidence, limit=limit), write=_write,
                         transient=action in TRANSIENT)


def _read(call, relays, evidence, limit):
    db, actor, action, data, now = call.db, call.actor, call.action, call.data, call.now
    if action in TRANSIENT:
        result = TRANSIENT[action].transient(call, relays)
    else:
        result = query(db, actor, action, data, now, credential=call.credential)
    if limit is not None:
        limit_page(action, result, limit)
    if action in ('show', 'failures', 'reports', 'restrictions'):
        scope = data if limit is None else data | {'page_size': limit}
        result = originals.evidence(db, result, action, evidence, scope)
    if 'body_part' not in result:
        describe_originals(action, result)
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
