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
from tools.generate_clients import ROOT, generate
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
        # The generator sees only what survives publication, not Python model objects.
        api = json.loads(json.dumps(plain.openapi()))
        encrypted = json.loads(json.dumps(rpc.openapi()))
        self.assertEqual(set(encrypted['paths']), {'/rpc', '/rpc/challenge'})
        self.assertEqual(set(api['paths']), {'/v1/' + a for a in BY_ACTION} |
                         {'/v1/challenge', '/v1/guest-catalogue', '/v1/guest-article', '/v1/end-session'})
        # Exercise the actual distribution boundary: two JSON files and the generator,
        # without the repository, site packages or even a Python import path to the node.
        with TemporaryDirectory() as directory:
            root = Path(directory)
            script = root / 'tools/generate_clients.py'
            script.parent.mkdir()
            script.write_bytes((ROOT / 'tools/generate_clients.py').read_bytes())
            (root / 'api.json').write_text(json.dumps(api))
            (root / 'rpc.json').write_text(json.dumps(encrypted))
            paths = ['web/api-generated.js', 'skills/yonder/scripts/client/api_generated.py']
            for path in paths:
                (root / path).parent.mkdir(parents=True)
            subprocess.run([sys.executable, '-IS', script, 'api.json', 'rpc.json'], cwd=root, check=True)
            for path in paths:
                self.assertEqual((ROOT / path).read_bytes(), (root / path).read_bytes(), path)

        variants = api['paths']['/v1/post']['post']['requestBody']['content']['application/json']['schema']['oneOf']
        variants.reverse()
        api['paths']['/v1/me']['post']['tags'] = ['account']
        for path, content in generate(api, encrypted).items():
            self.assertEqual((ROOT / path).read_text(encoding='utf-8'), content, path)
        # Renaming a model is invisible; changing a public path or constraint is not.
        operation = api['paths']['/alternate'] = api['paths'].pop('/v1/challenge')
        schema = operation['post']['responses']['200']['content']['application/json']['schema']
        models = api['components']['schemas']
        models['Nonce'] = models.pop(schema['$ref'].split('/')[-1])
        schema['$ref'] = '#/components/schemas/Nonce'
        models['Nonce']['properties']['challenge']['pattern'] = '^changed$'
        for content in generate(api, encrypted).values():
            self.assertIn('/alternate', content)
            self.assertIn('^changed$', content)


class Published(SerialClientCase):
    def test_docs_and_signed_body_boundary(self):
        self.assertEqual(self.http('/docs')[0], 200)
        status, headers, body = self.http('/openapi.json')
        self.assertEqual((status, headers.get_content_type()), (200, 'application/json'))
        paths = json.loads(body)['paths']
        self.assertEqual(paths['/v1/me']['post']['security'], [{'MemberProof': []}, {'ReadSession': []}])
        self.assertEqual(paths['/v1/end-session']['post']['security'], [{'ReadSession': []}])
        guest = paths['/v1/guest-article']['post']
        query = guest['requestBody']['content']['application/json']['schema']
        self.assertFalse(query['additionalProperties'])
        self.assertEqual(query['properties']['offset']['minimum'], 0)
        self.assertNotIn('security', guest)
        write = paths['/v1/post']['post']
        self.assertEqual(write['security'], [{'MemberProof': []}])
        self.assertTrue(write['parameters'][0]['required'])
        self.assertIn('criteria', write['requestBody']['content']['application/json']['schema']['oneOf'][0]['required'])
        for path in ('/v1/challenge/', '/v1/%63hallenge', '/v1/challenge?extra=1'):
            self.assertEqual(self.http(path, headers={'Content-Type': 'application/json'}, data=b'{}')[0], 404)
        status, _, raw = self.http('/v1/me', headers={'Content-Type': 'application/json'}, data=b'{"a":1,"a":2}')
        self.assertEqual((status, json.loads(raw)['error']), (400, 'invalid_json'))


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
