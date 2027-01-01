"""Bind a verified credential and domain inputs to one operation, before checkout."""

from dataclasses import KW_ONLY, dataclass, replace
from functools import cached_property

from . import access, dashboard, kernel, originals
from .contract import adapter
from .domains import OPERATIONS, READABLE, Access, Operation
from .store import connect, utc_now, wallet
from .validation import validate


@dataclass(frozen=True, repr=False)
class Intent:
    """Structurally validated input. Each execution gets fresh fields and authority."""
    handle: str
    action: str
    data: dict
    key: str = ''
    _: KW_ONLY
    source: str | None = None
    upload: originals.Upload | None = None

    @cached_property
    def operation(self) -> Operation:
        return OPERATIONS[self.action]

    def prepare(self):
        op = self.operation
        if op.validate:
            op.validate(self.action, self.data, self.key)
        fields = adapter(op.domain_input).dump_python(self.data)
        if self.source and op.paged_originals:
            return originals.locate(fields, self.source)
        return fields

    def read(self, call, live):
        op = self.operation
        result = op.handler(call, live) if op.transient else query(call, op.handler)
        return originals.project(call.db, result, self.source, reader=call.actor, visibility=READABLE)


def query(call, handler):
    funds = wallet(call.db, call.actor) if call.data.pop('with_account', False) else None
    call.data.setdefault('before', 0)
    result = handler(replace(call, funds=funds))
    if funds is not None:
        result |= {'account': dashboard.account(call.db, call.actor, call.now), 'wallet': funds}
    return result


def execute(directory, intent: Intent, *, clock=utc_now, connection=None, on_commit=None, live=None):
    if connection is None:
        connection = connect(directory)
    return kernel.invoke(intent, connection, access=access, clock=clock, on_commit=on_commit, live=live)


def invoke(directory, key_hash, action, data, key='', *, clock=utc_now, connection=None, on_commit=None,
           relays=None, source=None, upload=None):
    """Direct calls supply domain fields rather than a validated transport model."""
    fields = validate(action, data, key, upload=upload)
    intent = Intent(key_hash, action, fields, key, source=source, upload=upload)
    live = relays if intent.operation.access is Access.RELAY else None
    result = execute(directory, intent, clock=clock, connection=connection, on_commit=on_commit, live=live)
    if action == 'wait':
        result.pop('_public_stream', None)
    return result if isinstance(result, originals.Source) else adapter(intent.operation.result).validate_python(result)
