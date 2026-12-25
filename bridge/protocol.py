"""facility/1 lives entirely inside a private letter's original text."""
import json


PROTOCOL = 'facility/1'


def unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError('duplicate key')
    return obj


def reply(body, facility):
    try:
        data = json.loads(body, object_pairs_hook=unique)
    except (ValueError, RecursionError):
        return None
    if not isinstance(data, dict) or data.get('protocol') != PROTOCOL:
        return None
    if data == {'protocol': PROTOCOL, 'action': 'describe'}:
        return {'protocol': PROTOCOL, 'action': 'manifest', 'operations': facility.MANIFEST}
    # Results and notifications must not trigger another machine's reply.
    if data.get('action') != 'invoke':
        return None
    result = {'protocol': PROTOCOL, 'action': 'result'}
    request_id = data.get('request_id')
    if not isinstance(request_id, str) or not request_id.strip():
        return result | {'error': 'invalid_request'}
    result['request_id'] = request_id
    if (data.keys() != {'protocol', 'action', 'request_id', 'operation', 'arguments'} or
            not isinstance(data['operation'], str)):
        return result | {'error': 'invalid_request'}
    return result | facility.invoke(data['operation'], data['arguments'])
