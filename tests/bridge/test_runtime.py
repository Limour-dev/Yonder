"""Letter protocol and delivery tests without a running guild."""
import json
import sys
import unittest
from threading import Event
from unittest.mock import Mock

from bridge import protocol, runtime
from bridge.client import Client
from . import calculator


DESCRIBE = '{"protocol":"facility/1","action":"describe"}'
ADD = {'protocol': 'facility/1', 'action': 'invoke', 'request_id': '加法',
       'operation': 'math.add', 'arguments': {'a': 37, 'b': -5}}


def reply(body):
    letter = runtime.Letter(Mock(), 'r', {'sender': 's', 'message_id': 'm'}, body)
    return protocol.reply(letter, calculator.MANIFEST, calculator.invoke)


class Letters(unittest.TestCase):
    def test_only_explicit_requests(self):
        for body in ('Please add 3 and 4.', '> ' + DESCRIBE, '[]', DESCRIBE + '!',
                     DESCRIBE.replace('describe', 'result'), DESCRIBE.replace('facility/1', 'other'),
                     json.dumps(ADD).replace('"a":', '"a":1,"a":')):
            self.assertIsNone(reply(body))
        for change, error in [({'operation': 'shell'}, 'unknown_operation'),
                              ({'arguments': {'a': True, 'b': 1}}, 'invalid_arguments'),
                              ({'operation': None}, 'invalid_request')]:
            result = reply(json.dumps(ADD | change))
            self.assertEqual((result['request_id'], result['error']), ('加法', error))

    def test_extensions_and_context(self):
        data = ADD | {'trace': 'trace-id'}
        letter = runtime.Letter(Mock(), 'r', {'sender': 's', 'message_id': 'm'}, json.dumps(data))
        invoke = Mock(return_value={'output': 32})
        self.assertEqual(protocol.reply(letter, {}, invoke)['output'], 32)
        invoke.assert_called_once_with(letter, data)
        self.assertEqual((letter.sender, letter.message_id), ('s', 'm'))
        self.assertEqual(reply(json.dumps(json.loads(DESCRIBE) | {'locale': 'zh'}))['action'], 'manifest')

    def test_preserve_unhandled_prefix(self):
        client = Mock()
        client.call.return_value = {'items': [{'message_id': 'a', 'body': 'hello'},
                                              {'message_id': 'b', 'body': DESCRIBE}]}
        handler = Mock(return_value=None)
        self.assertEqual(runtime.process(client, handler, 'r'), 0)
        handler.assert_called_once()
        client.call.assert_called_once_with('unread', {'room_id': 'r'})

    def test_slow_and_failed_handlers_do_not_block_another_room(self):
        client = Mock()
        waiting, answered = Event(), Event()

        def call(op, data, *args):
            if op == 'inbox':
                return {'items': [{'kind': 'dm', 'room_id': r, 'unread': 1} for r in ('slow', 'fast')],
                        'next_before': None}
            if op == 'unread':
                return {'items': [{'message_id': data['room_id'], 'body': 'hello'}]}
            self.assertEqual((op, data['reply_to_id'], data['body']), ('send', 'fast', 'ok'))
            answered.set()

        def handle(letter):
            if letter.room_id == 'slow':
                waiting.set()
                if answered.wait(3):
                    raise ValueError('private contents')
                return 'timed out'
            waiting.wait(3)
            return 'ok'

        client.call.side_effect = call
        with unittest.mock.patch('sys.stderr') as log:
            self.assertEqual(runtime.poll(client, handle), 1)
        self.assertIn('ValueError', str(log.write.call_args_list))
        self.assertNotIn('private contents', str(log.write.call_args_list))

    def test_wait_respects_published_limit(self):
        client = Mock()
        client.call.return_value = {'events': []}
        with unittest.mock.patch('bridge.client.WAIT_SECONDS', 17):
            self.assertEqual(Client.wait(client, 'm'), [])
            client.call.assert_called_once_with('wait', {'dm_after': 'm', 'timeout_seconds': 17})

    def test_serve_waits_and_drains_pages_in_order(self):
        client = Mock()
        sent = []
        finished = Event()

        def watch(after):
            if after == 'start':
                return [{'message_id': 'b'}]
            self.assertEqual(after, 'b')
            self.assertTrue(finished.wait(3))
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
            runtime.serve(client, lambda letter: runtime.ACK)
        self.assertEqual(sent, ['a', 'b'])

    def test_carry_past_decimal_budget(self):
        if limit := sys.get_int_max_str_digits():
            args = {'a': 10 ** limit - 1, 'b': 1}
            result = reply(json.dumps(ADD | {'arguments': args}))
            self.assertEqual(result['error'], 'result_too_large')

    def test_missing_letter_refreshes_inbox_but_bad_credentials_stop(self):
        for op in ('send', 'download-unread'):
            self.assertTrue(runtime.Rejected(op, 404, {'error': 'not_found'}).retry)
            self.assertFalse(runtime.Rejected(op, 401, {'error': 'unauthorized'}).retry)

    def test_continuation_and_retry(self):
        client = Mock()
        inbox = {'items': [{'kind': 'group', 'unread': 1}], 'next_before': 'p1.ab'}
        next_page = {'items': [{'kind': 'dm', 'room_id': 'r', 'unread': 1}], 'next_before': None}
        batch = {'items': [{'message_id': 'm', 'body': {'source': 's', 'size': len(DESCRIBE)}}]}
        reads = [inbox, next_page, batch, DESCRIBE]
        client.call.side_effect = [*reads, TimeoutError(), *reads, {}]
        with self.assertRaises(TimeoutError):
            runtime.poll(client, calculator.handle)
        self.assertEqual(runtime.poll(client, calculator.handle), 1)
        calls = client.call.call_args_list
        self.assertEqual(calls[:5], calls[5:])
        self.assertEqual(calls[1].args, ('inbox', {'before': 'p1.ab'}))
        self.assertEqual(calls[3].args, ('download-unread', {'query': {'room_id': 'r'}, 'source': 's'}))
        self.assertEqual(calls[4].args[0], 'send')
        self.assertEqual(calls[4].args[1]['message_ids'], ['m'])
