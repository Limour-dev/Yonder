"""Authenticated operations. The caller supplies neither actor nor clock."""

from dataclasses import dataclass
from functools import partial

from . import access, dashboard, kernel, originals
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
    if op.validate:
        op.validate(action, data, key)
    upload = data.get(op.upload)
    model = adapter(domain_model(action))
    if isinstance(upload, originals.Upload):
        parsed = model.dump_python(data | {op.upload: upload.digest})
        parsed[op.upload] = upload
    else:
        parsed = model.dump_python(data)
    return kernel.invoke(directory, key_hash, action, parsed, key, clock=clock, connection=connection,
                         access=access, read=partial(_read, relays=relays, source=source, notes=notes), write=op.handler,
                         transient=op.access in (Access.RELAY, Access.WAIT, Access.SIGNAL), writing=op.access is Access.WRITE,
                         receipt_view=op.receipt_view,
                         field=op.upload, on_commit=on_commit)


def _read(call, relays, source, notes):
    op = OPERATIONS[call.action]
    if op.access in (Access.WAIT, Access.SIGNAL):
        result = op.handler(call, notes)
    elif op.access is Access.RELAY:
        result = op.handler(call, relays)
    else:
        result = query(op.handler, call)
    return originals.project(call.db, result, source)


def page(db, sql, params, *, cursor='seq', limit):
    rows = [dict(row) for row in db.execute(sql, (*params, limit + 1))]
    more = rows[limit - 1][cursor] if len(rows) > limit else None
    return {'items': rows[:limit], 'next_before': more}


@dataclass(frozen=True)
class ReadContext:
    limit: int
    credential: int
    funds: dict | None

    def __call__(self, db, sql, params, *, cursor='seq', limit=None):
        return page(db, sql, params, cursor=cursor, limit=self.limit if limit is None else limit)


def query(handler, call):
    data = {'before': 0, **call.data}
    funds = wallet(call.db, call.actor) if data.pop('with_account', False) else None
    context = ReadContext(page_size(data), call.credential, funds)
    result = handler(call.db, call.actor, call.action, data, call.now, context)
    if funds is not None:
        return result | {'account': dashboard.account(call.db, call.actor, call.now), 'wallet': funds}
    return result
