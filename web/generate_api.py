"""Build browser bindings from a trusted JSON API OpenAPI export (no RPC document)."""

import argparse
import json
from pathlib import Path
import re

OUTPUT = Path(__file__).with_name('api-generated.js')
# The browser opts into features independently of the node's release cycle.
SUPPORTED = set('''
challenge end-session guest-article guest-catalogue protocol
article article-access claim-ubi draft drafts desk
inlet set-inlet withdraw-reader object objects story movements take-object refuse-object place-object give-object create-object deposit-g hide-profile history inbox invite invites join
passages authorities transfer-grant displays place-reference take-reference grant-entry space enter-space leave-space open-interior fix-object unfix-object
lobby me message messages participation originals original outbox cancel-send people profile publish-article uses receipt read-chat
accusations my-stance accuse support clear-accusations original-life make-eternal revoke-invite search send set-name respond ubi unread wait say quiet wallet
promises promise promise-deliveries make-promise fulfil-promise withdraw-promise
answers mentions hear heard presence
question register-question spaces create-space write-draft draft-access draft-grants
watch-article unwatch-article article-watches revision-updates mark-revision
back-promise confirm-delivery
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

    def variants(action, *, response=False):
        op = ops[action]
        body = op['responses']['200'] if response else op['requestBody']
        schema = resolve(body['content']['application/json']['schema'])
        if 'properties' in schema:
            return [schema]
        return [resolve(v) for v in schema.get('anyOf') or schema['oneOf']]

    def fields(action, *, response=False):
        # Consume only fields whose definition is unambiguous across alternatives.
        shapes = [m['properties'] for m in variants(action, response=response)]
        result = {}
        for name in set().union(*shapes):
            values = [resolve(v[name]) for v in shapes if name in v]
            if all(field == values[0] for field in values):
                result[name] = values[0]
        return result

    def pattern(field):
        # The UI embeds these patterns inside larger expressions.
        return field['pattern'].removeprefix('^').removesuffix('$')

    if 'with_source' not in fields('question') or fields('question', response=True)['source']['type'] != 'string':
        raise ValueError('expected .ydr export')
    protocol = fields('protocol', response=True)
    spec = {k: v['default'] for k, v in protocol.items() if 'default' in v}
    schemes = api['components']['securitySchemes']
    proof_name, = [k for k, s in schemes.items() if s['type'] == 'apiKey' and s['in'] == 'header'
                   and s['name'].lower() == 'authorization']
    session_name, = [k for k, s in schemes.items() if s['type'] == 'http' and s['scheme'] == 'bearer']
    proof, session = {proof_name: []}, {session_name: []}
    auth = schemes[proof_name]
    fixed = {'protocol': [], 'challenge': [], 'guest-article': [], 'guest-catalogue': [], 'end-session': [session]}
    fixed.update({name: [proof] for name in ('say', 'quiet', 'hear', 'heard', 'presence')})
    reads, writes, keys = [], [], set()
    for name, op in ops.items():
        security = op.get('security', api.get('security', []))
        headers = [p for p in op.get('parameters', []) if p.get('required')]
        if name in fixed:
            if security != fixed[name]:
                raise ValueError(f'unsupported authentication for {name}')
        elif security == [proof]:
            writes.append(name)
            if len(headers) != 1 or headers[0]['in'] != 'header':
                raise ValueError(f'expected one required key header for {name}')
            keys.add(headers[0]['name'])
            continue
        elif security in ([proof, session], [session, proof]):
            reads.append(name)
        else:
            raise ValueError(f'unsupported authentication for {name}')
        if headers:
            raise ValueError(f'unexpected required parameters for {name}')
    key_header, = keys
    originals = {}
    uploads = {'upload-' + name for name in writes}
    for path, methods in api['paths'].items():
        upload = methods.get('put', {})
        operation = upload.get('operationId')
        if operation not in uploads:
            continue
        name = operation.removeprefix('upload-')
        headers = [(p['in'], p['name']) for p in upload.get('parameters', []) if p.get('required')]
        form = upload['requestBody']['content'].get('multipart/form-data', {})
        encoding = {k: v['contentType'] for k, v in form.get('encoding', {}).items()}
        if (operation in paths or not re.fullmatch('/[a-z0-9-]+(?:/[a-z0-9-]+)*', path)
                or upload.get('security') != [proof] or headers != [('header', key_header)]
                or encoding != {'metadata': 'application/json', 'original': 'text/plain'}):
            raise ValueError(f'unsupported upload for {name}')
        parts = resolve(form['schema'])
        metadata = resolve(parts['properties']['metadata'])
        digest, = [k for k in metadata['required'] if metadata['properties'][k].get('format') == 'sha256']
        if (set(parts['required']) != {'metadata', 'original'} or parts['properties']['original'].get('format') != 'binary'
                or digest not in fields(name)):
            raise ValueError(f'unsupported metadata for {name}')
        paths[operation], originals[name] = path, digest
    downloads = {'download-' + action for action in reads}
    for path, methods in api['paths'].items():
        op = methods.get('post', {})
        name = op.get('operationId')
        if name in downloads:
            if (name in paths or not re.fullmatch('/[a-z0-9-]+(?:/[a-z0-9-]+)*', path)
                    or op.get('security') not in ([proof, session], [session, proof])
                    or 'text/plain' not in op['responses']['200']['content']):
                raise ValueError(f'unsupported download for {name}')
            paths[name] = path
    wait = fields('wait', response=True)
    poll = fields('wait')
    constants = dict(AUTH_HEADER=auth['name'], KEY_HEADER=key_header,
                     WAIT_SECONDS=int(resolve(poll['timeout_seconds'])['maximum']),
                     PAGE_WINDOW=int(resolve(fields('messages')['page_size'])['maximum']),
                     TOKEN_PATTERN=wait['access_token']['pattern'], SESSION_TTL=int(wait['expires_in']['maximum']),
                     PROOF_SCHEME=spec['proof_scheme'],
                     SIGNATURE_DOMAIN=spec['signature_domain'], ORIGINAL_FIELDS=originals,
                     INVITE_ALPHABET=spec['invite_alphabet'], INVITE_PATTERN=pattern(fields('join')['invite']),
                     ID_PATTERN=pattern(wait['node_id']), PORT=spec['port'],
                     CHALLENGE_PATTERN=fields('challenge', response=True)['challenge']['pattern'],
                     MAX_G=int(fields('claim-ubi')['amount_g']['maximum']), PATHS=paths, READ_ACTIONS=sorted(reads),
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
