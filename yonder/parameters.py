"""Shared wire field checks and conversion; no service or domain imports."""

import re

from .common import ID_CURSORS, valid_id
from .store import MAX_G, Problem

MAX_DURATION = 2**31 - 1  # positive signed 32-bit seconds; not a policy default
MAX_EXCLUSIONS = 64
PAGE_SIZE = 20


def cursor_field(action, data, fields):
    if action in ID_CURSORS and data.get('before') != 0:
        if not valid_id(data.get('before')):
            raise Problem('invalid_fields', f'use next_before from {action}')
        fields['before'] = 16


def check_fields(data, fields, *, allow_empty=(), bounds=None):
    if data.keys() != fields.keys():
        raise Problem('invalid_fields', 'check required fields and remove extra ones')
    for field, limit in fields.items():
        value = data[field]
        if field in allow_empty and value == '':
            continue
        if limit is bool:
            if value is not True:
                raise Problem('invalid_fields', f'set {field} to true or omit it')
        elif limit is int:
            lower = 0 if field in ('before', 'body_offset') else 1
            upper = MAX_DURATION if field.endswith('_seconds') else MAX_G
            if bounds and field in bounds:
                lower, upper = bounds[field]
            if type(value) is not int or not lower <= value <= upper:
                raise Problem('invalid_integer', f'{field}: expected integer {lower}..{upper}')
        elif limit is list:
            if (type(value) is not list or not 1 <= len(value) <= MAX_EXCLUSIONS or
                    any(not valid_id(v) for v in value) or
                    len(set(value)) != len(value)):
                raise Problem('invalid_fields', f'{field}: expected 1..{MAX_EXCLUSIONS} distinct IDs')
        elif limit is not str and callable(limit):
            limit(value)
        elif field.endswith('_id'):
            if not valid_id(value):
                raise Problem('invalid_text', f'{field}: expected a positive 63-bit ID in 16 lowercase hex digits')
        elif type(value) is not str or not value.strip() or '\x00' in value:
            raise Problem('invalid_text', f'{field}: expected nonblank text without NUL')
        elif field.endswith('_hash'):
            if len(value) != limit or not re.fullmatch('[a-f0-9]+', value):
                raise Problem('invalid_text', f'{field}: expected {limit} lowercase hex digits')
        elif limit is not str and len(value) > limit:
            raise Problem('invalid_text', f'check {field} format and length (max {limit})')
