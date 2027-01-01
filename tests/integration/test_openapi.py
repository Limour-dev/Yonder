"""The published documents are sufficient to regenerate the isolated clients."""

import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from tests.client import SerialClientCase
from tests import ROOT


class Contract(unittest.TestCase):
    def test_distributions(self):
        export = [sys.executable, '-m', 'yonder.api']
        api = json.loads(subprocess.check_output(export, cwd=ROOT))
        encrypted = json.loads(subprocess.check_output([*export, '--rpc'], cwd=ROOT))
        for client in ('web', 'skills', 'bridge'):
            with self.subTest(client=client):
                self.check_distribution(client, api, encrypted)

    def check_distribution(self, client, api, encrypted):
        # No sibling distribution, repository, site packages or import path to the node.
        with TemporaryDirectory() as directory:
            root = Path(directory)
            script = root / client / 'generate_api.py'
            script.parent.mkdir()
            script.write_bytes((ROOT / client / script.name).read_bytes())
            output = {'web': 'api-generated.js', 'skills': 'yonder/scripts/client/api_generated.py',
                      'bridge': 'api.py'}[client]
            target = script.parent / output
            target.parent.mkdir(parents=True, exist_ok=True)
            command = [sys.executable, '-IS', script, 'api.json']
            if client == 'skills':
                (root / 'rpc.json').write_text(json.dumps(encrypted))
                command.append('rpc.json')
            api = json.loads(json.dumps(api))
            document = root / 'api.json'
            document.write_text(json.dumps(api))
            subprocess.run(command, cwd=root, check=True)
            self.assertEqual((ROOT / client / output).read_bytes(), target.read_bytes())
            self.check_changes(root, document, api, command, target)
            self.assertEqual({f for f in root.rglob('*') if f.is_file()},
                             {script, target, document} | ({root / 'rpc.json'} if client == 'skills' else set()))

    def check_changes(self, root, document, api, command, target):
        # Additional operations don't require either client to release in lockstep.
        api['paths']['/new'] = {'post': {'operationId': 'new', 'security': [{'MemberProof': []}]}}
        body = api['paths']['/v1/publish-article']['post']['requestBody']['content']['application/json']['schema']
        models = api['components']['schemas']
        body.update(models[body.pop('$ref').split('/')[-1]])
        api['paths']['/v1/me']['post']['tags'] = ['account']
        # Component names and the order of authentication alternatives aren't wire identifiers.
        schemes = api['components']['securitySchemes']
        api['components']['securitySchemes'] = {'New' + k: v for k, v in schemes.items()}
        for path in api['paths'].values():
            for op in path.values():
                if 'security' in op:
                    op['security'] = [{'New' + k: v for k, v in rule.items()} for rule in reversed(op['security'])]
        document.write_text(json.dumps(api))
        subprocess.run([*command, '--check'], cwd=root, check=True)
        # Renaming a model is invisible; changing a public path or constraint is not.
        operation = api['paths']['/alternate'] = api['paths'].pop('/v1/challenge')
        schema = operation['post']['responses']['200']['content']['application/json']['schema']
        models = api['components']['schemas']
        models['Nonce'] = models.pop(schema['$ref'].split('/')[-1])
        schema['$ref'] = '#/components/schemas/Nonce'
        models['Nonce']['properties']['challenge']['pattern'] = '^changed$'
        post = api['paths']['/v1/publish-article']
        api['paths']['/alternate-upload'] = {'put': post.pop('put')}
        form = api['paths']['/alternate-upload']['put']['requestBody']['content']['multipart/form-data']
        parts = models[form['schema']['$ref'].split('/')[-1]]['properties']
        metadata = models[parts['metadata']['$ref'].split('/')[-1]]
        for schema in (metadata, body):
            schema['properties']['new_content'] = schema['properties'].pop('body')
            schema.pop('oneOf', None)
            schema['required'] = [key for key in schema.get('required', []) if key != 'body'] + ['new_content']
        if 'rpc.json' in command:
            api['paths']['/alternate-stream'] = api['paths'].pop('/v1/relay-stream')
        wait = api['paths']['/v1/wait']['post']
        poll = wait['requestBody']['content']['application/json']['schema']['$ref']
        models[poll.split('/')[-1]]['properties']['timeout_seconds']['maximum'] = 17
        document.write_text(json.dumps(api))
        result = subprocess.run([*command, '--check'], cwd=root, capture_output=True)
        self.assertIn(b'out of date', result.stderr)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn('/alternate', target.read_text())
        subprocess.run(command, cwd=root, check=True)
        self.assertIn('/alternate', target.read_text())
        self.assertIn('WAIT_SECONDS = 17', target.read_text())

        def rejected(reason):
            document.write_text(json.dumps(api))
            result = subprocess.run(command, cwd=root, capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(reason, result.stderr)

        # Don't sign or grant a bearer to an operation with unknown authentication.
        security = wait['security']
        wait['security'] = [{'Unknown': []}]
        rejected(b'unsupported authentication for wait')
        wait['security'] = security
        # A missing key on just one operation must not be masked by all the other writes.
        name = 'send'
        write = api['paths']['/v1/' + name]['post']
        params = write.pop('parameters')
        rejected(f'header for {name}'.encode())
        write['parameters'] = params
        if target.name == 'api.py':
            sources = models[poll.split('/')[-1]]['properties']['sources']['items']
            dm = sources['discriminator']['mapping']['dms']
            models[dm.split('/')[-1]]['properties'].pop('after')
            rejected(b'unsupported request for wait')
            return
        self.assertIn('^changed$', target.read_text())
        self.assertIn('/alternate-upload', target.read_text())
        self.assertIn('new_content', target.read_text())
        if 'rpc.json' in command:
            self.assertIn('/alternate-stream', target.read_text())
        upload = api['paths']['/v1/send']['put']
        upload['security'] = []
        rejected(b'unsupported upload for send')
        upload['security'] = write['security']
        form = upload['requestBody']['content']['multipart/form-data']
        form['encoding']['metadata']['contentType'] = 'text/plain'
        rejected(b'unsupported')  # Clients may reject the encoding or the entire upload.


class Published(SerialClientCase):
    def test_authenticate_before_strict_validation(self):
        self.cli('A', 'join', 'member', self.guild / 'root.invite')

        def lobby(auth, data):
            headers = {'Content-Type': 'application/json', 'Authorization': auth}
            status, _, raw = self.http('/v1/lobby', headers=headers, data=json.dumps(data).encode())
            return status, json.loads(raw)['error']

        valid = {'chat_limit': 1}
        invalid = {'chat_limit': True}
        # A coerced body must neither pass verification nor reach the domain.
        self.assertEqual(lobby(self.proof('A', 'lobby', valid), invalid), (401, 'unauthorized'))
        auth = self.proof('A', 'lobby', invalid)
        self.assertEqual(lobby(auth, invalid), (400, 'invalid_fields'))
        self.assertEqual(lobby(auth, invalid), (401, 'unauthorized'))

    def test_missing_original_refreshes_instead_of_denied(self):
        self.cli('A', 'join', 'member', self.guild / 'root.invite')
        query = dict(message_id='0000000000000001')
        headers = {'Content-Type': 'application/json', 'Authorization': self.proof('A', 'message', query)}
        status, _, raw = self.http('/v1/message', headers=headers, data=json.dumps(query).encode())
        self.assertEqual((status, json.loads(raw)['recovery']), (404, 'refresh'))

    def test_docs_and_signed_body_boundary(self):
        self.assertEqual(self.http('/docs')[0], 200)
        status, headers, body = self.http('/openapi.json')
        self.assertNotIn('/v1/withdraw-message', json.loads(body)['paths'])
        self.assertEqual((status, headers.get_content_type()), (200, 'application/json'))
        document = json.loads(body)
        paths = document['paths']
        protocol = paths['/v1/protocol']['post']['responses']['200']['content']['application/json']['schema']
        fields = document['components']['schemas'][protocol['$ref'].split('/')[-1]]['properties']
        status, _, raw = self.http('/v1/protocol', headers={'Content-Type': 'application/json'}, data=b'{}')
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw), {k: v['default'] for k, v in fields.items()})
        self.assertEqual(paths['/v1/me']['post']['security'], [{'MemberProof': []}, {'ReadSession': []}])
        self.assertEqual(paths['/v1/end-session']['post']['security'], [{'ReadSession': []}])
        guest = paths['/v1/guest-article']['post']
        query = guest['requestBody']['content']['application/json']['schema']
        query = document['components']['schemas'][query['$ref'].split('/')[-1]]
        self.assertNotIn('422', guest['responses'])
        self.assertFalse(query['additionalProperties'])
        self.assertEqual(set(query['properties']), {'article_id'})
        self.assertIn('text/plain', guest['responses']['200']['content'])
        self.assertNotIn('security', guest)
        write = paths['/v1/publish-article']['post']
        self.assertEqual(write['security'], [{'MemberProof': []}])
        self.assertTrue(write['parameters'][0]['required'])
        schema = write['requestBody']['content']['application/json']['schema']
        article = document['components']['schemas'][schema['$ref'].split('/')[-1]]
        self.assertNotIn('body', article.get('required', []))
        self.assertCountEqual([choice['required'] for choice in article['oneOf']], [['body'], ['original_id']])
        for path in ('/v1/challenge/', '/v1/%63hallenge', '/v1/challenge?extra=1'):
            self.assertEqual(self.http(path, headers={'Content-Type': 'application/json'}, data=b'{}')[0], 404)
        status, _, raw = self.http('/v1/me', headers={'Content-Type': 'application/json', 'Authorization': 'invalid'}, data=b'{"a":1,"a":2}')
        self.assertEqual((status, json.loads(raw)['error']), (400, 'invalid_json'))
        for path, data, expected in (
                ('guest-article', b'{"article_id":"bad"}', (400, 'invalid_fields')),
                ('guest-article', b'{"article_id":"0000000000000001","offset":"0"}', (400, 'invalid_fields')),
                ('guest-catalogue', b'{"q":"first","q":"last"}', (400, 'invalid_json')),
                ('challenge', b'{"extra":true}', (400, 'invalid_fields'))):
            status, _, raw = self.http('/v1/' + path, headers={'Content-Type': 'application/json'}, data=data)
            self.assertEqual((status, json.loads(raw)['error']), expected)
