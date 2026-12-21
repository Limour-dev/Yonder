"""Check the request envelope, dispatch field validation, then decode wire IDs."""

from .common import ID_CURSORS, REQUEST_KEY, WRITES
from .domains import BY_ACTION
from .parameters import PAGE_SIZE
from .store import Problem

__all__ = ['FIELDS', 'PAGE_SIZE', 'validate']

FIELDS = {action: domain.FIELDS[action] for action, domain in BY_ACTION.items()}


def validate(action, data, key):
    if action not in BY_ACTION:
        raise Problem('unknown_action', 'check CLI help', 404)
    if action in WRITES and not REQUEST_KEY.fullmatch(key):
        raise Problem('invalid_key', 'provide a stable Idempotency-Key')
    if type(data) is not dict:
        raise Problem('invalid_fields', 'expected a JSON object')
    BY_ACTION[action].validate(action, data, key)
    return parse_ids(action, data)


def parse_ids(action, data):
    parsed = data.copy()
    for field, value in data.items():
        if field.endswith('_id') or (field == 'before' and action in ID_CURSORS and value):
            parsed[field] = int(value, 16)
        elif field.endswith('_ids'):
            parsed[field] = [int(item, 16) for item in value]
    return parsed
