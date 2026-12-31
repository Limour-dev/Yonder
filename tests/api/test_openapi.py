"""Server-side FastAPI invariants. No client checkout or generated bindings required."""

import asyncio
from base64 import b64encode
import inspect
import json
import unittest

from fastapi.routing import APIRoute
from pydantic import TypeAdapter, ValidationError

from yonder.api import create_app
from yonder.domains import OPERATIONS
from yonder.endpoints import Endpoints
from yonder.transaction import Source
from yonder.waiting import Waits



def request_model(action):
    return TypeAdapter(OPERATIONS[action].input)

class Contract(unittest.TestCase):
    def test_recovery_action_is_separate_from_write_certainty(self):
        from yonder.contract import error_payload
        from yonder.store import Problem
        for status, outcome in [(408, 'unknown'), (429, 'rejected'), (500, 'unknown')]:
            error = error_payload(Problem('test', None, status))
            self.assertEqual((error['recovery'], error['outcome']), ('retry', outcome))

    def test_declaration_cannot_move_money(self):
        model = request_model('make-promise')
        target = dict(statement='I will help')
        self.assertEqual(model.validate_python(target), target)
        terms = dict(duration_seconds=600, amount_g=1, issuer='0000000000000001', execute='pay')
        for field, value in terms.items():
            with self.subTest(field=field), self.assertRaises(ValidationError):
                model.validate_python(target | {field: value})

    def test_strict_nested_projections_and_typed_conversions(self):
        wallet = TypeAdapter(OPERATIONS['wallet'].result)
        fields = dict(node_id=1, guild_id=2, currency='G', policy='test', available_g=2, escrow_g=0)
        self.assertEqual(wallet.validate_python(fields)['node_id'], '0000000000000001')
        with self.assertRaises(ValidationError):
            wallet.validate_python(fields | {'secret': 3})
        with self.assertRaises(ValidationError):
            request_model('issues').validate_python({'before': 0})
        model = request_model('send')
        raw = dict(body='000000000000000a', room_id='000000000000000a', mail_epoch='b' * 64)
        self.assertEqual(model.dump_python(model.validate_python(raw)), dict(raw, room_id=10))

    def test_signed_alternatives(self):
        identifier = '0000000000000001'
        access = request_model('article-access')
        for change in ({'guild_only': True}, {'share_with_guests': True}):
            data = dict(article_id=identifier, **change)
            self.assertEqual(access.validate_python(data), data)
        for change in ({}, {'guild_only': 1}, {'guild_only': True, 'share_with_guests': True}):
            with self.assertRaises(ValidationError):
                access.validate_python(dict(article_id=identifier, **change))
        send = request_model('send')
        for target in ({'room_id': identifier}, {'member_id': identifier}):
            data = dict(body='text', mail_epoch='a' * 64, **target)
            self.assertEqual(send.validate_python(data), data)
        for target in (dict(describe='self'), dict(describe=identifier), dict(space_id=identifier, version=1)):
            data = dict(body='text', **target)
            self.assertEqual(send.validate_python(data), data)
            for extra in (dict(public=True), dict(member_id=identifier, mail_epoch='a' * 64), dict(temporary=True)):
                with self.assertRaises(ValidationError):
                    send.validate_python(data | extra)
        for target in (dict(space_id=identifier), dict(describe=identifier, skills=['A']),
                       dict(describe='self', space_id=identifier, version=1)):
            with self.assertRaises(ValidationError):
                send.validate_python(dict(body='text', **target))
        with self.assertRaises(ValidationError):
            send.validate_python({'body': 'text'})
        with self.assertRaises(ValidationError):
            send.validate_python(dict(mail_epoch='a' * 64, room_id=identifier, body='text', message_ids=[identifier, identifier]))

    def test_roster_and_ballot_alternatives(self):
        ref = '0000000000000001'
        for action, scope in [('open-poll', dict(room_id=ref)), ('open-space-poll', dict(space_id=ref, version=1))]:
            plan = request_model(action)
            survey = dict(scope, title='Question', body='text', duration_seconds=1, rule='survey')
            majority = dict(survey, rule='majority', quorum=1)
            for data in (dict(scope, title='Question', body='text', duration_seconds=1), survey, majority):
                self.assertEqual(plan.validate_python(data), data)
            for data in (dict(survey, quorum=1), dict(survey, rule='majority'), dict(majority, quorum=True)):
                with self.subTest(action=action, data=data), self.assertRaises(ValidationError):
                    plan.validate_python(data)
        offer = request_model('offer-space')
        direct = dict(space_id=ref, version=1, member_id=ref, kind='invite')
        backup = dict(direct, kind='backup', invitee_id='0000000000000002', duration_seconds=86400)
        for data in (direct, backup):
            self.assertEqual(offer.validate_python(data), data)
        for data in (dict(direct, kind='backup'), dict(backup, kind='maintain'), dict(backup, duration_seconds=86401)):
            with self.assertRaises(ValidationError):
                offer.validate_python(data)

    def test_original_queries_keep_their_own_anchors(self):
        ref = '0000000000000001'
        for action, query, invalid in [
                ('poll', dict(poll_id=ref), dict(vote_id=ref)),
                ('profile', dict(member_id=ref), dict(bio_id=ref)),
                ('draft', dict(draft_id=ref), dict(compare_draft_id=False)),
                ('my-polls', {}, dict(closed=True, closing_by='2030-01-01T10:00:00Z'))]:
            model = request_model(action)
            self.assertEqual(model.validate_python(query), query)
            with self.subTest(action=action), self.assertRaises(ValidationError):
                model.validate_python(query | invalid)
        write = request_model('write-draft')
        data = dict(space_id=ref, body='text', share_with_future=True)
        for citations in ([], [dict(draft_id=ref)]):
            with self.assertRaises(ValidationError):
                write.validate_python(dict(data, citations=citations))

    def test_closed_relay_and_wait_variants(self):
        relay = request_model('relay')
        transfer = 'a' * 32
        data = dict(operation='pull', secret='b' * 64, transfer=transfer, offset=0,
                    stream_key=b64encode(bytes(1184)).decode())
        self.assertEqual(relay.validate_python(data), data)
        for invalid in (data | {'offset': False}, data | {'operation': 'probe'},
                        data | {'operation': 'revoke'}, {'operation': 'claim', 'transfer': transfer}):
            with self.assertRaises(ValidationError):
                relay.validate_python(invalid)
        wait = request_model('wait')
        ref = '0000000000000001'
        room = dict(kind='room', room_id=ref, after='start')
        for invalid in ({'sources': []}, {'sources': [dict(room, reply_to_id=ref)]},
                        {'sources': [room, dict(room, kind='unread')]},
                        {'sources': [dict(kind='dms', after=a) for a in ('start', ref)]},
                        {'sources': [room, dict(kind='public', after='start')], 'progress_after': 'start'}):
            with self.assertRaises(ValidationError):
                wait.validate_python(dict(timeout_seconds=0, **invalid))

    def test_snapshot_and_poll_are_distinct_signed_inputs(self):
        ref = '0000000000000001'
        context = dict(context_room_id=ref, context_member_id=ref, context_guild_id=ref)
        self.assertEqual(request_model('lobby').validate_python({}), {})  # no unsigned defaults
        desk = request_model('desk')
        self.assertEqual(desk.validate_python(context), context)
        for data in ({'context_prefetch': True}, {'context_room_id': ref}, {'page_size': 1}):
            with self.assertRaises(ValidationError):
                desk.validate_python(data)
        positions = dict(baseline=['public'])
        poll = dict(timeout_seconds=1, sources=[dict(kind='public', after='start')])
        delivery = dict(sources=[dict(kind='public', after=ref)])
        for action, data in [('positions', positions), ('wait', poll), ('snapshot', delivery), ('snapshot', delivery | context)]:
            self.assertEqual(request_model(action).validate_python(data), data)
        for action, data in [('positions', positions | poll), ('wait', poll | context), ('wait', {'timeout_seconds': 0}),
                             ('snapshot', delivery | {'progress_after': 'start'}),
                             ('snapshot', delivery | {'timeout_seconds': 1}), ('snapshot', delivery | {'context_member_id': ref})]:
            with self.subTest(data=data), self.assertRaises(ValidationError):
                request_model(action).validate_python(data)

    def test_wait_events_require_their_own_anchors(self):
        ref = '0000000000000001'
        reply = TypeAdapter(OPERATIONS['wait'].result)
        data = dict(node_id=ref, guild_id=ref, member_id=ref, currency='G', policy='test', status='changed')
        events = [dict(kind='public', message_id=ref),
                  dict(kind='dm', room_id=ref, message_id=ref), dict(kind='space', space_id=ref, message_id=ref)]
        for event in events:
            event['position'] = dict(after=ref)
        events[-1]['position']['joined_version'] = 1
        self.assertEqual(reply.validate_python(dict(data, events=events))['events'], events)
        with self.assertRaises(ValidationError):
            reply.validate_python(dict(data, events=[dict(kind='discussion', message_id=ref)]))

    def check_refs(self, value, schemas):
        # Every emitted schema reference must be resolvable from this export alone.
        if isinstance(value, dict):
            if '$ref' in value:
                self.assertTrue(value['$ref'].startswith('#/components/schemas/'))
                self.assertIn(value['$ref'].split('/')[-1], schemas)
            for child in value.values():
                self.check_refs(child, schemas)
        elif isinstance(value, list):
            for child in value:
                self.check_refs(child, schemas)

    def check_form(self, api, put, metadata, original):
        body = put['requestBody']
        self.assertTrue(body['required'])
        content = body['content']['multipart/form-data']
        self.assertEqual(content['encoding'], {'metadata': {'contentType': metadata},
                                              'original': {'contentType': original}})
        form = api['components']['schemas'][content['schema']['$ref'].split('/')[-1]]
        self.assertFalse(form['additionalProperties'])
        self.assertCountEqual(form['required'], ['metadata', 'original'])
        self.assertEqual(form['properties']['original']['format'], 'binary')
        return form['properties']

    def check_originals(self, api):
        models = api['components']['schemas']
        originals = {name: op.upload for name, op in OPERATIONS.items() if op.upload}
        for path, methods in api['paths'].items():
            post = methods['post']
            name = post['operationId']
            with self.subTest(path=path):
                self.assertEqual('put' in methods, name in originals)
                if name in originals:
                    put = methods['put']
                    self.assertEqual(put['operationId'], 'upload-' + name)
                    self.assertEqual(put['security'], post['security'])
                    self.assertEqual(put['parameters'], post['parameters'])
                    form = self.check_form(api, put, 'application/json', 'text/plain')
                    metadata = models[form['metadata']['$ref'].split('/')[-1]]
                    # The digest constraint narrows the entire POST schema, even a
                    # discriminated union. Discover the field without a protocol table.
                    base = post['requestBody']['content']['application/json']['schema'].copy()
                    base.pop('title', None)
                    field = originals[name]
                    digest = {'type': 'string', 'format': 'sha256', 'pattern': '^[0-9a-f]{64}$'}
                    self.assertEqual(metadata, base | {'required': [field], 'properties': {field: digest}})
                if name.startswith('download-'):
                    ref = post['requestBody']['content']['application/json']['schema']['$ref']
                    query = models[ref.split('/')[-1]]['properties']['query']
                    self.assertEqual(query['not'], {'required': ['read_session']})

    def check_combinations(self, api):
        models = api['components']['schemas']

        def request_schema(name):
            op = api['paths']['/v1/' + name]['post']
            ref = op['requestBody']['content']['application/json']['schema']['$ref']
            return models[ref.split('/')[-1]]

        for name, required in [('post-issue', 'title'), ('fulfil-promise', 'promise_id')]:
            schema = request_schema(name)
            self.assertEqual(schema['required'], [required])
            self.assertEqual([choice['required'] for choice in schema['oneOf']], [['body'], ['original_id']])
        for name, fields in [('history', {'payments', 'event_id'}), ('message', {'room_id', 'after_message_id'}),
                             ('messages', {'room_id', 'member_id'})]:
            forbidden = request_schema(name)['not']['anyOf']
            self.assertIn(fields, [set(pair['required']) for pair in forbidden])

    def test_routes(self):
        plain = create_app()
        rpc = create_app(encrypted=True)
        for app in (plain, rpc):
            for route in app.routes:
                if isinstance(route, APIRoute) and route.include_in_schema:
                    self.assertTrue(inspect.iscoroutinefunction(route.endpoint), route.path)
                    self.assertIsNotNone(route.body_field, route.path)
                    if route.name in OPERATIONS:
                        self.assertIsNotNone(route.response_model, route.path)
                    self.assertEqual(route.unique_id, route.name)
        api = plain.openapi()
        vocabulary = api['paths']['/v1/find']['post']['x-yonder-relations']
        self.assertEqual(len(vocabulary), len({r['relation_id'] for r in vocabulary}))
        for relation in vocabulary:
            self.assertEqual(set(relation), {'relation_id', 'title', 'roles', 'established_by'})
            for operation in relation['established_by']:
                self.assertTrue(OPERATIONS[operation].writing)
        models = api['components']['schemas']
        for schema in models.values():
            if schema.get('type') == 'object':
                self.assertFalse(schema['additionalProperties'])
        protocol = api['paths']['/v1/protocol']['post']['responses']['200']['content']['application/json']['schema']
        parameters = models[protocol['$ref'].split('/')[-1]]['properties']
        self.assertTrue({'id_roles', 'id_cursors', 'original_fields'}.isdisjoint(parameters))
        self.assertNotIn('409', api['paths']['/v1/protocol']['post']['responses'])
        self.assertIn('409', api['paths']['/v1/post-issue']['post']['responses'])
        self.check_originals(api)
        self.check_combinations(api)
        encrypted = rpc.openapi()
        self.assertEqual(set(encrypted['paths']), {'/rpc', '/rpc/challenge', '/rpc/stream'})
        for document in (api, encrypted):
            self.check_refs(document, document['components']['schemas'])
            names = [op['operationId'] for path in document['paths'].values() for op in path.values()]
            self.assertEqual(len(names), len(set(names)))
        binary = 'application/octet-stream'
        self.check_form(encrypted, encrypted['paths']['/rpc']['put'], binary, binary)
        for path in ('/v1/guest-article', '/v1/article/original'):
            self.assertIn('text/plain', api['paths'][path]['post']['responses']['200']['content'])
        for document, path in ((api, '/v1/relay-stream'), (encrypted, '/rpc/stream'), (encrypted, '/rpc')):
            op = document['paths'][path]['post']
            self.assertEqual(list(op['responses']['200']['content']), ['application/octet-stream'])
            self.assertTrue(op['requestBody']['required'])
            self.assertIn('application/json', op['responses']['400']['content'])
            self.assertNotIn('422', op['responses'])
        challenge = encrypted['paths']['/rpc/challenge']['post']['requestBody']
        self.assertEqual(challenge['content']['application/octet-stream']['schema']['maxLength'], 0)
        nonce = encrypted['paths']['/rpc/challenge']['post']['responses']['200']
        schema = nonce['content']['application/octet-stream']['schema']
        self.assertEqual((schema['minLength'], schema['maxLength']), (32, 32))
        self.assertIn('401', api['paths']['/v1/me']['post']['responses'])
        wait = api['paths']['/v1/wait']['post']
        poll = wait['requestBody']['content']['application/json']['schema']['$ref']
        schema = models[poll.split('/')[-1]]
        self.assertIn('sources', schema['required'])
        self.assertEqual(schema['properties']['sources']['items']['discriminator']['propertyName'], 'kind')
        self.assertNotIn('baseline', schema['properties'])
        ref = wait['responses']['200']['content']['application/json']['schema']['$ref']
        events = models[ref.split('/')[-1]]['properties']['events']
        self.assertEqual(events['items']['discriminator']['propertyName'], 'kind')
        selector = api['paths']['/v1/offer-space']['post']['requestBody']['content']['application/json']['schema']['discriminator']
        self.assertEqual(selector['propertyName'], 'kind')
        for key, ref in selector['mapping'].items():
            schema = models[ref.split('/')[-1]]
            self.assertEqual('invitee_id' in schema['required'], key == 'backup')
            self.assertEqual('invitee_id' in schema['properties'], key == 'backup')
            self.assertFalse(schema['additionalProperties'])
        for action in ('open-poll', 'open-space-poll'):
            op = api['paths']['/v1/' + action]['post']
            for ref in op['requestBody']['content']['application/json']['schema']['anyOf']:
                schema = models[ref['$ref'].split('/')[-1]]
                majority = schema['properties']['rule']['const'] == 'majority'
                self.assertEqual('rule' in schema['required'], majority)
                self.assertEqual('quorum' in schema['required'], majority)
                self.assertEqual('quorum' in schema['properties'], majority)
                self.assertFalse(schema['additionalProperties'])
        for action, required in [('space', {'joined_version', 'backup', 'member_ids'}),
                                 ('poll', {'visibility', 'voter_ids', 'votes', 'outcome', 'counts'}),
                                 ('draft', {'citations', 'common_draft_id', 'path_draft_ids'})]:
            op = api['paths']['/v1/' + action]['post']
            ref = op['responses']['200']['content']['application/json']['schema']['$ref']
            self.assertTrue(required <= models[ref.split('/')[-1]]['properties'].keys(), action)
        relay = api['paths']['/v1/relay']['post']
        self.assertEqual(list(relay['requestBody']['content']), ['application/json'])
        self.assertTrue(relay['parameters'][0]['required'])
        selector = relay['requestBody']['content']['application/json']['schema']['discriminator']
        self.assertEqual(selector['propertyName'], 'operation')
        create = api['components']['schemas'][selector['mapping']['create'].split('/')[-1]]
        self.assertIn('stream_key', create['required'])
        self.assertFalse(create['additionalProperties'])
        for action in OPERATIONS:
            op = api['paths']['/v1/' + action]['post']
            with self.subTest(operation=action):
                security = [{'MemberProof': []}]
                if OPERATIONS[action].readable:
                    security.append({'ReadSession': []})
                self.assertCountEqual(op['security'], security)
                response = op['responses']['200']['content']['application/json']['schema']
                normal = models[response['$ref'].split('/')[-1]]
                for variant in normal.get('oneOf', normal.get('anyOf', [response])):
                    result = models[variant['$ref'].split('/')[-1]]
                    self.assertIn('node_id', result['required'])
                    self.assertFalse(result['additionalProperties'])
                    fields = result['properties']
                    envelope = {'node_id', 'guild_id', 'currency', 'policy', 'event_id', 'at',
                                'access_token', 'expires_in', 'next_before', 'account', 'wallet'}
                    self.assertTrue(fields.keys() - envelope)
                    if 'items' in fields:
                        item = fields['items']['items']
                        self.assertTrue(item.get('$ref') or item.get('properties'))




class Concurrency(unittest.IsolatedAsyncioTestCase):

    async def test_commit_between_snapshot_and_parking_and_disconnect(self):
        waits = Waits()
        disconnect = asyncio.Event()
        snapshots = 0

        class Request:
            async def receive(self):
                await disconnect.wait()
                return {'type': 'http.disconnect'}

        async def snapshot():
            nonlocal snapshots
            snapshots += 1
            if snapshots == 1:
                waits.notify({(Source.CREDENTIAL, 7)})
                await asyncio.sleep(0.3)  # Commit notification arrives before the query returns.
            return dict(member_id=7, status='changed' if snapshots == 2 else 'timeout',
                        events=['changed'] if snapshots == 2 else [])

        async with asyncio.timeout(0.8):
            data = dict(timeout_seconds=10, sources=[dict(kind='public', after='start')])
            result = await waits.poll(Request(), data, snapshot)
            self.assertEqual(result['events'], ['changed'])
            disconnect.set()
            with self.assertRaises(ConnectionError):
                await waits.poll(Request(), data, snapshot)
        self.assertFalse(waits.active)

    async def test_idle_snapshot_is_not_a_timer_and_unrelated_commits_do_not_wake(self):
        waits = Waits()
        started = asyncio.Event()
        snapshots = 0

        class Reader:
            async def receive(self):
                await asyncio.Future()

        async def snapshot():
            nonlocal snapshots
            started.set()
            snapshots += 1
            return dict(member_id=7, events=[], status='timeout')

        data = dict(timeout_seconds=2, sources=[dict(kind='public', after='start')])
        poll = asyncio.create_task(waits.poll(Reader(), data, snapshot))
        await started.wait()
        waits.notify({(Source.CREDENTIAL, 8), (Source.ROOM, 42), (Source.BLOCKS, 8)})
        await asyncio.sleep(1.1)
        self.assertEqual(snapshots, 1)
        await poll
        self.assertEqual(snapshots, 2)
        self.assertFalse(waits.pending)

    async def test_parked_wait_yields_and_logout_wakes_it(self):
        waits = Waits()
        parked = asyncio.Event()

        async def snapshot(intent):
            return {'member_id': intent.handle, 'events': [], 'status': 'timeout'}

        endpoints = Endpoints(waits, None, https_proxy=None, outcome=snapshot, guest_read=None, reader=None, directory=None)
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
            poll = group.create_task(post('wait', dict(timeout_seconds=10, sources=[dict(kind='public', after='start')])))
            await parked.wait()
            self.assertEqual(waits.active['member'], 1)
            self.assertEqual(await post('end-session', {}), (200, {}))
            status, result = await poll
            self.assertEqual((status, result['error']), (401, 'invalid_token'))
            self.assertFalse(waits.active)
