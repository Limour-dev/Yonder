"""Signed RPC frames and private bodies. Never connect to a remote host."""

from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPMessage
from io import BytesIO
import os
from pathlib import Path
import shutil
import unittest
from unittest.mock import patch

from tests.client import ClientCase
from yonder import __main__ as cli, rpc, sealed
from yonder.common import MAX_BODY, SEALED_PREFIX, digest, encode
from yonder.transport import read_rpc_body
from yonder.identity import Member


class Transport(unittest.TestCase):

    def test_bad_sealed_input_never_reaches_transport(self):
        for action in ('submit', 'abandon', 'dispute'):
            for body in ('private text', SEALED_PREFIX + 'AA==', SEALED_PREFIX + '!' * 1500):
                with (self.subTest(action=action, body=body[:16]), patch('yonder.client_rpc.request') as send,
                      patch.object(cli.sys, 'stdin') as stdin):
                    stdin.buffer = BytesIO(body.encode())
                    status, result = cli.run(dict(home=Path('unused'), port=8787, action=action, key='retry',
                                                 attempt_id='6' * 16, ciphertext_sha256=digest(body)))
                    self.assertEqual((status, result['error']), (400, 'invalid_ciphertext'))
                    send.assert_not_called()

    def test_binary_envelope(self):
        mime = 'application/octet-stream'
        for length, extra in [('4', []), ('+3', []), ('3', [('Content-Length', '3')]),
                              ('3', [('Content-Type', mime)]), ('3', [('Transfer-Encoding', 'chunked')]),
                              ('3', [('Content-Encoding', 'gzip')])]:
            headers = HTTPMessage()
            for name, value in [('Content-Type', mime), ('Content-Length', length), *extra]:
                headers[name] = value
            with self.subTest(headers=headers.items()), self.assertRaises(ValueError):
                read_rpc_body(headers, BytesIO(b'xyzw'), 3)


class Frames(unittest.TestCase):
    def setUp(self):
        node = sealed.MLKEM768PrivateKey.generate()
        self.public = node.public_key()
        self.receiver = rpc.Receiver(node)
        self.member = Member.generate()

    def pack(self, challenge, action='me', data=None, key=''):
        data = {} if data is None else data
        proof = self.member.authorize(challenge.hex(), action, data, key)
        return rpc.pack(self.public, challenge, proof, action, data, key)

    def test_pool_capacity_expiry_and_out_of_order_consumption(self):
        with patch('yonder.rpc.MAX_CHALLENGES', 2), patch('yonder.rpc.time.monotonic', return_value=1) as clock:
            first = self.receiver.challenge()
            second = self.receiver.challenge()
            self.assertIsNone(self.receiver.challenge())
            for challenge in (second, first):
                frame, _ = self.pack(challenge)
                self.assertEqual(self.receiver.receive(frame)[1], challenge)
            self.assertIsNotNone(self.receiver.challenge())
            self.assertIsNotNone(self.receiver.challenge())
            clock.return_value += rpc.CHALLENGE_TTL
            self.assertIsNotNone(self.receiver.challenge())
            self.assertEqual(len(self.receiver.pending), 1)

    def test_concurrent_replay_only_one_consumer(self):
        frame, _ = self.pack(self.receiver.challenge())

        def consume(frame):
            try:
                self.receiver.receive(frame)
            except ValueError:
                return False
            return True

        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual(sum(pool.map(consume, [frame] * 8)), 1)

    def test_body_and_reply_limits_include_encoding_overhead(self):
        challenge = self.receiver.challenge()
        data = {'body': 'x' * (MAX_BODY - len(encode({'body': ''})))}
        frame, key = self.pack(challenge, 'submit', data, 'id')
        self.assertEqual(self.receiver.receive(frame)[4], data)
        data['body'] += 'x'
        with self.assertRaises(ValueError):
            self.pack(self.receiver.challenge(), 'submit', data, 'id')
        with self.assertRaises(ValueError):
            self.receiver.receive(b'x' * (rpc.MAX_FRAME + 1))

        result = {'body': 'x' * (rpc.MAX_REPLY - 28 - len(encode([200, {'body': ''}])))}
        reply = rpc.reply(key, challenge, 200, result)
        self.assertEqual(len(reply), rpc.MAX_REPLY)
        self.assertEqual(rpc.unpack(key, challenge, reply), (200, result))
        result['body'] += 'x'
        reply = rpc.reply(key, challenge, 200, result)
        status, error = rpc.unpack(key, challenge, reply)
        self.assertEqual((status, error['error']), (500, 'reply_too_large'))


class PrivateBodies(ClientCase):
    def setUp(self):
        super().setUp()
        self.public = self.root / 'recipient.pub'
        self.fp = self.cli('A', 'keygen', self.public)['fingerprint']
        self.file = self.root / 'delivery.sealed'
        self.secret = '合成数据，保留换行。\n'.encode()

    def test_encrypted_rpc_and_no_plaintext_fallback(self):
        home = self.root / 'node'
        self.cli('node', 'node-keygen', self.root / 'A' / 'node.pub')
        self.stop()
        self.start(self.guild, '--rpc-home', home)
        origin = f'http://127.0.0.1:{self.port}'
        self.assertEqual(self.http('/v1/me', data=b'{}')[0], 400)
        self.assertEqual(self.http('/')[0], 403)
        headers = {'Content-Type': 'application/octet-stream'}
        for extra in ({'Origin': 'null'}, {'Content-Encoding': 'gzip'}, {'Content-Length': '1'}):
            status, _, body = self.http('/rpc/challenge', headers=headers | extra, data=b'')
            self.assertEqual((status, body), (400, b''))
        self.cli('A', 'me', error='rpc_config')
        self.cli('B', '--url', origin, 'me', error='rpc_config')
        joined = self.cli('A', '--url', origin, 'join', 'A', self.guild / 'root.invite')
        self.assertEqual(self.cli('A', '--url', origin, 'me')['member_id'], joined['member_id'])
        args = ['--url', origin, 'post', 'synthetic', '--criteria', 'test', '--reward', '10',
                '--deposit', '2', '--key', 'post']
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
        receiver = rpc.Receiver(node)
        challenge = receiver.challenge()
        request = ('submit', {'body': 'private delivery'}, 'private-request-id')
        proof = Member.generate().authorize(challenge.hex(), *request)
        args = (proof, *request)
        frame, key = rpc.pack(node.public_key(), challenge, *args)
        for text in (proof.encode(), b'private delivery', b'private-request-id'):
            self.assertNotIn(text, frame)
        self.assertEqual(receiver.receive(frame), (key, challenge, *args))
        with self.assertRaises(ValueError):
            receiver.receive(frame)
        with self.assertRaises(ValueError):
            receiver.receive(receiver.challenge() + frame[32:])
        with patch('yonder.rpc.time.monotonic', return_value=1):
            expired, _ = rpc.pack(node.public_key(), receiver.challenge(), *args)
        with patch('yonder.rpc.time.monotonic', return_value=61), self.assertRaises(ValueError):
            receiver.receive(expired)
        result = {'receipt': 'private receipt'}
        response = rpc.reply(key, challenge, 200, result)
        self.assertNotIn(b'private receipt', response)
        self.assertEqual(rpc.unpack(key, challenge, response), (200, result))
        with self.assertRaises(ValueError):
            rpc.unpack(key, receiver.challenge(), response)
        with self.assertRaises(ValueError):
            rpc.unpack(key, challenge, response[:-1])

    def start_encrypted_guild(self):
        self.stop()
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

    def test_quoted_page_and_live_context_larger_than_one_encrypted_reply(self):
        remote = self.start_encrypted_guild()
        peer = remote('B', 'me')['member_id']
        text = '字🌏\r\n' * 5500
        originals = [remote('A', 'dm', peer, body=f'{i}:{text}'.encode()) for i in range(20)]
        room = originals[0]['room_id']
        replies = [remote('B', 'send', room, '--reply-to', item['message_id'],
                          body=f'{text}answer:{i}'.encode()) for i, item in enumerate(originals)]
        page = remote('A', 'messages', room, '--quotes', '--keyword', 'answer')
        self.assertGreater(len(encode(page)), rpc.MAX_REPLY)
        self.assertEqual([item['body'] for item in page['quotes']], [f'{i}:{text}' for i in range(20)])
        self.assertEqual([item['body'] for item in page['items']], [f'{text}answer:{i}' for i in reversed(range(20))])
        self.assertEqual({item['match_offset'] for item in page['items']}, {len(text)})
        context = remote('A', 'live', 'wait', room, '--timeout', '0', '--context')['context']
        self.assertEqual(context['unread_ids'], [item['message_id'] for item in replies])
        self.assertEqual(context['items'], remote('A', 'context', room)['context']['items'])
        self.assertEqual([item['body'] for item in context['items']],
                         [item['body'] for item in page['quotes'] + page['items'][::-1]])
        self.assertEqual(remote('A', 'inbox')['total_unread'], 20)

    def test_sealed_evidence_rejected_even_inside_encrypted_rpc(self):
        remote = self.start_encrypted_guild()
        task = remote('A', 'post', 'test', '--criteria', 'text', '--reward', '500',
                      '--deposit', '100', '--key', 'post')['task_id']
        attempt = remote('B', 'take', task, '--version', '1', '--key', 'take')['attempt_id']
        for purpose, state in [('submit', 'working'), ('dispute', 'submitted')]:
            if purpose == 'dispute':
                # Deliberately unrelated fixture, not a plaintext retry.
                remote('B', 'submit', attempt, '--key', 'fixture', body=b'public fixture')
            output = self.root / purpose
            proof = self.cli('B', 'seal', purpose, attempt, self.public, output, '--fingerprint', self.fp, body=self.secret)
            ciphertext = output.read_bytes()
            self.assertNotIn(self.secret, ciphertext)
            # Local reading of already-held evidence does not require online disclosure.
            field = 'submission' if purpose == 'submit' else 'dispute'
            archive = encode({'attempt_id': attempt, field: {'body': ciphertext.decode()}})
            opened = self.cli('A', 'open', purpose, attempt, body=archive)
            self.assertEqual(opened, proof | {'body': self.secret.decode()})
            remote('B', purpose, attempt, '--key', purpose, body=ciphertext, error='invalid_text')
            view = remote('A', 'show', task)
            self.assertEqual(view['state'], state)
            self.assertNotIn(ciphertext, encode(view))
            self.assertNotIn(self.secret, encode(view))
            self.assertNotIn('arbitration', view)

    def test_member_recovery_and_sealed_retry(self):
        remote = self.start_encrypted_guild()
        task = remote('A', 'post', 'test', '--criteria', 'text', '--reward', '500',
                      '--deposit', '100', '--key', 'post')['task_id']
        attempt = remote('B', 'take', task, '--version', '1', '--key', 'take')['attempt_id']
        a, b = self.root / 'A', self.root / 'B'
        note = b / 'failure.sealed'
        seal = ('seal', 'abandon', attempt, self.public)
        pin = ('--fingerprint', self.fp)
        proof = self.cli('B', *seal, note, *pin, body=self.secret)
        abandon = ('abandon', attempt, '--key', 'give-up')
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
        self.assertEqual(opened, proof | {'body': self.secret.decode()})

        # Re-encrypting the same text changes the request, even for the same recipient.
        replacement = b / 'replacement.sealed'
        self.assertNotEqual(self.cli('B', *seal, replacement, *pin, body=self.secret), proof)
        remote('B', *abandon, *guard, body=replacement.read_bytes(), error='invalid_ciphertext')
        remote('B', *abandon, body=replacement.read_bytes(), error='idempotency_conflict')
        shutil.copy2(retry_backup, note)
        self.assertEqual(remote('B', *abandon, *guard, body=note.read_bytes()), receipt)
        remote('A', 'cancel', task, '--version', '2', '--key', 'cancel')
        self.assertEqual(remote('B', *abandon, *guard, body=note.read_bytes()), receipt)
        for who, available in [('A', 1000), ('B', 1000)]:
            wallet = remote(who, 'wallet')
            self.assertEqual((wallet['available_g'], wallet['escrow_g']), (available, 0))

    def test_wrong_context_key_or_corrupt_ciphertext(self):
        attempt = '6' * 16
        self.cli('B', 'keygen', self.root / 'wrong.pub')
        self.cli('B', 'seal', 'submit', attempt, self.public, self.file,
                 '--fingerprint', self.fp, body=self.secret)
        body = self.file.read_text()
        view = {'attempt_id': attempt, 'submission': {'body': body}}
        self.cli('B', 'open', 'submit', attempt, body=encode(view), error='crypto_error')
        self.cli('A', 'open', 'submit', '7' * 16, body=encode(view | {'attempt_id': '7' * 16}),
                 error='crypto_error')
        self.cli('A', 'open', 'dispute', attempt, body=encode(view | {'dispute': view['submission']}),
                 error='crypto_error')
        for bad in ('plain', SEALED_PREFIX + 'AA==', body[:-4],
                    body[:-8] + ('A' if body[-8] != 'A' else 'B') + body[-7:]):
            view['submission']['body'] = bad
            self.cli('A', 'open', 'submit', attempt, body=encode(view), error='crypto_error')

    def test_offline_verification_never_creates_keys(self):
        args = ('verify-key', self.public, '--fingerprint', self.fp)
        self.assertEqual(self.cli('B', *args), {'fingerprint': self.fp, 'private_checked': False})
        self.cli('B', *args, '--private', error='crypto_error')
        self.assertFalse((self.root / 'B').exists())
        self.cli('B', 'keygen', self.root / 'wrong.pub')
        self.cli('B', *args, '--private', error='crypto_error')
        self.cli('A', *args[:-1], '0' * 64, error='crypto_error')
        self.assertEqual(self.cli('A', *args, '--private'), {'fingerprint': self.fp, 'private_checked': True})

    def test_files_limits_and_recipient_pinning(self):
        key = self.root / 'A' / 'member.key'
        self.assertEqual(self.cli('A', 'keygen', self.root / 'copy.pub')['fingerprint'], self.fp)
        self.cli('A', 'keygen', self.public, error='crypto_error')
        if os.name == 'posix':
            self.assertEqual(key.stat().st_mode & 0o777, 0o600)
            key.chmod(0o644)
            self.cli('A', 'keygen', self.root / 'unsafe.pub', error='crypto_error')
        args = ['seal', 'submit', '6' * 16, self.public, self.file, '--fingerprint']
        self.cli('B', *args, '0' * 64, body=self.secret, error='crypto_error')
        for invalid in (b' ', b'\xff', b'a\x00', b'x' * 5001):
            self.cli('B', *args, self.fp, body=invalid, error='crypto_error')
        self.assertFalse(self.file.exists())
        self.cli('B', *args, self.fp, body=b'x' * 5000)
        original = self.file.read_bytes()
        self.assertLessEqual(len(original), 8192)
        self.cli('B', *args, self.fp, body=self.secret, error='crypto_error')
        self.assertEqual(self.file.read_bytes(), original)
