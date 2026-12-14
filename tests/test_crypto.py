"""Only the optional E2EE clients need cryptography. Never connect to a remote host."""

import json
import os
import subprocess
import sys
import unittest

from tests.test_cli import ClientCase
from yonder.common import encode

try:
    from yonder import sealed
except ImportError:
    sealed = None


class Transport(unittest.TestCase):

    def test_missing_dependency_does_not_submit(self):
        result = subprocess.run([sys.executable, '-S', '-m', 'yonder', 'seal', 'submit', 'a' * 32,
                                 'missing.pub', 'unused', '--fingerprint', '0' * 64],
                                input=b'private', capture_output=True, timeout=10)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stderr)['error'], 'crypto_unavailable')
        self.assertNotIn(b'private', result.stderr + result.stdout)


@unittest.skipUnless(sealed, 'install requirements-e2ee.txt for HPKE tests')
class PrivateBodies(ClientCase):
    @classmethod
    def setUpClass(cls):
        other = os.getenv('YONDER_TEST_PYTHON')
        if other and subprocess.run([other, '-c', 'import yonder.sealed'], capture_output=True,
                                    timeout=10).returncode:
            raise unittest.SkipTest('install requirements-e2ee.txt in the second interpreter too')

    def setUp(self):
        super().setUp()
        self.public = self.root / 'recipient.pub'
        self.fp = self.cli('A', 'keygen', self.public)['fingerprint']
        self.file = self.root / 'delivery.sealed'
        self.secret = '合成数据，保留换行。\n'.encode()

    def test_encrypted_rpc_and_no_plaintext_fallback(self):
        home = self.root / 'node'
        self.cli('node', 'keygen', self.root / 'A' / 'node.pub')
        self.stop()
        self.start(self.guild, '--rpc-home', home)
        origin = f'http://127.0.0.1:{self.port}'
        self.assertEqual(self.http('/v1/me', data=b'{}')[0], 400)
        self.assertEqual(self.http('/')[0], 403)
        self.cli('A', 'me', error='rpc_config')
        self.cli('B', '--url', origin, 'me', error='rpc_config')
        joined = self.cli('A', '--url', origin, 'join', 'A', self.guild / 'root.invite')
        self.assertEqual(self.cli('A', '--url', origin, 'me')['member_id'], joined['member_id'])
        args = ['--url', origin, 'post', 'synthetic', '--criteria', 'test', '--reward', '10',
                '--deposit', '2', '--key', 'post']
        receipt = self.cli('A', *args)
        self.assertEqual(self.cli('A', *args), receipt)
        self.cli('A', *args[:3], 'changed', *args[4:], error='idempotency_conflict')
        (self.root / 'A' / 'node.pub').write_bytes(self.public.read_bytes())
        self.cli('A', '--url', origin, 'me', error='client_error')

    def test_transport_independent_frames(self):
        from yonder import rpc
        from unittest.mock import patch
        node = sealed.recipient(self.root / 'A')
        receiver = rpc.Receiver(node)
        challenge = receiver.challenge()
        args = ('sensitive-token', 'submit', {'body': 'private delivery'}, 'private-request-id')
        frame, key = rpc.pack(node.public_key(), challenge, *args)
        for text in (b'sensitive-token', b'private delivery', b'private-request-id'):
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

    def test_private_http_bodies_and_replay(self):
        self.stop()
        for member in ('A', 'B'):
            (self.root / member).mkdir(exist_ok=True)
            self.cli('node', 'keygen', self.root / member / 'node.pub')
        self.start(self.guild, '--rpc-home', self.root / 'node')

        def remote(member, *args, **kwargs):
            return self.cli(member, '--url', f'http://127.0.0.1:{self.port}', *args, **kwargs)

        remote('A', 'join', 'A', self.guild / 'root.invite')
        remote('A', 'invite', self.root / 'b.invite')
        remote('B', 'join', 'B', self.root / 'b.invite')
        options = ['--duration-seconds', '600', '--allow-abandon', '--allow-dispute']
        task = remote('A', 'post', 'test', '--criteria', 'text', '--reward', '500',
                      '--deposit', '100', *options, '--key', 'post')['task_id']
        for purpose in ('abandon', 'submit', 'dispute'):
            if purpose != 'dispute':
                version = remote('B', 'show', task)['version']
                attempt = remote('B', 'take', task, '--version', str(version), *options,
                                 '--key', f'take-{version}')['attempt_id']
            output = self.root / purpose
            receipt = self.cli('B', 'seal', purpose, attempt, self.public, output,
                               '--fingerprint', self.fp, body=self.secret)
            ciphertext = output.read_bytes()
            self.assertNotIn(self.secret, ciphertext)
            args = [purpose, attempt, '--key', purpose]
            first = remote('B', *args, body=ciphertext)
            self.assertEqual(first, remote('B', *args, body=ciphertext))
            view = remote('A', 'failures' if purpose == 'abandon' else 'show', task)
            self.assertIn(ciphertext, encode(view))
            self.assertNotIn(self.secret, encode(view))
            opened = self.cli('A', 'open', purpose, attempt, body=encode(view))
            self.assertEqual(opened, receipt | {'body': self.secret.decode()})

    def test_wrong_context_key_or_corrupt_ciphertext(self):
        attempt = 'a' * 32
        self.cli('B', 'keygen', self.root / 'wrong.pub')
        self.cli('B', 'seal', 'submit', attempt, self.public, self.file,
                 '--fingerprint', self.fp, body=self.secret)
        body = self.file.read_text()
        view = {'attempt_id': attempt, 'submission': {'body': body}}
        self.cli('B', 'open', 'submit', attempt, body=encode(view), error='crypto_error')
        self.cli('A', 'open', 'submit', 'b' * 32, body=encode(view | {'attempt_id': 'b' * 32}),
                 error='crypto_error')
        self.cli('A', 'open', 'dispute', attempt, body=encode(view | {'dispute': view['submission']}),
                 error='crypto_error')
        for bad in ('plain', sealed.PREFIX + 'AA==', body[:-4],
                    body[:-8] + ('A' if body[-8] != 'A' else 'B') + body[-7:]):
            view['submission']['body'] = bad
            self.cli('A', 'open', 'submit', attempt, body=encode(view), error='crypto_error')

    def test_files_limits_and_recipient_pinning(self):
        key = self.root / 'A' / 'mlkem768.key'
        self.assertEqual(self.cli('A', 'keygen', self.root / 'copy.pub')['fingerprint'], self.fp)
        self.cli('A', 'keygen', self.public, error='crypto_error')
        if os.name == 'posix':
            self.assertEqual(key.stat().st_mode & 0o777, 0o600)
            key.chmod(0o644)
            self.cli('A', 'keygen', self.root / 'unsafe.pub', error='crypto_error')
        args = ['seal', 'submit', 'a' * 32, self.public, self.file, '--fingerprint']
        self.cli('B', *args, '0' * 64, body=self.secret, error='crypto_error')
        for invalid in (b' ', b'\xff', b'a\x00', b'x' * 5001):
            self.cli('B', *args, self.fp, body=invalid, error='crypto_error')
        self.assertFalse(self.file.exists())
        self.cli('B', *args, self.fp, body=b'x' * 5000)
        original = self.file.read_bytes()
        self.assertLessEqual(len(original), 8192)
        self.cli('B', *args, self.fp, body=self.secret, error='crypto_error')
        self.assertEqual(self.file.read_bytes(), original)
