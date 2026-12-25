"""facility/1 lives entirely inside a private letter's original text."""
import json


PROTOCOL = 'facility/1'


def unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError('duplicate key')
    return obj


def invalid_constant(value):
    raise ValueError('non-finite JSON number')


async def reply(letter, manifest, invoke, *, unhandled=None):
    try:
        data = json.loads(letter.body, object_pairs_hook=unique, parse_constant=invalid_constant)
    except (ValueError, RecursionError):
        return unhandled
    if not isinstance(data, dict) or data.get('protocol') != PROTOCOL:
        return unhandled
    if data.get('action') == 'describe':
        return {'protocol': PROTOCOL, 'action': 'manifest', 'operations': manifest}
    # Results and notifications must not trigger another machine's reply.
    if data.get('action') != 'invoke':
        return unhandled
    result = {'protocol': PROTOCOL, 'action': 'result'}
    request_id = data.get('request_id')
    if not isinstance(request_id, str) or not request_id.strip():
        return result | {'error': 'invalid_request'}
    result['request_id'] = request_id
    if not isinstance(data.get('operation'), str) or 'arguments' not in data:
        return result | {'error': 'invalid_request'}
    payload = await invoke(letter, data)
    if not isinstance(payload, dict) or ('output' in payload) == ('error' in payload):
        raise ValueError('invoke must return exactly one of output or error')
    if payload.keys() & result.keys():
        raise ValueError('invoke cannot override the result envelope')
    return result | payload
