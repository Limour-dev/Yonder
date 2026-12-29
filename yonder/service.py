"""Authenticated operations. The caller supplies neither actor nor clock."""

from dataclasses import replace

from . import access, dashboard, delivery, kernel, originals
from .contract import adapter
from .domains import OPERATIONS, Access
from .store import utc_now, wallet
from .validation import validate


def invoke(directory, key_hash, action, data, key='', *, clock=utc_now, connection=None, on_commit=None,
           relays=None, source=None, upload=None):
    """One operation under a verified credential. Source selection never bypasses the query."""
    fields = validate(action, data, key, upload=upload)
    result = execute(directory, key_hash, action, fields, key, clock=clock, connection=connection,
                     on_commit=on_commit, relays=relays, source=source, upload=upload)
    return result if isinstance(result, originals.Source) else adapter(OPERATIONS[action].result).validate_python(result)


def execute(directory, key_hash, action, data, key, *, clock=utc_now, connection=None, on_commit=None,
            relays=None, source=None, live=None, upload=None):
    """Execute a structurally validated request. Keep semantic checks before checkout."""
    op = OPERATIONS[action]
    if op.validate:
        op.validate(action, data, key)
    parsed = adapter(op.domain_input).dump_python(data)
    if source and op.paged_originals:
        parsed = originals.locate(parsed, source)

    def read(call):
        if op.access is Access.READ:
            funds = wallet(call.db, call.actor) if parsed.pop('with_account', False) else None
            parsed.setdefault('before', 0)
            result = op.handler(replace(call, funds=funds))
            if funds is not None:
                result |= {'account': dashboard.account(call.db, call.actor, call.now), 'wallet': funds}
        else:
            result = op.handler(call, relays if op.access is Access.RELAY else live)
        return originals.project(call.db, result, source)

    return kernel.invoke(directory, key_hash, action, parsed, key, clock=clock, connection=connection,
                         access=access, read=read, op=op, upload=upload, defer=delivery.defer, on_commit=on_commit)
