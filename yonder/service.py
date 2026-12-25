"""Authenticated operations. The caller supplies neither actor nor clock."""

from functools import partial

from . import access, board, dashboard, kernel, members, opportunities, originals
from .contract import adapter
from .domains import OPERATIONS, Access
from .parameters import page_size
from .store import utc_now, wallet
from .validation import domain_model, validate


def invoke(directory, key_hash, action, data, key='', *, clock=utc_now, connection=None, on_commit=None,
           relays=None, source=None):
    """One operation under a verified credential. Source selection never bypasses the query."""
    parsed = validate(action, data, key)
    result = execute(directory, key_hash, action, parsed, key, clock=clock, connection=connection,
                     on_commit=on_commit, relays=relays, source=source)
    return result if isinstance(result, originals.Source) else adapter(OPERATIONS[action].result).validate_python(result)


def execute(directory, key_hash, action, data, key, *, clock=utc_now, connection=None, on_commit=None,
            relays=None, source=None, notes=None):
    """Execute a structurally validated request. Keep semantic checks before checkout."""
    op = OPERATIONS[action]
    if action in ('list', 'post'):
        opportunities.validate(action, data, key)
    if check := getattr(op.owner, 'validate', None):
        check(action, data, key)
    upload = data.get(op.upload)
    model = adapter(domain_model(action))
    if isinstance(upload, originals.Upload):
        parsed = model.dump_python(data | {op.upload: upload.digest})
        parsed[op.upload] = upload
    else:
        parsed = model.dump_python(data)
    return kernel.invoke(directory, key_hash, action, parsed, key, clock=clock, connection=connection,
                         access=access, read=partial(_read, relays=relays, source=source, notes=notes), write=_write,
                         transient=op.access in (Access.RELAY, Access.WAIT), writing=op.access is Access.WRITE,
                         receipt_view=getattr(op.owner, 'receipt_view', None),
                         field=op.upload, on_commit=on_commit)


def _read(call, relays, source, notes):
    db, actor, action, data, now = call.db, call.actor, call.action, call.data, call.now
    op = OPERATIONS[action]
    if op.access is Access.WAIT:
        result = op.owner.transient(call, notes)
    elif op.access is Access.RELAY:
        result = op.owner.transient(call, relays)
    else:
        result = query(db, actor, action, data, now, credential=call.credential)
    if action in ('show', 'attempt', 'failures', 'reports', 'restrictions'):
        originals.evidence(db, result, action, data)
    return originals.project(db, result, source)


def _write(call, event):
    domain = OPERATIONS[call.action].owner
    if domain is members:
        return members.mutate_authenticated(call, event)
    return domain.mutate(call.db, call.actor, call.action, call.data, event, call.now)


def page(db, sql, params, *, cursor='seq', limit):
    rows = [dict(row) for row in db.execute(sql, (*params, limit + 1))]
    more = rows[limit - 1][cursor] if len(rows) > limit else None
    return {'items': rows[:limit], 'next_before': more}


def query(db, actor, action, data, now, *, credential):
    domain = OPERATIONS[action].owner
    if domain is dashboard:
        return dashboard.query(db, actor, action, data, now, board.task_page, credential=credential)

    data.setdefault('before', 0)
    fetch = partial(page, limit=page_size(data))
    # Reuse the same wallet for eligibility and the optional account header.
    funds = None
    if data.get('with_account'):
        data = data.copy()
        del data['with_account']
        funds = wallet(db, actor)
    if domain in (board, opportunities):
        result = domain.query(db, actor, action, data, now, fetch, funds=funds)
    else:
        result = domain.query(db, actor, action, data, now, fetch)
    if funds is not None:
        return result | {'account': dashboard.account(db, actor, now), 'wallet': funds}
    return result
