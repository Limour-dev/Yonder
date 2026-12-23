"""Bounded, signed structured requests and resumable responses."""

from base64 import b64encode
from contextlib import ExitStack
from hashlib import sha256
import json

from pydantic import ValidationError

from . import contract, originals, rpc
from .access import authenticate, fingerprint as signing_key
from .common import encoded_size, encoded_slice, unique_fields
from .secret_files import read_input
from .store import Problem, utc_now


def decode_json(raw):
    data = json.loads(raw.decode(), object_pairs_hook=unique_fields)
    encoded_size(data, float('inf'))  # reject unpaired UTF-16 surrogates in escaped JSON
    return data


def reply_page(result, cursor):
    """Only large structured fields travel separately. Re-run authorization for each read."""
    if cursor is None and encoded_size(result, rpc.MAX_REPLY) < rpc.MAX_REPLY - 1024:
        return 200, result
    if cursor is None:
        inline, large = {}, {}
        budget = rpc.MAX_REPLY // 4
        for name, value in result.items():
            size = encoded_size(value, budget)
            if size > budget:
                large[name] = value
            else:
                inline[name] = value
                budget -= size
        offset = 0
    else:
        fields = cursor.get('fields')
        if not isinstance(fields, list) or not all(type(k) is str and k in result for k in fields):
            return 409, {'error': 'state_changed'}
        inline, large = {}, {k: result[k] for k in fields}
        offset = cursor['offset']
    size, digest, part = encoded_slice(large, offset, rpc.MAX_REPLY // 2)
    if offset >= size or (cursor and cursor['sha256'] != digest):
        return 409, {'error': 'state_changed', 'hint': 'refresh the original request'}
    return 200, dict(inline=inline, reply_part=b64encode(part).decode(),
                     sha256=digest, offset=offset, fields=list(large), size=size)


def receive_packet(directory, handle, action, data, key, *, connection, clock=utc_now):
    """A large structured request is inert until its signed digest is verified."""
    manifest = data['packet']
    if not isinstance(manifest, dict) or data.keys() != ({'packet', 'invite'} if action == 'join' else {'packet'}):
        raise Problem('invalid_fields', 'expected a request packet')
    originals.validate(manifest)
    with connection as db, ExitStack() as stack:
        if action == 'join':
            if not isinstance(data['invite'], str) or not db.execute(
                    'SELECT 1 FROM invite_status WHERE digest=?', (sha256(data['invite'].encode()).digest(),)).fetchone():
                raise Problem('invalid_invite', 'check invitation', 403)
        else:
            authenticate(db, signing_key(handle), action, data, clock())
        packet = data.copy()
        offset = originals.stage(directory, handle, action, key, packet, stack, 'packet')
        if offset is not None:
            return offset
        raw = read_input(packet['packet'])
        if sha256(raw).hexdigest() != manifest['sha256']:
            raise Problem('invalid_original', 'retry complete input')
        try:
            result = decode_json(raw)
        except (ValueError, RecursionError):
            raise Problem('invalid_json', 'expected UTF-8 JSON') from None
        try:
            result = contract.adapter(contract.operation_input(action)).validate_python(result)
        except ValidationError:
            raise Problem(contract.INVALID_FIELDS['error'], contract.INVALID_FIELDS['hint']) from None
        if 'read_session' in result or (action == 'join' and result['invite'] != data['invite']):
            raise Problem('invalid_fields', 'check original request')
        return result
