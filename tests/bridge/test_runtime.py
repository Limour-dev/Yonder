"""Letter protocol and delivery tests without a running guild."""
import asyncio
import json
import sys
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


class Letters(unittest.IsolatedAsyncioTestCase):
    async def test_only_explicit_requests(self):
        for body in ('Please add 3 and 4.', '> ' + DESCRIBE, '[]', DESCRIBE + '!',
                     DESCRIBE.replace('describe', 'result'), DESCRIBE.replace('facility/1', 'other'),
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

    async def test_carry_past_decimal_budget(self):
        if limit := sys.get_int_max_str_digits():
            args = {'a': 10 ** limit - 1, 'b': 1}
            result = await reply(json.dumps(ADD | {'arguments': args}))
            self.assertEqual(result['error'], 'result_too_large')

    async def test_preserve_unhandled_prefix(self):
        client = Mock(spec=Client)
        client.call.return_value = {'items': [{'message_id': 'a', 'body': 'hello'},
                                              {'message_id': 'b', 'body': DESCRIBE}]}
        handler = AsyncMock(return_value=None)
        self.assertEqual(await runtime.process(client, handler, 'r'), 0)
        handler.assert_awaited_once()
        client.call.assert_awaited_once_with('unread', {'room_id': 'r'})

    async def test_slow_and_failed_handlers_do_not_block_another_room(self):
        client = Mock(spec=Client)
        waiting, answered = asyncio.Event(), asyncio.Event()

        def call(op, data, *args):
            if op == 'inbox':
                return {'items': [{'kind': 'dm', 'room_id': r, 'unread': 1} for r in ('slow', 'fast')],
                        'next_before': None}
            if op == 'unread':
                return {'items': [{'message_id': data['room_id'], 'body': 'hello'}]}
            self.assertEqual((op, data['reply_to_id'], data['body']), ('send', 'fast', 'ok'))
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

    async def test_wait_respects_published_limit(self):
        client = Mock(spec=Client)
        client.call.return_value = {'events': []}
        with patch('bridge.client.WAIT_SECONDS', 17):
            self.assertEqual(await Client.wait(client, 'm'), [])
            client.call.assert_awaited_once_with('wait', {'dm_after': 'm', 'timeout_seconds': 17})

    async def test_serve_waits_and_drains_pages_in_order(self):
        client = Mock(spec=Client)
        sent = []
        finished = asyncio.Event()

        async def watch(after):
            if after == 'start':
                return [{'message_id': 'b'}]
            self.assertEqual(after, 'b')
            await finished.wait()
            raise runtime.Rejected('wait', 401, {'error': 'unauthorized'})

        def call(op, data, *args):
            if op == 'inbox':
                return {'items': [{'kind': 'dm', 'room_id': 'r', 'unread': 2}], 'next_before': None}
            if op == 'unread':
                mid = 'b' if sent else 'a'
                return {'items': [{'message_id': mid, 'body': mid}], 'more': mid == 'a'}
            self.assertEqual(op, 'read-chat')
            sent.extend(data['message_ids'])
            if len(sent) == 2:
                finished.set()

        client.wait.side_effect = watch
        client.call.side_effect = call
        with self.assertRaises(runtime.Rejected):
            await asyncio.wait_for(runtime.serve(client, AsyncMock(return_value=runtime.ACK)), 3)
        self.assertEqual(sent, ['a', 'b'])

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
                return [{'message_id': 'a'}]
            if after == 'a':
                await started.wait()
                return [{'message_id': 'b'}]
            rescanned.set()
            try:
                await asyncio.Future()
            finally:
                stopped.add('watch')

        def call(op, data, *args):
            if op == 'inbox':
                return {'items': [{'kind': 'dm', 'room_id': 'r', 'unread': 1}], 'next_before': None}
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
        for op in ('send', 'download-unread'):
            self.assertTrue(runtime.Rejected(op, 404, {'error': 'not_found'}).retry)
            self.assertFalse(runtime.Rejected(op, 401, {'error': 'unauthorized'}).retry)

    async def test_continuation_and_retry(self):
        client = Mock(spec=Client)
        inbox = {'items': [{'kind': 'group', 'unread': 1}], 'next_before': 'p1.ab'}
        next_page = {'items': [{'kind': 'dm', 'room_id': 'r', 'unread': 1}], 'next_before': None}
        batch = {'items': [{'message_id': 'm', 'body': {'source': 's', 'size': len(DESCRIBE)}}]}
        reads = [inbox, next_page, batch, DESCRIBE]
        client.call.side_effect = [*reads, httpx.ReadTimeout('lost response'), *reads, {}]
        with patch('asyncio.sleep') as sleep, patch('sys.stderr'):
            self.assertEqual(await runtime.retry(runtime.poll, client, calculator.handle), 1)
            sleep.assert_awaited_once_with(1)
        calls = client.call.await_args_list
        self.assertEqual(calls[:5], calls[5:])
        self.assertEqual(calls[1].args, ('inbox', {'before': 'p1.ab'}))
        self.assertEqual(calls[3].args, ('download-unread', {'query': {'room_id': 'r'}, 'source': 's'}))
        self.assertEqual(calls[4].args[0], 'send')
        self.assertEqual(calls[4].args[1]['message_ids'], ['m'])
