"""Signed relay frames, sealed input bounds and private RPC invariants."""
import ssl
from base64 import b64encode
from hashlib import sha256
from unittest import TestCase
from io import BytesIO
from unittest.mock import patch

from yonder import relay_stream as server_stream
from skills.yonder.scripts.client import relay_stream, transport, cli_writes
from skills.yonder.scripts.client.common import SEALED_PREFIX
from skills.yonder.scripts.client.cli_request import InvalidRequest
from skills.yonder.scripts.client.secret_files import ResourceUnavailable


class StreamChecks(TestCase):
    def test_relay_replay_and_truncation(self):
        for replay in (False, True):
            private, public = relay_stream.offer()
            server, ticket = server_stream.accept(public)
            _, client = relay_stream.connect(private, ticket)
            client.finish_handshake(server.hello(client.hello()))
            data = dict(block='x' * 40000)
            records = client.send(data)
            if replay:
                self.assertEqual(server.receive(records), data)
            with self.assertRaises((ValueError, ssl.SSLError)):
                server.receive(records if replay else records[:-1])

    def test_original_must_match_the_requested_query_and_byte_count(self):
        from skills.yonder.scripts.client import client_rpc
        query = dict(message_id='1' * 16)
        source = 'f' * 64
        page = {'body': dict(source=source, size=4)}
        route = (1, None, None, None)
        with patch.object(client_rpc, 'exchange', return_value=(200, b'abc')) as fetch:
            with self.assertRaisesRegex(ValueError, 'incomplete original'):
                client_rpc.complete(route, 'message', query | {'read_session': True}, 200, page)
            fetch.assert_called_once_with(*route, 'download-message', dict(query=query, source=source), '')
            self.assertIsInstance(page['body'], dict)

    def test_rpc_refuses_unaffordable_reply_before_reading(self):
        from email.message import Message
        headers = Message()
        headers['Content-Type'] = 'application/octet-stream'
        headers['Content-Length'] = '2'
        stream = BytesIO(b'{}')
        with patch.object(transport, 'require_memory', side_effect=ResourceUnavailable), self.assertRaises(ResourceUnavailable):
            transport.read_rpc_body(headers, stream, None)
        self.assertEqual(stream.tell(), 0)

    def test_sealed_spool_rejects_interior_padding_even_with_matching_digest(self):
        raw = SEALED_PREFIX.encode() + b64encode(b'x' * 180001)
        for body in (raw, raw + b'AAAA'):
            target = BytesIO()
            expected = sha256(body).hexdigest()
            if body == raw:
                cli_writes.spool_sealed(target, body[:65537], BytesIO(body[65537:]), expected)
                self.assertEqual(target.getvalue(), raw)
            else:
                with self.assertRaises(InvalidRequest):
                    cli_writes.spool_sealed(target, body[:65537], BytesIO(body[65537:]), expected)
