"""Trusted callers supply domain inputs without transport credentials."""
from pydantic import ValidationError

from . import contract, originals
from .domains import OPERATIONS
from .identity import KEY_CHANGES
from .store import Problem


def domain_model(action):
    if action in KEY_CHANGES:
        return contract.RotationTarget if action == 'rotate' else contract.RecoveryTarget
    if action == 'relay':
        return contract.RelayControl
    return OPERATIONS[action].input


def validate(action, data, key):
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
    upload = data.get(op.upload)
    if isinstance(upload, originals.Upload):
        data = data | {op.upload: upload.digest}
    try:
        parsed = contract.adapter(domain_model(action)).validate_python(data)
    except ValidationError:
        raise Problem('invalid_fields', 'check request fields') from None
    if isinstance(upload, originals.Upload):
        parsed[op.upload] = upload
    return parsed
