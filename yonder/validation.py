"""Direct service calls use domain fields and the same upload metadata as signed requests."""
from pydantic import ValidationError

from . import contract
from .domains import OPERATIONS
from .store import Problem


def validate(action, data, key, *, upload):
    op = OPERATIONS.get(action)
    if not op:
        raise Problem('unknown_action', 'check the action name', 404)
    if not op.readable:
        try:
            contract.adapter(op.key).validate_python(key)
        except ValidationError:
            raise Problem('invalid_key', 'provide a stable Idempotency-Key') from None
    if not isinstance(data, dict):
        raise Problem('invalid_fields', 'expected a JSON object')
    if upload is not None and not op.upload:
        raise Problem('invalid_fields', 'check request fields')
    model = op.metadata(action) if upload is not None else op.domain_input
    try:
        return contract.adapter(model).validate_python(data)
    except ValidationError:
        raise Problem('invalid_fields', 'check request fields') from None
