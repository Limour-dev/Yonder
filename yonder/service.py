"""Authenticated operations. The caller supplies neither actor nor clock."""

from dataclasses import replace

from . import access, dashboard, kernel, originals
from .contract import adapter
from .domains import OPERATIONS, Access
from .store import Problem, utc_now, wallet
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
    if source and op.paged_originals:
        # A keyset row is stable even when new arrivals push it off the page.
        # Keep all scope/visibility filters; project still matches the exact original.
        pos, sep, _ = source.partition('.')
        if not sep or not pos.isdigit() or not 0 < int(pos) < (1 << 63) - 1:
            raise Problem('not_found', 'original unavailable', 404, recovery='refresh')
        parsed['before'] = min(parsed.get('before') or (1 << 63) - 1, int(pos) + 1)
        parsed['page_size'] = 1

    def read(call):
        if op.access is Access.READ:
            funds = wallet(call.db, call.actor) if parsed.pop('with_account', False) else None
            parsed.setdefault('before', 0)
            result = op.handler(replace(call, funds=funds))
            if funds is not None:
                result |= {'account': dashboard.account(call.db, call.actor, call.now), 'wallet': funds}
        else:
            result = op.handler(call, relays if op.access is Access.RELAY else notes)
        return originals.project(call.db, result, source)

    return kernel.invoke(directory, key_hash, action, parsed, key, clock=clock, connection=connection,
                         access=access, read=read, op=op, on_commit=on_commit)
