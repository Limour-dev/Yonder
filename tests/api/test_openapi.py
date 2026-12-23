"""Server-side FastAPI invariants. No client checkout or generated bindings required."""

import asyncio
import inspect
import json
import unittest

from fastapi.routing import APIRoute

from yonder.api import create_app
from yonder.domains import BY_ACTION
from yonder.endpoints import Endpoints
from yonder.waiting import Waits


class Contract(unittest.TestCase):
    def test_routes(self):
        plain = create_app()
        rpc = create_app(encrypted=True)
        for app in (plain, rpc):
            for route in app.routes:
                if isinstance(route, APIRoute):
                    self.assertTrue(inspect.iscoroutinefunction(route.endpoint), route.path)
                    if route.name in BY_ACTION:
                        self.assertIsNotNone(route.body_field, route.path)
                        self.assertIsNotNone(route.response_model, route.path)
                    self.assertEqual(route.unique_id, route.name)
        api = plain.openapi()
        encrypted = rpc.openapi()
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
