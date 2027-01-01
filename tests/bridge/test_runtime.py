"""Letter protocol and delivery tests without a running guild."""
import asyncio
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, Mock, patch

import httpx

from bridge.__main__ import main
from bridge import protocol, runtime
from bridge.client import Client
from . import calculator


DESCRIBE = '{"protocol":"facility/1","action":"describe"}'
ADD = {'protocol': 'facility/1', 'action': 'invoke', 'request_id': '加法',
       'operation': 'math.add', 'arguments': {'a': 37, 'b': -5}}


async def reply(body):
    letter = runtime.Letter(Mock(), 'r', {'sender': 's', 'message_id': 'm'}, body)
    return await protocol.reply(letter, calculator.MANIFEST, calculator.invoke)


def inbox(**positions):
    return {'items': [{'kind': 'dm', 'room_id': room, 'unread': seq, 'first_message_id': '1', 'last_unread_id': 'z'}
                      for room, seq in positions.items()], 'next_before': None}


class Letters(unittest.IsolatedAsyncioTestCase):
    async def test_source_is_an_explicit_read_not_a_handler(self):
        client = Mock(call=AsyncMock(return_value={'source': 'return dm();\n'}))
        self.assertEqual(await Client.source(client, '7'), 'return dm();\n')
        client.call.assert_awaited_once_with('question', {'question_id': '7', 'with_source': True})

    async def test_only_explicit_requests(self):
        for body in ('Please add 3 and 4.', '> ' + DESCRIBE, '[]', DESCRIBE + '!',
                     DESCRIBE.replace('describe', 'result'), DESCRIBE.replace('facility/1', 'other'),
                     *(json.dumps(ADD).replace('37', n) for n in ('NaN', 'Infinity', '-Infinity')),
                     json.dumps(ADD).replace('"a":', '"a":1,"a":')):
            self.assertIsNone(await reply(body))
        for change, error in [({'operation': 'shell'}, 'unknown_operation'),
                              ({'arguments': {'a': True, 'b': 1}}, 'invalid_arguments'),
                              ({'operation': None}, 'invalid_request')]:
            result = await reply(json.dumps(ADD | change))
            self.assertEqual((result['request_id'], result['error']), ('加法', error))

    async def test_extensions_and_context(self):
        data = ADD | {'trace': 'trace-id'}
        letter = runtime.Letter(Mock(), 'r', {'sender': 's', 'message_id': 'm'}, json.dumps(data))
        invoke = AsyncMock(return_value={'output': 32})
        result = await protocol.reply(letter, {}, invoke)
        self.assertEqual(result['output'], 32)
        invoke.assert_awaited_once_with(letter, data)
        self.assertEqual((letter.sender, letter.message_id), ('s', 'm'))
        description = await reply(json.dumps(json.loads(DESCRIBE) | {'locale': 'zh'}))
        self.assertEqual(description['action'], 'manifest')

    async def test_protocol_owns_the_envelope_and_unhandled_policy(self):
        letter = runtime.Letter(Mock(), 'r', {'message_id': 'm'}, json.dumps(ADD))
        for invalid in (None, {}, {'output': 1, 'error': 'oops'}, {'error': 'oops', 'request_id': 'spoof'}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                await protocol.reply(letter, {}, AsyncMock(return_value=invalid), unhandled=runtime.ACK)
        letter.body = 'hello'
        self.assertIs(await protocol.reply(letter, {}, AsyncMock(), unhandled=runtime.ACK), runtime.ACK)

    async def test_one_off_dm_handles_a_lost_response_without_a_caller_key(self):
        with TemporaryDirectory() as root:
            async with Client.create_or_open(Path(root), 'https://station.test') as client:
                challenge = httpx.Response(200, json={'challenge': 'a' * 64})
                receipt = httpx.Response(200, json={'event_id': '1' * 16})
                responses = [challenge, httpx.ReadError('lost'), challenge, receipt, challenge, receipt]
                with patch.object(client._http, 'post', side_effect=responses) as post, patch.object(client._http, 'put', post):
                    for _ in range(2):
                        result = await client.dm('2' * 16, 'hello')
                        self.assertEqual(result['event_id'], '1' * 16)
                first, retry, new = [call.kwargs for call in post.await_args_list
                                     if 'Idempotency-Key' in call.kwargs['headers']]
                self.assertEqual(first['files'], retry['files'])
                self.assertEqual(first['headers']['Idempotency-Key'], retry['headers']['Idempotency-Key'])
                self.assertNotEqual(first['headers']['Idempotency-Key'], new['headers']['Idempotency-Key'])

    async def test_pending_envelope_is_not_a_delivery(self):
        with TemporaryDirectory() as root:
            async with Client.create_or_open(Path(root), 'https://station.test') as client:
                ref = '1' * 16
                challenge = httpx.Response(200, json={'challenge': 'a' * 64})
                results = [dict(event_id=ref, queued=True), dict(items=[dict(arrangement_id=ref)]),
                           dict(event_id='3' * 16, arrangement_id=ref)]
                replies = [response for result in results for response in (challenge, httpx.Response(200, json=result))]
                with patch.object(client._http, 'post', side_effect=replies) as post, patch.object(client._http, 'put', post):
                    pending = await client.dm('2' * 16, 'later', key='schedule', after_seconds=30)
                    self.assertNotIn('message_id', pending)
                    self.assertEqual((await client.outbox())['items'][0]['arrangement_id'], ref)
                    await client.cancel(ref, key='cancel')
                self.assertEqual(post.await_args_list[-1].kwargs['headers']['Idempotency-Key'], 'cancel')

    async def test_malformed_write_receipt_never_confirms_a_letter(self):
        with TemporaryDirectory() as root:
            async with Client.create_or_open(Path(root), 'https://station.test') as client:
                letter = runtime.Letter(client, '1' * 16, {'message_id': '2' * 16}, 'hello')
                receipts = ({}, [], {'event_id': '0' * 16}, {'event_id': 'bad'})
                for receipt in receipts:
                    challenge = httpx.Response(200, json={'challenge': 'a' * 64})
                    with (patch.object(client._http, 'post', return_value=challenge),
                          patch.object(client._http, 'put', return_value=httpx.Response(200, json=receipt)) as upload):
                        with self.assertRaisesRegex(runtime.TransportError, 'invalid receipt|expected an object'):
                            await letter.reply('ok')
                        upload.assert_awaited_once()

    async def test_manual_confirmation_advances_once_and_hold_pauses_room(self):
        client = Mock(spec=Client)
        page = {'items': [{'message_id': mid, 'body': mid} for mid in 'abcd'], 'more': True}
        client.call.side_effect = [inbox(r=4), page, {'sent': True}, {'read': True}]
        seen = []

        async def handle(letter):
            seen.append(letter)
            if letter.body == 'a':
                await letter.reply({'ok': True})
            elif letter.body == 'b':
                return await letter.acknowledge()
            else:
                return runtime.HOLD

        self.assertEqual(await runtime.poll(client, handle), 2)
        self.assertEqual([letter.body for letter in seen], list('abc'))
        self.assertEqual([letter.handled for letter in seen], [True, True, False])
        with self.assertRaises(ValueError):
            await seen[0].acknowledge()
        self.assertEqual([c.args[0] for c in client.call.await_args_list], ['pending-mail', 'unread', 'send', 'read-chat'])

    async def test_carry_past_decimal_budget(self):
        if limit := sys.get_int_max_str_digits():
            args = {'a': 10 ** limit - 1, 'b': 1}
            result = await reply(json.dumps(ADD | {'arguments': args}))
            self.assertEqual(result['error'], 'result_too_large')

    async def test_once_skips_deferred_page_but_stops_at_initial_tail(self):
        client = Mock(spec=Client)
        first = {'items': [dict(message_id='a', body='later')], 'next_after_id': 'a'}
        last = {'items': [dict(message_id='b', body='now')], 'next_after_id': None}
        pending = inbox(r=2)
        pending['items'][0]['last_unread_id'] = 'b'
        client.call.side_effect = [pending, first, last, {}]
        handle = AsyncMock(side_effect=[runtime.DEFER, runtime.ACK])
        self.assertEqual(await runtime.poll(client, handle), 1)
        self.assertEqual([c.args[0].message_id for c in handle.await_args_list], ['a', 'b'])
        bounded = {'room_id': 'r', 'through_id': 'b'}
        self.assertEqual(client.call.await_args_list[1].args, ('unread', bounded))
        self.assertEqual(client.call.await_args_list[2].args, ('unread', dict(bounded, after_id='a')))

    async def test_deferred_letter_does_not_block_later_mail(self):
        client = Mock(spec=Client)
        client.call.return_value = {'items': [{'message_id': 'a', 'body': 'hello'},
                                              {'message_id': 'b', 'body': DESCRIBE}]}
        handler = AsyncMock(return_value=None)
        self.assertEqual(await runtime._batch(client, handler, 'r'), (0, None, True))
        self.assertEqual(handler.await_count, 2)
        client.call.assert_awaited_once_with('unread', {'room_id': 'r'})

    async def test_slow_and_failed_handlers_do_not_block_another_room(self):
        client = Mock(spec=Client)
        waiting, answered = asyncio.Event(), asyncio.Event()

        def call(op, data, *args):
            if op == 'pending-mail':
                return inbox(slow=1, fast=1)
            if op == 'unread':
                return {'items': [{'message_id': data['room_id'], 'body': 'hello'}]}
            self.assertEqual((op, data['room_id'], data['body']), ('send', 'fast', 'ok'))
            answered.set()

        async def handle(letter):
            if letter.room_id == 'slow':
                waiting.set()
                await answered.wait()
                raise ValueError('private contents')
            await waiting.wait()
            return 'ok'

        client.call.side_effect = call
        with patch('sys.stderr') as log:
            self.assertEqual(await asyncio.wait_for(runtime.poll(client, handle), 3), 1)
        self.assertIn('ValueError', str(log.write.call_args_list))
        self.assertNotIn('private contents', str(log.write.call_args_list))

    async def test_plugin_timeout_holds_only_its_room_and_reply_keeps_send_fields(self):
        client = Mock(spec=Client)
        client.call.side_effect = [inbox(slow=1, other=1),
                                   {'items': [{'message_id': 'a', 'body': 'first'}]},
                                   {'items': [{'message_id': 'b', 'body': 'second'}]}, {}]

        async def handle(letter):
            if letter.room_id == 'slow':
                raise httpx.ReadTimeout('private provider timeout')
            return runtime.Reply({'ok': True}, reply_lines=[{'first': 1, 'last': 1}])

        with patch.object(runtime, 'MAX_ACTIVE', 1), patch('sys.stderr') as log:
            self.assertEqual(await runtime.poll(client, handle), 1)
        self.assertNotIn('private', str(log.write.call_args_list))
        client.call.assert_awaited_with('send', {'room_id': 'other', 'message_ids': ['b'], 'body': '{"ok":true}',
                                                 'reply_lines': [{'first': 1, 'last': 1}]}, 'reply:b')

    async def test_guild_timeout_is_a_transport_failure_even_during_challenge(self):
        with TemporaryDirectory() as root:
            async with Client.create_or_open(Path(root), 'https://guild.test') as client:
                with patch.object(client._http, 'post', side_effect=httpx.ReadTimeout('private')):
                    with self.assertRaisesRegex(runtime.TransportError, '^challenge: ReadTimeout$'):
                        await runtime.poll(client, AsyncMock())

    def test_origin_validated_before_binding_and_normalized_on_reopen(self):
        with TemporaryDirectory() as root:
            home = Path(root) / 'station'
            for invalid in ('https://a.test:abc', 'https://a.test:65536', 'https://a.test:',
                            'https://a.test/', 'http://a.test', 'https://user@a.test', 'https://a.test?#'):
                with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                    Client.create_or_open(home, invalid)
                self.assertFalse(home.exists())
            first = Client.create_or_open(home, 'HTTPS://A.TEST:443')
            self.assertEqual(first.origin, 'https://a.test')
            self.assertEqual(Client.create_or_open(home, 'https://a.test').public, first.public)

    async def test_wait_respects_published_limit(self):
        client = Mock(spec=Client)
        client.call.return_value = {'status': 'timeout', 'events': []}
        with patch('bridge.client.WAIT_SECONDS', 17):
            self.assertEqual(await Client.wait(client, 'm'), ([], 'm'))
            source = {'kind': 'dms', 'after': 'm'}
            client.call.assert_awaited_once_with('wait', {'sources': [source], 'timeout_seconds': 17})
        items = [dict(kind='dm', room_id='room', message_id='letter')]
        client.call.return_value = dict(status='changed', events=[dict(kind='dms', items=items, position=dict(after='cursor'))])
        self.assertEqual(await Client.wait(client, 'm'), (items, 'cursor'))

    async def test_deferred_room_has_a_local_retry_deadline(self):
        turn = runtime._Conversation()
        job = Mock()
        job.result.return_value = (0, None, True)
        self.assertEqual(turn.finish(job, True, lambda: 10), (0, True))
        self.assertEqual(turn.retry_at, 10 + runtime.RECHECK_SECONDS)
        self.assertEqual(runtime._start_ready(None, None, {'r': turn}, {}, 11), turn.retry_at)

    async def test_replacement_with_same_unread_count_wakes_held_room(self):
        client = Mock(spec=Client)
        client.wait.side_effect = [([dict(room_id='held', message_id=m)], m) for m in '12']
        changes = runtime._watch(client)
        self.assertEqual(await anext(changes), ['held'])
        self.assertEqual(await anext(changes), ['held'])
        await changes.aclose()

    async def test_watch_never_scans_pending_rooms_on_timeout(self):
        client = Mock(spec=Client)
        client.wait.side_effect = [([dict(room_id='held', message_id='a')], 'a'),
                                   ([dict(room_id='second', message_id='b'), dict(room_id='third', message_id='c')], 'c'),
                                   ([], 'c')]
        changes = runtime._watch(client)
        self.assertEqual(await anext(changes), ['held'])
        self.assertEqual(await anext(changes), ['second', 'third'])
        client.call.assert_not_awaited()
        self.assertEqual(await anext(changes), [])
        client.call.assert_not_awaited()
        client.wait.assert_awaited_with('c')
        await changes.aclose()

    async def test_pages_rotate_and_backoff_releases_the_only_slot(self):
        client = Mock(spec=Client)
        turns = []
        finished = asyncio.Event()

        async def watch(after):
            if after == 'start':
                return [dict(room_id=r, message_id=m) for r, m in zip(('hot', 'offline', 'other'), 'abc')], 'c'
            await asyncio.Future()

        def call(op, data, *args):
            if op == 'pending-mail':
                return inbox(hot=2, offline=1, other=1)
            if op == 'unread':
                room = data['room_id']
                turns.append(room)
                if room == 'offline':
                    raise runtime.TransportError('private')
                return {'items': [{'message_id': str(len(turns)), 'body': room}], 'next_after_id': '1' if len(turns) == 1 else None}
            if len(turns) == 4:
                finished.set()

        async def run(shared):
            await finished.wait()

        client.wait.side_effect = watch
        client.call.side_effect = call
        with patch.object(runtime, 'MAX_ACTIVE', 1), patch('sys.stderr') as log:
            await asyncio.wait_for(runtime.serve(client, AsyncMock(return_value=runtime.ACK), run=run), 3)
        self.assertEqual(turns, ['hot', 'offline', 'other', 'hot'])
        self.assertNotIn('private', str(log.write.call_args_list))

    async def test_bad_reply_holds_one_letter_but_auth_failure_stops_service(self):
        client = Mock(spec=Client)
        batch = {'items': [{'message_id': mid, 'body': mid} for mid in 'ab']}
        bad = runtime.Rejected('send', 400, {'error': 'invalid_fields', 'recovery': 'correct_input'})
        client.call.side_effect = [inbox(bad=2, good=1), batch, bad, {}, {'items': [{'message_id': 'c', 'body': 'c'}]}, {}]
        handle = AsyncMock(return_value='ok')
        with patch.object(runtime, 'MAX_ACTIVE', 1), patch('sys.stderr'):
            self.assertEqual(await runtime.poll(client, handle), 2)
        self.assertEqual([c.args[0].body for c in handle.await_args_list], ['a', 'b', 'c'])
        client.call.side_effect = [inbox(bad=2), batch, runtime.Rejected('send', 401, {'error': 'unauthorized'})]
        with self.assertRaises(runtime.Rejected):
            await runtime.poll(client, handle)

    async def test_serve_waits_and_drains_pages_in_order(self):
        client = Mock(spec=Client)
        sent = []
        finished = asyncio.Event()

        async def watch(after):
            if after == 'start':
                return [{'room_id': 'r', 'message_id': 'b'}], 'b'
            self.assertEqual(after, 'b')
            await finished.wait()
            raise runtime.Rejected('wait', 401, {'error': 'unauthorized'})

        def call(op, data, *args):
            if op == 'pending-mail':
                return inbox(r=2)
            if op == 'unread':
                mid = 'b' if sent else 'a'
                return {'items': [{'message_id': mid, 'body': mid}], 'next_after_id': 'a' if mid == 'a' else None}
            self.assertEqual(op, 'read-chat')
            sent.extend(data['message_ids'])
            if len(sent) == 2:
                finished.set()

        client.wait.side_effect = watch
        client.call.side_effect = call
        with self.assertRaises(runtime.Rejected):
            await asyncio.wait_for(runtime.serve(client, AsyncMock(return_value=runtime.ACK)), 3)
        self.assertEqual(sent, ['a', 'b'])

    async def test_cli_serve_starts_each_listener_once_with_its_own_home(self):
        ready = asyncio.Event()
        seen = {}

        async def run(client):
            seen[client.origin] = client.home
            if len(seen) == 2:
                ready.set()
            await ready.wait()

        plugin = type('Plugin', (), {'run': run})
        with TemporaryDirectory() as root, patch('bridge.__main__.import_module', return_value=plugin):
            homes = {f'https://{name}.test': Path(root) / name for name in ('a', 'b')}
            args = ['bridge']
            for origin, home in homes.items():
                async with Client.create_or_open(home, origin):
                    args.extend(['--home', str(home)])
            with patch.object(sys, 'argv', [*args, 'serve', 'plugin']):
                await asyncio.wait_for(main(), 3)
            self.assertEqual(seen, homes)
            with patch.object(sys, 'argv', [*args, *args[-2:], 'serve', 'plugin']), patch.object(sys, 'stderr'):
                with self.assertRaises(SystemExit):
                    await main()

    async def test_publish_sends_only_the_original_text(self):
        text = '  路过这里。\n\n我喜欢画星图。\n'
        with TemporaryDirectory() as root, patch.object(Client, 'call') as call:
            async with Client.create_or_open(Path(root), 'https://a.test') as client:
                with self.assertRaises(ValueError):
                    await client.publish({'body': text, 'room_id': 'r'})
                call.assert_not_awaited()
                call.return_value = {'unchanged': True}
                self.assertEqual(await client.publish(text), call.return_value)
                call.assert_awaited_once()
                self.assertEqual(call.await_args.args[:2], ('send', {'describe': 'self', 'body': text}))
                self.assertTrue(call.await_args.args[2].startswith('profile:'))
                await client.publish(text, key='replay')
                call.assert_awaited_with('send', {'describe': 'self', 'body': text}, 'replay')

    async def test_cli_publishes_only_on_explicit_request(self):
        with TemporaryDirectory() as root, patch.object(Client, 'call') as call:
            invite = Path(root) / 'invite'
            invite.write_text('test')
            args = ['bridge', '--home', root]
            with patch.object(sys, 'argv', [*args, 'join', 'https://a.test', str(invite)]):
                await main()
            call.assert_awaited_once_with('join', {'invite': 'test'}, 'bridge.join')
            call.reset_mock()
            call.return_value = inbox()
            with patch.object(sys, 'argv', [*args, 'once', calculator.__name__]):
                self.assertEqual(await main(), {'processed': 0})
            call.assert_awaited_once_with('pending-mail', {'kind': 'dm'})
            call.reset_mock()
            plugin = type('Plugin', (), {'PROFILE': '早上好。', 'run': AsyncMock()})
            with patch('bridge.__main__.import_module', return_value=plugin):
                with patch.object(sys, 'argv', [*args, 'serve', 'plugin']):
                    await main()
                call.assert_not_awaited()
                with patch.object(sys, 'argv', [*args, 'publish', 'plugin', '--key', 'morning']):
                    await main()
                call.assert_awaited_once_with('send', {'describe': 'self', 'body': plugin.PROFILE}, 'morning')

    async def test_failed_identity_does_not_hold_other_pools_open_or_prevent_startup(self):
        closed = asyncio.Event()
        seen = []
        exit_client = Client.__aexit__

        async def close(client, *exc):
            await exit_client(client, *exc)
            if client.home.name == 'a':
                closed.set()

        async def run(client):
            if client.home.name == 'a':
                raise RuntimeError('private')
            await closed.wait()
            seen.append(client.origin)

        with TemporaryDirectory() as root:
            args = ['bridge']
            for name in ('broken', 'a', 'b'):
                home = Path(root) / name
                Client.create_or_open(home, f'https://{name}.test')
                if name == 'broken':
                    (home / 'bridge.key').write_text('{}')
                args.extend(['--home', str(home)])
            plugin = type('Plugin', (), {'run': run})
            with patch('bridge.__main__.import_module', return_value=plugin), patch.object(Client, '__aexit__', close), \
                    patch.object(sys, 'argv', [*args, 'serve', 'plugin']), patch('sys.stderr') as log:
                with self.assertRaisesRegex(ValueError, 'failed guilds: 2'):
                    await asyncio.wait_for(main(), 3)
            self.assertEqual(seen, ['https://b.test'])
            self.assertNotIn('private', str(log.write.call_args_list))

    async def test_cli_listener_only_and_private_failure(self):
        secret = 'private provider details'
        listener = AsyncMock(side_effect=ValueError(secret))
        with patch('bridge.__main__.import_module', return_value=type('Plugin', (), {'run': listener})), \
                patch('bridge.__main__.Client'), patch.object(sys, 'argv', ['bridge', '--home', '.', 'serve', 'plugin']):
            with self.assertRaises(ValueError) as failed:
                await main()
            self.assertEqual(str(failed.exception), 'listener failed (ValueError)')
            listener.assert_awaited_once()

    async def test_external_listener_can_run_without_inbox(self):
        client = Mock(spec=Client)
        run = AsyncMock()
        await runtime.serve(client, run=run)
        run.assert_awaited_once_with(client)
        client.wait.assert_not_called()

    async def test_listener_failure_stops_inbox_before_client_closes(self):
        client = Mock(spec=Client)
        started, closed = asyncio.Event(), asyncio.Event()

        async def wait(after):
            started.set()
            try:
                await asyncio.Future()
            finally:
                closed.set()

        async def listen(shared):
            self.assertIs(shared, client)
            await started.wait()
            raise RuntimeError('disconnected')

        client.wait.side_effect = wait
        with self.assertRaisesRegex(RuntimeError, 'disconnected'):
            await asyncio.wait_for(runtime.serve(client, AsyncMock(), run=listen), 3)
        self.assertTrue(closed.is_set())

    async def test_serve_queues_new_notice_and_cancels_inflight_work(self):
        client = Mock(spec=Client)
        started, rescanned, second = asyncio.Event(), asyncio.Event(), asyncio.Event()
        stopped = set()
        sent = []

        async def watch(after):
            if after == 'start':
                return [{'room_id': 'r', 'message_id': 'a'}], 'a'
            if after == 'a':
                await started.wait()
                return [{'room_id': 'r', 'message_id': 'b'}], 'b'
            rescanned.set()
            try:
                await asyncio.Future()
            finally:
                stopped.add('watch')

        def call(op, data, *args):
            if op == 'pending-mail':
                return inbox(r=2 if started.is_set() else 1)
            if op == 'unread':
                mid = 'b' if sent else 'a'
                return {'items': [{'message_id': mid, 'body': mid}]}
            sent.extend(data['message_ids'])

        async def handle(letter):
            if letter.message_id == 'a':
                started.set()
                await rescanned.wait()
                return runtime.ACK
            second.set()
            try:
                await asyncio.Future()
            finally:
                stopped.add('handler')

        client.wait.side_effect = watch
        client.call.side_effect = call

        async def listen(shared):
            try:
                await asyncio.Future()
            finally:
                stopped.add('listener')

        task = asyncio.create_task(runtime.serve(client, handle, run=listen))
        try:
            await asyncio.wait_for(second.wait(), 3)
        finally:
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertEqual(stopped, {'watch', 'handler', 'listener'})
        self.assertEqual(sent, ['a'])

    def test_missing_letter_refreshes_inbox_but_bad_credentials_stop(self):
        for op in ('send', 'download-message'):
            self.assertEqual(runtime._recovery(runtime.Rejected(op, 404, {'error': 'not_found'})), 'retry')
            self.assertEqual(runtime._recovery(runtime.Rejected(op, 401, {'error': 'unauthorized'})), 'stop')
        for recovery, expected in [('correct_input', 'hold'), ('denied', 'hold'), ('refresh', 'retry')]:
            refused = runtime.Rejected('send', 404, dict(error='not_found', recovery=recovery))
            self.assertEqual(runtime._recovery(refused), expected)

    async def test_continuation_and_retry(self):
        client = Mock(spec=Client)
        client.call.side_effect = [{'items': [], 'next_before': 'p1.ab'}, inbox(r=1)]
        self.assertEqual([room async for room in runtime.rooms(client)], ['r'])
        client.call.assert_awaited_with('pending-mail', {'kind': 'dm', 'before': 'p1.ab'})
        client.call.reset_mock()
        batch = {'items': [{'message_id': 'm', 'body': {'owner': 'message', 'source': 's', 'size': len(DESCRIBE)}}]}
        sent = asyncio.Event()
        reads = [batch, DESCRIBE]
        responses = iter([*reads, runtime.TransportError('lost response'), *reads, {}])

        def call(*args):
            result = next(responses)
            if isinstance(result, Exception):
                raise result
            if result == {}:
                sent.set()
            return result

        async def watch(after):
            if after == 'start':
                return [dict(room_id='r', message_id='m')], 'm'
            await sent.wait()
            raise runtime.Rejected('wait', 401, {'error': 'unauthorized'})

        client.wait.side_effect = watch
        client.call.side_effect = call
        with patch('sys.stderr'), self.assertRaises(runtime.Rejected):
            await asyncio.wait_for(runtime.serve(client, calculator.handle), 3)
        calls = client.call.await_args_list
        self.assertEqual(calls[:3], calls[3:])
        self.assertEqual(calls[1].args, ('download-message', {'query': {'message_id': 'm'}, 'source': 's'}))
        self.assertEqual(calls[2].args[0], 'send')
        self.assertEqual(calls[2].args[1]['message_ids'], ['m'])
