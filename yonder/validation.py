"""Convert validated public inputs into the identifiers used by the ledger."""
from pydantic import ValidationError

from . import contract, originals
from .common import ID_CURSORS, WRITES, original_field
from .domains import BY_ACTION
from .identity import KEY_CHANGES
from .store import Problem


def validate(action, data, key):
    if action not in BY_ACTION:
        raise Problem('unknown_action', 'check the action name', 404)
    if action in WRITES:
        try:
            contract.adapter(contract.key_type(action)).validate_python(key)
        except ValidationError:
            raise Problem('invalid_key', 'provide a stable Idempotency-Key') from None
    if not isinstance(data, dict):
        raise Problem('invalid_fields', 'expected a JSON object')
    # Internal callers use the very same contract. Authentication has already
    # consumed the candidate proof and relay ticket key, neither enters a receipt.
    field = original_field(action)
    upload = data.get(field)
    if isinstance(upload, originals.Upload):
        data = data | {field: upload.digest}
    model = contract.INPUTS[action]
    if action in KEY_CHANGES:
        model = contract.RotationTarget if action == 'rotate' else contract.RecoveryTarget
    elif action == 'relay':
        model = contract.RelayControl
    try:
        data = contract.adapter(model).validate_python(data)
    except ValidationError:
        raise Problem('invalid_fields', 'check request fields') from None
    if isinstance(upload, originals.Upload):
        data[field] = upload
    if action in ('list', 'post'):
        BY_ACTION['opportunities'].validate(action, data, key)
    if check := getattr(BY_ACTION[action], 'validate', None):
        check(action, data, key)
    return parse_ids(action, data)


def parse_ids(action, data):
    parsed = data.copy()
    for field, value in data.items():
        if field.endswith('_id') or (field == 'before' and action in ID_CURSORS and value):
            parsed[field] = int(value, 16)
        elif field.endswith('_ids'):
            parsed[field] = [int(item, 16) for item in value]
    return parsed
