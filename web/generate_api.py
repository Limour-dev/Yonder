"""Build browser bindings from a trusted JSON API OpenAPI export (no RPC document)."""

import argparse
import json
from pathlib import Path
import re

OUTPUT = Path(__file__).with_name('api-generated.js')
# The browser opts into features independently of the node's release cycle.
SUPPORTED = set('''
challenge end-session guest-article guest-catalogue protocol
abandon accept appeal article article-access article-relations attempt attempts cancel chat claim-ubi
decline-priority delegations deliveries discuss discussion discussion-post discussion-unread discussion-updates
discussions dispute disputes dm extend gift group hide-profile history inbox invite invites join lease-name list
lobby mark-discussion me message messages opportunities outcomes people post postings profile publish-article
publish-profile read-chat release-name renew-name reply-discussion report reports restrictions reviews
revoke-delegation revoke-invite search search-discussions send settle show submit take ubi unread wait wallet
withdraw-article withdraw-discussion-post work
'''.split())


def generate(api):
    paths, ops = {}, {}
    for path, methods in api['paths'].items():
        post = methods.get('post', {})
        name = post.get('operationId')
        if name not in SUPPORTED:
            continue
        if name in ops or not re.fullmatch('/[a-z0-9-]+(?:/[a-z0-9-]+)*', path):
            raise ValueError('expected unique operationIds and literal same-origin paths')
        paths[name], ops[name] = path, post
    if missing := SUPPORTED - ops.keys():
        raise ValueError(f'missing operations: {sorted(missing)}')

    def resolve(schema):
        if '$ref' in schema:
            return api['components']['schemas'][schema['$ref'].removeprefix('#/components/schemas/')]
        return schema

    def fields(action, *, response=False):
        op = ops[action]
        body = op['responses']['200'] if response else op['requestBody']
        schema = resolve(body['content']['application/json']['schema'])
        if 'properties' in schema:
            return {name: resolve(v) for name, v in schema['properties'].items()}
        # Consume only fields whose definition is unambiguous across alternatives.
        variants = [resolve(v)['properties'] for v in schema.get('anyOf') or schema['oneOf']]
        result = {}
        for name in set().union(*variants):
            values = [resolve(v[name]) for v in variants if name in v]
            if all(field == values[0] for field in values):
                result[name] = values[0]
        return result

    def pattern(field):
        # The UI embeds these patterns inside larger expressions.
        return field['pattern'].removeprefix('^').removesuffix('$')

    protocol = fields('protocol', response=True)
    spec = {k: v['default'] for k, v in protocol.items() if 'default' in v}
    originals = {k: field for k, field in spec['original_fields'].items() if k in ops}
    schemes = api['components']['securitySchemes']
    proof, = ops['post']['security']
    session, = ops['end-session']['security']
    proof_name, = proof
    session_name, = session
    auth = schemes[proof_name]
    if (auth['type'] != 'apiKey' or auth['in'] != 'header' or schemes[session_name].get('scheme') != 'bearer'
            or auth['name'].lower() != 'authorization'):
        raise ValueError('unsupported authentication scheme')
    reads, writes = [], []
    for name, op in ops.items():
        security = op.get('security', [])
        if name in {'protocol', 'challenge', 'guest-article', 'guest-catalogue', 'end-session'}:
            continue
        if security == [proof]:
            writes.append(name)
        elif security in ([proof, session], [session, proof]):
            reads.append(name)
        else:
            raise ValueError(f'unsupported authentication for {name}')
    key_header, = {p['name'] for k in writes for p in ops[k]['parameters'] if p['in'] == 'header' and p['required']}
    task = fields('post')
    wait = fields('wait', response=True)
    constants = dict(AUTH_HEADER=auth['name'], KEY_HEADER=key_header,
                     WAIT_SECONDS=int(fields('wait')['timeout_seconds']['maximum']),
                     TOKEN_PATTERN=wait['access_token']['pattern'], SESSION_TTL=int(wait['expires_in']['maximum']),
                     MAX_BODY=spec['max_body'], CHUNK_BYTES=spec['chunk_bytes'], PROOF_SCHEME=spec['proof_scheme'],
                     SIGNATURE_DOMAIN=spec['signature_domain'], ORIGINAL_FIELDS=originals,
                     INVITE_ALPHABET=spec['invite_alphabet'], INVITE_PATTERN=pattern(fields('join')['invite']),
                     ID_PATTERN=pattern(wait['node_id']), PORT=spec['port'],
                     CHALLENGE_PATTERN=fields('challenge', response=True)['challenge']['pattern'],
                     MAX_G=int(task['reward_g']['maximum']), PATHS=paths, READ_ACTIONS=sorted(reads),
                     WRITE_ACTIONS=sorted(writes), SEALED_FAMILY=spec['sealed_family'])
    js = ['// Generated by web/generate_api.py from FastAPI OpenAPI. Do not edit.']
    for name, value in constants.items():
        js.append(f'export const {name} = {json.dumps(value, indent=2, sort_keys=True)};')
    return '\n'.join(js) + '\n'


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('api', type=Path)
    parser.add_argument('--check', action='store_true', help='check the bundled bindings without writing')
    args = parser.parse_args()
    content = generate(json.loads(args.api.read_bytes()))
    if args.check:
        if OUTPUT.read_text(encoding='utf-8') != content:
            parser.error(f'out of date: {OUTPUT}')
    else:
        OUTPUT.write_text(content, encoding='utf-8')
