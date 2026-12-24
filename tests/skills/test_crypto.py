"""Signed RPC frames and private bodies. Never connect to a remote host."""

from base64 import b64encode
from hashlib import sha256
import ssl
from unittest import TestCase
from io import BytesIO
import shutil
from unittest.mock import patch

from tests.client import SerialClientCase
from yonder import rpc as server_rpc, relay_stream as server_stream
from skills.yonder.scripts.client import __main__ as cli, rpc, sealed
from skills.yonder.scripts.client.common import digest, encode
from skills.yonder.scripts.client.identity import Member
from skills.yonder.scripts.client import relay_stream, transport, cli_writes
from skills.yonder.scripts.client.secret_files import ResourceUnavailable
from skills.yonder.scripts.client.cli_request import InvalidRequest
from skills.yonder.scripts.client.common import SEALED_PREFIX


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
            options = dict(ciphertext_sha256=sha256(body).hexdigest())
            if body == raw:
                cli_writes.spool_sealed(target, body[:65537], BytesIO(body[65537:]), options)
                self.assertEqual(target.getvalue(), raw)
            else:
                with self.assertRaises(InvalidRequest):
                    cli_writes.spool_sealed(target, body[:65537], BytesIO(body[65537:]), options)


class PrivateBodies(SerialClientCase):

    def boot(self):
        # Key creation is offline. Only start the listener once its RPC key exists.
        self.server_command('init', self.guild, '--grant', '1000')
        self.port = '1'  # Valid parser input for offline commands; no listener.

    def setUp(self):
        super().setUp()
        self.public = self.root / 'recipient.pub'
        self.fp = self.cli('A', 'keygen', self.public)['fingerprint']
        self.file = self.root / 'delivery.sealed'
        self.secret = '合成数据，保留换行。\n'.encode()

    def test_declared_sealed_input_never_sends_plaintext(self):
        raw = self.secret
        with patch('skills.yonder.scripts.client.client_rpc.request') as send, patch.object(cli.sys, 'stdin') as stdin:
            stdin.buffer = BytesIO(raw)
            status, result = cli.run(dict(home=self.root / 'A', port=int(self.port), action='submit', key='retry',
                                          attempt_id='6' * 16, ciphertext_sha256=digest(raw.decode())))
        self.assertEqual((status, result['error']), (400, 'invalid_ciphertext'))
        send.assert_not_called()

    def test_encrypted_rpc_and_no_plaintext_fallback(self):
        home = self.root / 'node'
        self.cli('node', 'node-keygen', self.root / 'A' / 'node.pub')
        self.start(self.guild, '--rpc-home', home)
        origin = f'http://127.0.0.1:{self.port}'
        self.assertEqual(self.http('/v1/me', data=b'{}')[0], 404)
        self.assertEqual(self.http('/')[0], 404)
        headers = {'Content-Type': 'application/octet-stream'}
        for extra, expected in (({'Origin': 'null'}, 403), ({'Content-Encoding': 'gzip'}, 400), ({'Content-Length': '1'}, 400)):
            status, _, body = self.http('/rpc/challenge', headers=headers | extra, data=b'')
            self.assertEqual(status, expected)
        self.cli('A', 'me', error='rpc_config')
        self.cli('B', '--url', origin, 'me', error='rpc_config')
        joined = self.cli('A', '--url', origin, 'join', 'A', self.guild / 'root.invite')
        self.assertEqual(self.cli('A', '--url', origin, 'me')['member_id'], joined['member_id'])
        args = ['--url', origin, 'post', 'synthetic', '--criteria', 'test', '--reward', '10',
                '--deposit', '2', '--retry', 'post']
        receipt = self.cli('A', *args)
        self.assertEqual(self.cli('A', *args), receipt)
        self.cli('A', *args[:3], 'changed', *args[4:], error='idempotency_conflict')
        offline = self.root / 'offline'
        self.cli('A', 'enroll-recovery', offline)
        self.cli('new', 'recover', offline)
        self.cli('A', 'me', error='unauthorized')
        self.assertEqual(self.cli('new', *args), receipt)
        (self.root / 'A' / 'node.pub').write_bytes(self.public.read_bytes())
        self.cli('A', '--url', origin, 'me', error='client_error')

    def test_transport_independent_frames(self):
        node = sealed.MLKEM768PrivateKey.generate()
        receiver = server_rpc.Receiver(node)
        challenge = receiver.challenge()
        request = ('submit', {'body': 'private delivery'}, 'private-request-id')
        proof = Member.generate().authorize(challenge.hex(), *request)
        args = (proof, *request)
        frame, key = rpc.pack(node.public_key(), challenge, *args)
        for text in (proof.encode(), b'private delivery', b'private-request-id'):
            self.assertNotIn(text, frame)
        self.assertEqual(receiver.receive(frame), (key, challenge, *args, None))
        with self.assertRaises(ValueError):
            receiver.receive(frame)
        with self.assertRaises(ValueError):
            receiver.receive(receiver.challenge() + frame[32:])
        with patch('yonder.rpc.time.monotonic', return_value=1):
            expired, _ = rpc.pack(node.public_key(), receiver.challenge(), *args)
        with patch('yonder.rpc.time.monotonic', return_value=61), self.assertRaises(ValueError):
            receiver.receive(expired)
        result = {'receipt': 'private receipt'}
        response = server_rpc.reply(key, challenge, 200, result)
        self.assertNotIn(b'private receipt', response)
        self.assertEqual(rpc.unpack(key, challenge, response), (200, result))
        with self.assertRaises(ValueError):
            rpc.unpack(key, receiver.challenge(), response)
        with self.assertRaises(ValueError):
            rpc.unpack(key, challenge, response[:-1])

    def start_encrypted_guild(self):
        for member in ('A', 'B'):
            (self.root / member).mkdir(mode=0o700, exist_ok=True)
            self.cli('node', 'node-keygen', self.root / member / 'node.pub')
        self.start(self.guild, '--rpc-home', self.root / 'node')

        def remote(member, *args, **kwargs):
            return self.cli(member, '--url', f'http://127.0.0.1:{self.port}', *args, **kwargs)

        remote('A', 'join', 'A', self.guild / 'root.invite')
        remote('A', 'invite', self.root / 'b.invite')
        remote('B', 'join', 'B', self.root / 'b.invite')
        return remote

    def test_relay_across_encrypted_connections(self):
        remote = self.start_encrypted_guild()
        peer = remote('B', 'me')['member_id']
        raw = self.secret * 25000
        self.file.write_bytes(raw)
        token = remote('A', 'relay', 'put', peer, '--file', self.file)['transfer']
        output = self.root / 'received'
        remote('B', 'relay', 'take', token, '--out', output)
        self.assertEqual(output.read_bytes(), raw)

    def test_encrypted_export_only_releases_authenticated_complete_bytes(self):
        remote = self.start_encrypted_guild()
        space = remote('A', 'create-space', 'private')['space_id']
        raw = b'\xef\xbb\xbf' + self.secret * 12000 + b'\r\n'
        draft = remote('A', 'write-draft', space, body=raw)['draft_id']
        args = ('--home', self.root / 'A', '--url', f'http://127.0.0.1:{self.port}', 'draft', draft, '--text')
        check = transport.require_memory

        def bounded(size):
            self.assertLess(size, 65536)
            check(size)

        with patch.object(transport, 'require_memory', bounded):
            self.assertEqual(self.client_command(*args).stdout, raw)
        stage = rpc.stage_original
        for corrupt in (lambda data: data[:-1], lambda data: data[:-1] + bytes([data[-1] ^ 1])):
            def broken(key, challenge, stream, size, file):
                stage(key, challenge, BytesIO(corrupt(stream.read(size))), size, file)

            with patch.object(rpc, 'stage_original', broken):
                result = self.client_command(*args)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(result.stdout)

    def test_encrypted_quotes_and_context_preserve_utf8(self):
        remote = self.start_encrypted_guild()
        peer = remote('B', 'me')['member_id']
        text = '\ufeff字🌏\r\n' + '\x01' * 70000 + '尾'
        original = remote('A', 'dm', peer, body=text.encode())
        room, mid = original['room_id'], original['message_id']
        reply = remote('B', 'send', room, '--reply-to', mid, body=b'answer')
        page = remote('A', 'messages', room, '--quotes', '--keyword', 'answer')
        self.assertEqual(page['quotes'][0]['body'], text)
        self.assertEqual(remote('B', 'message', mid, '--room-id', room)['body'], text)
        context = remote('A', 'context', room)['context']
        self.assertEqual(context['unread_ids'], [reply['message_id']])
        self.assertEqual([m['body'] for m in context['items']], [text, 'answer'])
        self.assertEqual(remote('A', 'inbox')['total_unread'], 1)

    def test_large_structured_metadata(self):
        remote = self.start_encrypted_guild()
        title = '星图e\u0301🌏' * 2000
        tags = [str(i) + '远方' * 400 for i in range(32)]
        args = [arg for tag in tags for arg in ('--tag', tag)]
        task = remote('A', 'post', title, '--criteria', 'text', '--reward', '50', '--deposit', '10', *args)
        view = remote('B', 'show', task['task_id'])
        self.assertEqual(view['title'], title)
        self.assertCountEqual(view['terms']['tags'], tags)

    def test_encrypted_terms_and_independent_child(self):
        remote = self.start_encrypted_guild()
        path = self.root / 'terms'
        text = '原文🌏\r\n' + '\x01' * 70000 + '终'
        path.write_bytes(text.encode())
        task = remote('A', 'post', 'job', '--criteria', 'main', '--offline-plan-file', path,
                      '--reward', '50', '--deposit', '10')['task_id']
        contract = remote('B', 'show', task)
        self.assertEqual(contract['terms']['communication']['offline_plan'], text)
        attempt = remote('B', 'take', task)['attempt_id']
        child = remote('B', 'post', 'child', '--parent-attempt-id', attempt, '--criteria-file', path,
                       '--reward', '10', '--deposit', '2')['task_id']
        offered = remote('A', 'show', child)
        self.assertEqual(offered['criteria'], text)
        self.assertNotIn('communication', offered['terms'])
        self.assertEqual(offered['parent_task_id'], task)
        receipt = remote('B', 'submit', attempt, '--retry', 'complete', body=text.encode())
        self.assertEqual(remote('B', 'submit', attempt, '--retry', 'complete', body=text.encode()), receipt)
        self.assertEqual(remote('A', 'show', task)['submission']['body'], text)

    def test_sealed_evidence_rejected_even_inside_encrypted_rpc(self):
        remote = self.start_encrypted_guild()
        task = remote('A', 'post', 'test', '--criteria', 'text', '--reward', '500',
                      '--deposit', '100', '--retry', 'post')['task_id']
        attempt = remote('B', 'take', task, '--version', '1', '--retry', 'take')['attempt_id']
        note = self.root / 'failure.sealed'
        self.cli('B', 'seal', 'abandon', attempt, self.public, note, '--fingerprint', self.fp, body=self.secret)
        ciphertext = note.read_bytes()
        for action, state in [('submit', 'working'), ('dispute', 'submitted')]:
            if action == 'dispute':
                # Deliberately unrelated fixture, not a plaintext retry.
                remote('B', 'submit', attempt, '--retry', 'fixture', body=b'public fixture')
            remote('B', action, attempt, '--retry', action, body=ciphertext, error='invalid_text')
            view = remote('A', 'show', task)
            self.assertEqual(view['state'], state)
            self.assertNotIn(ciphertext, encode(view))
            self.assertNotIn(self.secret, encode(view))
            self.assertNotIn('arbitration', view)

    def test_member_recovery_and_sealed_retry(self):
        remote = self.start_encrypted_guild()
        task = remote('A', 'post', 'test', '--criteria', 'text', '--reward', '500',
                      '--deposit', '100', '--retry', 'post')['task_id']
        attempt = remote('B', 'take', task, '--version', '1', '--retry', 'take')['attempt_id']
        a, b = self.root / 'A', self.root / 'B'
        note = b / 'failure.sealed'
        seal = ('seal', 'abandon', attempt, self.public)
        pin = ('--fingerprint', self.fp)
        self.secret = ('长篇密封 🌏\r\n' * 4500).encode()
        proof = self.cli('B', *seal, note, *pin, body=self.secret)
        abandon = ('abandon', attempt, '--retry', 'give-up')
        guard = ('--ciphertext-sha256', proof['ciphertext_sha256'])

        # Only the member file travels. No pin or decryption sidecar is available.
        members = {home: remote(home.name, 'me') for home in (a, b)}
        for home in members:
            backup = self.root / (home.name + '-login')
            backup.mkdir(mode=0o700)
            shutil.copy2(home / 'member.key', backup)
        retry_backup = self.root / 'B-retry'
        shutil.copy2(note, retry_backup)

        remote('B', *abandon, '--ciphertext-sha256', '', body=note.read_bytes(), error='invalid_ciphertext')
        # Treat the response as lost; only the test retains it for comparison.
        receipt = remote('B', *abandon, *guard, body=note.read_bytes())
        for home, member in members.items():
            shutil.rmtree(home)
            shutil.copytree(self.root / (home.name + '-login'), home)
            restored = self.cli(home.name, 'me')
            for field in ('node_id', 'guild_id', 'member_id', 'credential_id'):
                self.assertEqual(restored[field], member[field])

        view = encode(remote('A', 'failures', task))
        self.assertIn(retry_backup.read_bytes(), view)
        self.assertNotIn(self.secret, view)
        for who in ('B', 'node'):
            self.cli(who, 'open', 'abandon', attempt, body=view, error='crypto_error')
        self.assertFalse((a / 'mlkem768.key').exists())
        self.assertTrue(self.cli('A', 'verify-key', self.public, *pin, '--private')['private_checked'])
        opened = self.cli('A', 'open', 'abandon', attempt, body=view)
        self.assertEqual(self.cli('A', 'open', 'abandon', attempt, '--from-guild'), opened)
        self.assertEqual(opened, proof | {'body': self.secret.decode()})

        # Re-encrypting the same text changes the request, even for the same recipient.
        replacement = b / 'replacement.sealed'
        self.assertNotEqual(self.cli('B', *seal, replacement, *pin, body=self.secret), proof)
        remote('B', *abandon, *guard, body=replacement.read_bytes(), error='invalid_ciphertext')
        remote('B', *abandon, body=replacement.read_bytes(), error='idempotency_conflict')
        shutil.copy2(retry_backup, note)
        self.assertEqual(remote('B', *abandon, *guard, body=note.read_bytes()), receipt)
        remote('A', 'cancel', task, '--version', '2', '--retry', 'cancel')
        self.assertEqual(remote('B', *abandon, *guard, body=note.read_bytes()), receipt)
        for who, available in [('A', 1000), ('B', 1000)]:
            wallet = remote(who, 'wallet')
            self.assertEqual((wallet['available_g'], wallet['escrow_g']), (available, 0))
