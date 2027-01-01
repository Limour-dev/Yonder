"""Check Bridge's requests and extract wire constants from an offline JSON API export."""
import argparse
import json
from pathlib import Path


# Minimum inputs Bridge sends. A new required field needs a client decision,
# while additional optional fields or unrelated operations need no release.
INPUTS = {
    'challenge': set(),
    'join': {'invite'},
    'me': set(),
    'pending-mail': {'kind'},
    'unread': {'room_id'},
    'send': {'room_id', 'message_ids', 'body'},
    'outbox': set(), 'cancel-send': {'arrangement_id'},
    'participation': {'room_id', 'choice'},
    'messages': set(), 'originals': set(), 'original': {'event_id'},
    'drafts': set(), 'draft': {'draft_id'}, 'write-draft': {'body'},
    'draft-access': {'draft_id', 'subject', 'permissions'}, 'draft-grants': {'draft_id'},
    'read-chat': {'room_id', 'message_ids'},
    'wait': {'sources', 'timeout_seconds'},
    'question': {'question_id', 'with_source'},
    'message': {'message_id'},
    'download-message': {'query', 'source'},
}
OPTIONAL = {
    'join': {'name'},
    'pending-mail': {'before'},
    'unread': {'after_id', 'through_id'},
}
WRITES = {'join', 'send', 'read-chat', 'participation', 'cancel-send', 'write-draft', 'draft-access'}


def resolve(spec, schema):
    if '$ref' in schema:
        return spec['components']['schemas'][schema['$ref'].split('/')[-1]]
    return schema


def request_fields(spec, name, post, sent):
    schema = resolve(spec, post['requestBody']['content']['application/json']['schema'])
    variants = [schema] if 'properties' in schema else schema['anyOf']
    for variant in variants:
        model = resolve(spec, variant)
        fields = model['properties']
        if set(model.get('required', ())) <= sent and (sent | OPTIONAL.get(name, set())) <= fields.keys():
            return fields
    raise ValueError(f'unsupported request for {name}')


def response_fields(spec, name, post):
    content = post['responses']['200']['content']
    if name.startswith('download-'):
        if 'text/plain' not in content:
            raise ValueError(f'unsupported response for {name}')
        return {}
    schema = resolve(spec, content['application/json']['schema'])
    models = [resolve(spec, v).get('properties', {}) for v in schema.get('anyOf', [schema])]
    if name == 'send':
        # Mail and descriptions have distinct receipts on the same operation.
        return {key: field for model in models for key, field in model.items()}
    return {k: field for k, field in models[0].items() if all(k in m for m in models)}


def check_responses(spec, responses):
    def require(name, fields, *names):
        missing = set(names) - fields.keys()
        if missing:
            raise ValueError(f'unsupported response for {name}: missing {sorted(missing)}')

    def items(name):
        require(name, responses[name], 'items')
        return resolve(spec, responses[name]['items']['items'])['properties']

    def original(name, fields, key):
        require(name, fields, key)
        variants = [resolve(spec, v) for v in fields[key].get('anyOf', ())]
        if not (any(v.get('type') == 'string' for v in variants) and
                any({'source', 'size', 'owner'} <= v.get('properties', {}).keys() for v in variants)):
            raise ValueError(f'unsupported original for {name}')

    require('question', responses['question'], 'source')
    require('challenge', responses['challenge'], 'challenge')
    require('me', responses['me'], 'member_id', 'guild_id')
    require('pending-mail', responses['pending-mail'], 'next_before')
    require('pending-mail', items('pending-mail'), 'room_id', 'kind', 'last_unread_id')
    require('unread', responses['unread'], 'room', 'next_after_id')
    require('send', responses['send'], 'unchanged', 'published', 'original_expires_at')
    message = items('unread')
    require('unread', message, 'sender', 'message_id')
    original('unread', message, 'body')
    require('wait', responses['wait'], 'status', 'events')
    events = responses['wait']['events']['items']
    batch = resolve(spec, {'$ref': events['discriminator']['mapping']['dms']})['properties']
    require('wait', batch, 'kind', 'items', 'position')
    require('wait', resolve(spec, batch['position'])['properties'], 'after')
    require('wait', resolve(spec, batch['items']['items'])['properties'], 'kind', 'room_id', 'message_id')


def generate(spec):
    routes = {post['operationId']: (path, post) for path, methods in spec['paths'].items()
              if (post := methods.get('post'))}
    protocol = routes['protocol'][1]['responses']['200']['content']['application/json']['schema']
    params = resolve(spec, protocol)['properties']
    proofs = [{key: []} for key, scheme in spec['components']['securitySchemes'].items()
              if scheme.get('type') == 'apiKey' and scheme.get('in') == 'header'
              and scheme['name'].lower() == 'authorization']
    fields = {}
    responses = {}
    for name in INPUTS:
        _, post = routes[name]
        security = post.get('security', spec.get('security', []))
        supported = [{}] if name == 'challenge' else proofs
        if not any(rule in supported for rule in security or [{}]):
            raise ValueError(f'unsupported authentication for {name}')
        headers = {p['name'].lower() for p in post.get('parameters', ())
                   if p['in'] == 'header' and p.get('required')}
        if headers != ({'idempotency-key'} if name in WRITES else set()):
            raise ValueError(f'unsupported header for {name}')
        fields[name] = request_fields(spec, name, post, INPUTS[name])
        if name == 'send':
            request_fields(spec, name, post, {'member_id', 'body'})
            request_fields(spec, name, post, {'body', 'describe'})
            request_fields(spec, name, post, {'member_id', 'original_id'})
        responses[name] = response_fields(spec, name, post)
    error = resolve(spec, routes['send'][1]['responses']['400']['content']['application/json']['schema'])
    if not {'outcome', 'recovery'} <= set(error['required']):
        raise ValueError('missing write recovery semantics')
    identifier = responses['me']['member_id']['pattern']
    for name in WRITES:
        schema = resolve(spec, routes[name][1]['responses']['200']['content']['application/json']['schema'])
        for variant in schema.get('anyOf', [schema]):
            model = resolve(spec, variant)
            if ('event_id' not in model.get('required', ()) or
                    model['properties']['event_id'].get('pattern') != identifier):
                raise ValueError(f'expected a required event_id on {name}')
    check_responses(spec, responses)
    sources = fields['wait']['sources']['items']['discriminator']['mapping']
    dm = resolve(spec, {'$ref': sources['dms']})
    sent = {'kind', 'after'}
    if not set(dm['required']) <= sent <= dm['properties'].keys():
        raise ValueError('unsupported request for wait')
    limit = int(fields['wait']['timeout_seconds']['maximum'])
    lines = ['# Generated by bridge/generate_api.py. Do not edit.',
             f"SCHEME = {params['proof_scheme']['default']!r}",
             f"DOMAIN = {params['signature_domain']['default']!r}",
             f'ID_PATTERN = {identifier!r}',
             f'WRITES = {tuple(sorted(WRITES))!r}',
             f'WAIT_SECONDS = {limit}', 'PATHS = {']
    for name in INPUTS:
        lines.append(f'    {name!r}: {routes[name][0]!r},')
    (path, put), = [(path, method) for path, ops in spec['paths'].items()
                    if (method := ops.get('put')) and method['operationId'] == 'upload-send']
    form = put['requestBody']['content']['multipart/form-data']
    if ({name: part['contentType'] for name, part in form['encoding'].items()} !=
            {'metadata': 'application/json', 'original': 'text/plain'} or put['security'] != routes['send'][1]['security']):
        raise ValueError('unsupported upload-send')
    lines.append(f"    'upload-send': {path!r},")
    return '\n'.join([*lines, '}', ''])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('spec', type=Path)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    output = Path(__file__).with_name('api.py')
    try:
        text = generate(json.loads(args.spec.read_bytes()))
    except (KeyError, ValueError) as error:
        parser.error(f'incompatible API document: {error}')
    if args.check:
        if output.read_text(encoding='utf-8') != text:
            parser.error('bridge/api.py is out of date')
    else:
        output.write_text(text, encoding='utf-8')
