"""Letter protocol and delivery tests without a running guild."""
import json
import sys
import unittest
from unittest.mock import Mock

from bridge import protocol, runtime
from . import calculator


DESCRIBE = '{"protocol":"facility/1","action":"describe"}'
ADD = {'protocol': 'facility/1', 'action': 'invoke', 'request_id': '加法',
       'operation': 'math.add', 'arguments': {'a': 37, 'b': -5}}


class Letters(unittest.TestCase):
    def test_only_explicit_requests(self):
        for body in ('Please add 3 and 4.', '> ' + DESCRIBE, '[]', DESCRIBE + '!',
                     DESCRIBE.replace('describe', 'result'), DESCRIBE.replace('facility/1', 'other'),
                     json.dumps(ADD).replace('"a":', '"a":1,"a":')):
            self.assertIsNone(protocol.reply(body, calculator))
        for change, error in [({'operation': 'shell'}, 'unknown_operation'),
                              ({'arguments': {'a': True, 'b': 1}}, 'invalid_arguments'),
                              ({'extra': 'field'}, 'invalid_request')]:
            result = protocol.reply(json.dumps(ADD | change), calculator)
            self.assertEqual((result['request_id'], result['error']), ('加法', error))

    def test_carry_past_decimal_budget(self):
        if limit := sys.get_int_max_str_digits():
            args = {'a': 10 ** limit - 1, 'b': 1}
            result = protocol.reply(json.dumps(ADD | {'arguments': args}), calculator)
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
            runtime.poll(client, calculator)
        self.assertEqual(runtime.poll(client, calculator), 1)
        calls = client.call.call_args_list
        self.assertEqual(calls[:5], calls[5:])
        self.assertEqual(calls[1].args, ('inbox', {'before': 'p1.ab'}))
        self.assertEqual(calls[3].args, ('download-unread', {'query': {'room_id': 'r'}, 'source': 's'}))
        self.assertEqual(calls[4].args[0], 'send')
        self.assertEqual(calls[4].args[1]['message_ids'], ['m'])
