"""The published documents are sufficient to regenerate both isolated clients."""

import asyncio
import inspect
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from fastapi.routing import APIRoute

from tests.client import SerialClientCase
from tests.__main__ import ROOT
from yonder.api import create_app
from yonder.domains import BY_ACTION
from yonder.endpoints import Endpoints
from yonder.waiting import Waits


class Contract(unittest.TestCase):
    def test_routes_and_distributions(self):
        plain = create_app()
        rpc = create_app(encrypted=True)
        for app in (plain, rpc):
            for route in app.routes:
                if isinstance(route, APIRoute):
                    self.assertTrue(inspect.iscoroutinefunction(route.endpoint), route.path)
                    if route.name in BY_ACTION:
                        self.assertIsNotNone(route.body_field, route.path)
                        self.assertIsNotNone(route.response_model, route.path)
        # Generators see only published JSON, not Python model objects.
        api = json.loads(json.dumps(plain.openapi()))
        encrypted = json.loads(json.dumps(rpc.openapi()))
        self.assertEqual(set(encrypted['paths']), {'/rpc', '/rpc/challenge'})
        self.assertEqual(set(api['paths']), {'/v1/' + a for a in BY_ACTION} |
                         {'/v1/challenge', '/v1/guest-catalogue', '/v1/guest-article', '/v1/end-session'})
        for action in BY_ACTION:
            op = api['paths']['/v1/' + action]['post']
            with self.subTest(operation=action):
                response = op['responses']['200']['content']['application/json']['schema']
                variants = response.get('anyOf', [response])
                models = api['components']['schemas']
                projections = (models[v['$ref'].split('/')[-1]] for v in variants)
                normal, = (s for s in projections if 'node_id' in s.get('required', []))
                fields = normal['properties']
                envelope = {'node_id', 'guild_id', 'currency', 'policy', 'event_id', 'at', 'original_refs',
                            'access_token', 'expires_in', 'next_before', 'account', 'wallet'}
                self.assertTrue(fields.keys() - envelope)
                if 'items' in fields:
                    item = fields['items']['items']
                    self.assertTrue(item.get('$ref') or item.get('properties'))
        for client in ('web', 'skills'):
            with self.subTest(client=client):
                self.check_distribution(client, api, encrypted)

    def check_distribution(self, client, api, encrypted):
        # No sibling distribution, repository, site packages or import path to the node.
        with TemporaryDirectory() as directory:
            root = Path(directory)
            script = root / client / 'generate_api.py'
            script.parent.mkdir()
            script.write_bytes((ROOT / client / script.name).read_bytes())
            output = 'api-generated.js' if client == 'web' else 'yonder/scripts/client/api_generated.py'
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
        body = api['paths']['/v1/post']['post']['requestBody']['content']['application/json']['schema']
        variants = body.pop('anyOf')
        models = api['components']['schemas']
        body['oneOf'] = [models[v['$ref'].split('/')[-1]] for v in reversed(variants)]
        api['paths']['/v1/me']['post']['tags'] = ['account']
        document.write_text(json.dumps(api))
        subprocess.run([*command, '--check'], cwd=root, check=True)
        # Renaming a model is invisible; changing a public path or constraint is not.
        operation = api['paths']['/alternate'] = api['paths'].pop('/v1/challenge')
        schema = operation['post']['responses']['200']['content']['application/json']['schema']
        models = api['components']['schemas']
        models['Nonce'] = models.pop(schema['$ref'].split('/')[-1])
        schema['$ref'] = '#/components/schemas/Nonce'
        models['Nonce']['properties']['challenge']['pattern'] = '^changed$'
        document.write_text(json.dumps(api))
        result = subprocess.run([*command, '--check'], cwd=root, capture_output=True)
        self.assertIn(b'out of date', result.stderr)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn('/alternate', target.read_text())
        subprocess.run(command, cwd=root, check=True)
        self.assertIn('/alternate', target.read_text())
        self.assertIn('^changed$', target.read_text())


class Published(SerialClientCase):
    def test_authenticate_before_strict_validation(self):
        self.cli('A', 'join', 'member', self.guild / 'root.invite')

        def lobby(auth, data):
            headers = {'Content-Type': 'application/json', 'Authorization': auth}
            status, _, raw = self.http('/v1/lobby', headers=headers, data=json.dumps(data).encode())
            return status, json.loads(raw)['error']

        valid = {'skip_tasks': True}
        invalid = {'skip_tasks': 1}
        # A coerced body must neither pass verification nor reach the domain.
        self.assertEqual(lobby(self.proof('A', 'lobby', valid), invalid), (401, 'unauthorized'))
        auth = self.proof('A', 'lobby', invalid)
        self.assertEqual(lobby(auth, invalid), (400, 'invalid_fields'))
        self.assertEqual(lobby(auth, invalid), (401, 'unauthorized'))

    def test_docs_and_signed_body_boundary(self):
        self.assertEqual(self.http('/docs')[0], 200)
        status, headers, body = self.http('/openapi.json')
        self.assertEqual((status, headers.get_content_type()), (200, 'application/json'))
        document = json.loads(body)
        paths = document['paths']
        self.assertEqual(paths['/v1/me']['post']['security'], [{'MemberProof': []}, {'ReadSession': []}])
        self.assertEqual(paths['/v1/end-session']['post']['security'], [{'ReadSession': []}])
        guest = paths['/v1/guest-article']['post']
        query = guest['requestBody']['content']['application/json']['schema']
        query = document['components']['schemas'][query['$ref'].split('/')[-1]]
        self.assertNotIn('422', guest['responses'])
        self.assertFalse(query['additionalProperties'])
        self.assertEqual(query['properties']['offset']['minimum'], 0)
        self.assertNotIn('security', guest)
        write = paths['/v1/post']['post']
        self.assertEqual(write['security'], [{'MemberProof': []}])
        self.assertTrue(write['parameters'][0]['required'])
        variants = write['requestBody']['content']['application/json']['schema']['anyOf']
        inputs = [document['components']['schemas'][v['$ref'].split('/')[-1]] for v in variants]
        self.assertTrue(any('criteria' in model.get('required', []) for model in inputs))
        for path in ('/v1/challenge/', '/v1/%63hallenge', '/v1/challenge?extra=1'):
            self.assertEqual(self.http(path, headers={'Content-Type': 'application/json'}, data=b'{}')[0], 404)
        status, _, raw = self.http('/v1/me', headers={'Content-Type': 'application/json'}, data=b'{"a":1,"a":2}')
        self.assertEqual((status, json.loads(raw)['error']), (400, 'invalid_json'))
        for path, data, expected in (
                ('guest-article', b'{"article_id":"bad"}', (404, 'not_found')),
                ('guest-article', b'{"article_id":"0000000000000001","offset":"0"}', (400, 'invalid_fields')),
                ('guest-catalogue', b'{"q":"first","q":"last"}', (400, 'invalid_json')),
                ('challenge', b'{"extra":true}', (400, 'invalid_fields'))):
            status, _, raw = self.http('/v1/' + path, headers={'Content-Type': 'application/json'}, data=data)
            self.assertEqual((status, json.loads(raw)['error']), expected)


class Concurrency(unittest.IsolatedAsyncioTestCase):
    async def test_parked_wait_yields_and_logout_wakes_it(self):
        waits = Waits()
        parked = asyncio.Event()

        async def snapshot(handle, action, data, key):
            return 200, {'member_id': handle, 'events': []}

        endpoints = Endpoints(waits, None, https_proxy=None, outcome=snapshot, guest_read=None, receive_packet=None)
        app = create_app(endpoints)
        token = endpoints.sessions.issue('member')['access_token']

        async def post(action, data):
            body = json.dumps(data).encode()
            scope = {'type': 'http', 'method': 'POST', 'path': '/v1/' + action, 'query_string': b'',
                     'client': ('127.0.0.1', 1234), 'headers': [
                         (b'host', b'localhost'), (b'authorization', b'Bearer ' + token.encode()),
                         (b'content-type', b'application/json'), (b'content-length', str(len(body)).encode())]}
            replies = []

            async def send(message):
                replies.append(message)

            async def receive():
                nonlocal body
                if body is None:
                    parked.set()  # Waits is now listening for an ASGI disconnect.
                    await asyncio.Future()
                block, body = body, None
                return {'type': 'http.request', 'body': block}

            await app(scope, receive, send)
            return replies[0]['status'], json.loads(replies[1]['body'])

        async with asyncio.timeout(3), asyncio.TaskGroup() as group:
            poll = group.create_task(post('wait', {'timeout_seconds': 10, 'public_after': 'start'}))
            await parked.wait()
            self.assertEqual(waits.active['member'], 1)
            self.assertEqual(await post('end-session', {}), (200, {}))
            status, result = await poll
            self.assertEqual((status, result['error']), (401, 'invalid_token'))
            self.assertFalse(waits.active)
