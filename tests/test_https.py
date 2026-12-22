"""Direct HTTPS and encrypted RPC through a loopback relay with a temporary certificate."""

from datetime import datetime, timedelta, timezone
from contextlib import suppress
from http.server import BaseHTTPRequestHandler, HTTPServer
from ipaddress import ip_address
import json
import os
from select import select
import shutil
import socket
import ssl
import subprocess
import sys
from threading import Thread
from unittest.mock import patch

from tests.client import ClientCase
from tools.sync_skill import SCRIPTS
from yonder import rpc, transport


def tls_context(root):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, 'loopback test')])
    now = datetime.now(timezone.utc)
    san = x509.SubjectAlternativeName([x509.IPAddress(ip_address('127.0.0.1')), x509.DNSName('guild.invalid')])
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=1)).not_valid_after(now + timedelta(hours=1))
            .add_extension(san, critical=False).sign(key, hashes.SHA256()))
    pem = serialization.Encoding.PEM
    certfile, keyfile = root / 'relay.pem', root / 'relay.key'
    certfile.write_bytes(cert.public_bytes(pem))
    keyfile.write_bytes(key.private_bytes(pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(certfile, keyfile)
    return context, certfile


class Relay(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        if 'Proxy-Authorization' in self.headers:
            self.send_error(400)
            return
        body = self.rfile.read(int(self.headers['Content-Length']))
        self.server.requests.append((self.path, body))
        if self.server.fault == 'redirect':
            self.send_response(307)
            self.send_header('Location', '/v1/other')
            self.end_headers()
            return
        forwarded = {'Content-Type': self.headers['Content-Type']}
        if self.path.startswith('/v1/'):
            for key in ('Host', 'Origin', 'Authorization', 'Idempotency-Key'):
                if key in self.headers:
                    forwarded[key] = self.headers[key]
            forwarded['X-Forwarded-Proto'] = 'https'
        status, headers, reply = self.server.forward(self.path, headers=forwarded, data=body)
        if reply is None:  # Test hook: disconnect after the upstream accepted the operation.
            return
        length = len(reply)
        if self.path == '/v1/wait' and self.server.fault == 'drop_wait' and status == 200:
            self.server.fault = None
            return  # lose a completed poll before the client can advance its cursor
        if self.path == '/rpc' and status == 200:
            if self.server.fault == 'drop_once':
                self.server.fault = None
                return
            # The upstream has finished the transaction before we disturb the response.
            if self.server.fault == 'drop_second':
                self.server.fault = 'drop'
            elif self.server.fault == 'drop':
                return
            if self.server.fault == 'short':
                length += 1
            if self.server.fault == 'oversize':
                length = rpc.MAX_REPLY + 1
        self.send_response(status)
        self.send_header('Content-Type', headers['Content-Type'])
        self.send_header('Content-Length', str(length))
        self.end_headers()
        self.wfile.write(reply)


class Proxy(BaseHTTPRequestHandler):
    """Only this proxy maps the synthetic guild name to the loopback TLS relay."""

    def log_message(self, *args):
        pass

    def do_CONNECT(self):
        self.server.tunnels.append((self.path, self.headers.get('Proxy-Authorization'),
                                    self.headers.get('Authorization')))
        if self.server.reject:
            self.send_error(407, 'proxy-secret')
            return
        # TLS rejection can reset either end of the tunnel.
        with socket.create_connection(self.server.target, timeout=5) as relay, suppress(ConnectionError):
            self.send_response(200)
            self.end_headers()
            while True:
                readers, _, _ = select([self.connection, relay], [], [], 5)
                if not readers:
                    return
                for source in readers:
                    chunk = source.recv(65536)
                    if not chunk:
                        return
                    (relay if source is self.connection else self.connection).sendall(chunk)


class OriginChecks(ClientCase):
    def boot(self):
        self.port = '0'  # refuse bad destinations before reading an invitation or creating a home

    def test_proxy_selection_without_dns(self):
        def proxy(host):
            return transport._https_proxy(transport.parse_origin('https://' + host))

        with patch.dict(os.environ, clear=True):
            self.assertIsNone(proxy('guild.invalid'))
            os.environ.update(HTTPS_PROXY='http://upper', NO_PROXY='.guild.invalid,other.invalid:8443')
            for host in ('localhost', 'LOCALHOST.', '127.0.0.2', '[::1]', 'a.guild.invalid', 'other.invalid:8443'):
                self.assertIsNone(proxy(host), host)
            self.assertEqual(proxy('other.invalid'), 'http://upper')
            os.environ.update(https_proxy='http://lower', no_proxy='other.invalid:443')
            self.assertIsNone(proxy('other.invalid'))
            self.assertEqual(proxy('guild.invalid'), 'http://lower')
            os.environ['no_proxy'] = '*'
            self.assertIsNone(proxy('guild.invalid'))

    def test_reject_unsafe_origins(self):
        for url in ('https://user:pass@example.org', 'https://example.org/path', 'https://example.org?x',
                    'https://example.org#x', 'https://bad\nhost', 'https://example.org:0',
                    'https://example.org:65536', 'https://[::1', 'https://', 'ftp://example.org'):
            with self.subTest(url=url):
                self.cli('A', '--url', url, 'join', error='invalid_url')
        self.cli('A', '--url', 'http://example.org', 'join', error='rpc_config')
        self.assertFalse((self.root / 'A').exists())


class HTTPSCase(ClientCase):
    def start_relay(self):
        context, self.cert = tls_context(self.root)
        relay = self.relay = HTTPServer(('127.0.0.1', 0), Relay)
        self.addCleanup(relay.server_close)
        relay.socket = context.wrap_socket(relay.socket, server_side=True)
        relay.forward, relay.requests, relay.fault = self.http, [], None
        thread = Thread(target=relay.serve_forever, args=(0.05,))
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(relay.shutdown)
        self.origin = f'https://127.0.0.1:{relay.server_port}'

    def start_proxy(self):
        self.origin = 'https://guild.invalid:8443'
        proxy = HTTPServer(('127.0.0.1', 0), Proxy)
        self.addCleanup(proxy.server_close)
        proxy.target, proxy.tunnels, proxy.reject = self.relay.server_address, [], False
        thread = Thread(target=proxy.serve_forever, args=(0.05,))
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(proxy.shutdown)
        env = self.enterContext(patch.dict(os.environ, SSL_CERT_FILE=str(self.cert), YONDER_AUTO_INSTALL='0'))
        for name in ('https_proxy', 'no_proxy', 'NO_PROXY'):
            env.pop(name, None)
        env['HTTPS_PROXY'] = f'http://user:p%40ss@127.0.0.1:{proxy.server_port}'
        return proxy

    def remote(self, *args, **kwargs):
        with patch.dict(os.environ, SSL_CERT_FILE=str(self.cert)):
            return self.cli('A', '--url', self.origin, *args, **kwargs)


class DirectHTTPS(HTTPSCase):
    def boot(self):
        self.server_command('init', self.guild, '--grant', '1000')
        self.start(self.guild, '--https-proxy', '127.0.0.1')
        self.start_relay()

    def test_skill_me_through_connect(self):
        proxy = self.start_proxy()
        member = self.remote('join', 'A', self.guild / 'root.invite')
        proxy.tunnels.clear()
        cmd = [sys.executable, '-I', '-B', SCRIPTS / 'run.py', '--home', self.root / 'A',
               '--url', self.origin, '--full', 'me']
        result = subprocess.run(cmd, capture_output=True, timeout=10)
        self.assertEqual(self.client_reply(result, None)['member_id'], member['member_id'])
        self.assertEqual(proxy.tunnels, [('guild.invalid:8443', 'Basic dXNlcjpwQHNz', None)] * 2)

        proxy.reject = True
        result = subprocess.run(cmd, capture_output=True, timeout=10)
        self.client_reply(result, 'client_error')
        self.assertEqual(json.loads(result.stderr)['connection'], 'proxy')
        key = (self.root / 'A/member.key').read_bytes().strip()
        for secret in (b'proxy-secret', b'p%40ss', b'p@ss', b'dXNlcjpwQHNz', key):
            self.assertNotIn(secret, result.stderr)

    def test_loopback_failure_is_direct_even_with_proxy(self):
        proxy = self.start_proxy()
        with socket.socket() as unused:
            unused.bind(('127.0.0.1', 0))
            origin = f'https://127.0.0.1:{unused.getsockname()[1]}'
            result = subprocess.run([sys.executable, '-m', 'yonder', '--home', self.root / 'A', '--url',
                                     origin, 'join', 'A', self.guild / 'root.invite'], capture_output=True, timeout=10)
        self.client_reply(result, 'client_error')
        self.assertEqual(json.loads(result.stderr)['connection'], 'direct')
        self.assertEqual(proxy.tunnels, [])

    def test_tunnel_verifies_guild_not_proxy_certificate(self):
        self.start_proxy()
        # The trusted certificate covers the proxy IP but not this target.
        result = subprocess.run([sys.executable, '-m', 'yonder', '--home', self.root / 'A', '--url',
                                 'https://wrong.invalid', 'join', 'A', self.guild / 'root.invite'],
                                capture_output=True, timeout=10)
        self.client_reply(result, 'client_error')
        self.assertEqual(json.loads(result.stderr)['connection'], 'tls')
        self.assertEqual(self.relay.requests, [])

    def test_web_origin_without_pin(self):
        self.origin += '/'
        join = ('join', 'A', self.guild / 'root.invite')
        self.cli('A', '--url', self.origin, *join, error='client_error')
        self.assertEqual(self.relay.requests, [])
        member = self.remote(*join)
        self.assertEqual(self.remote('lobby')['member_id'], member['member_id'])
        portable = self.root / 'portable.key'
        shutil.copy2(self.root / 'A' / 'member.key', portable)
        with patch.dict(os.environ, SSL_CERT_FILE=str(self.cert)):
            self.assertEqual(self.cli('empty', '--key', portable, 'me')['member_id'], member['member_id'])
            self.cli('empty', '--key', portable, '--url', 'https://example.invalid', 'me', error='invalid_url')
        post = ('post', 'test', '--criteria', '合成内容', '--reward', '75', '--deposit', '2', '--key', 'once')
        self.assertEqual(self.remote(*post), self.remote(*post))
        self.remote(post[0], 'changed', *post[2:], error='idempotency_conflict')
        self.assertEqual(self.remote('wallet')['available_g'], 925)
        self.assertTrue(all(path.startswith('/v1/') for path, _ in self.relay.requests))
        self.relay.fault = 'redirect'
        count = len(self.relay.requests)
        self.remote('me', error='client_error')
        self.assertEqual(len(self.relay.requests), count + 1)

    def test_broken_pin_never_uses_web_api(self):
        self.remote('join', 'A', self.guild / 'root.invite')
        self.relay.requests.clear()
        pin = self.root / 'A' / 'node.pub'
        pin.write_bytes(b'invalid')
        self.remote('me', error='client_error')
        self.assertEqual(self.relay.requests, [])


class EncryptedHTTPS(HTTPSCase):
    def boot(self):
        self.server_command('init', self.guild, '--grant', '1000')
        self.node = self.root / 'node'
        self.pin = self.root / 'A' / 'node.pub'
        self.pin.parent.mkdir(mode=0o700)
        self.port = '0'  # offline keygen
        self.cli('node', 'node-keygen', self.pin)
        self.start(self.guild, '--rpc-home', self.node)
        self.start_relay()

    def test_encrypted_me_through_connect(self):
        proxy = self.start_proxy()
        os.environ['https_proxy'] = os.environ.pop('HTTPS_PROXY')
        member = self.remote('join', 'A', self.guild / 'root.invite')
        self.assertEqual(self.remote('me')['member_id'], member['member_id'])
        self.assertEqual([path for path, _ in self.relay.requests], ['/rpc/challenge', '/rpc'] * 2)
        self.assertEqual(len(proxy.tunnels), 4)

    def test_dropped_encrypted_read_uses_new_challenge_on_same_route(self):
        member = self.remote('join', 'A', self.guild / 'root.invite')
        self.relay.requests.clear()
        self.relay.fault = 'drop_once'
        self.assertEqual(self.remote('me')['member_id'], member['member_id'])
        self.assertEqual([path for path, _ in self.relay.requests], ['/rpc/challenge', '/rpc'] * 2)
        self.assertNotEqual(self.relay.requests[1][1][:32], self.relay.requests[3][1][:32])

    def test_lost_receipt_and_rotation(self):
        join = ('join', 'A', self.guild / 'root.invite')
        self.cli('A', '--url', self.origin, *join, error='client_error')
        self.assertEqual(self.relay.requests, [])  # reject untrusted TLS before POST
        member = self.remote(*join)
        post = ('post', 'test', '--criteria', 'synthetic criteria', '--reward', '75',
                '--deposit', '2', '--key', 'post-once')
        self.relay.fault = 'drop'
        self.remote(*post, error='client_error')
        self.relay.fault = None
        first = self.relay.requests[-1][1]
        self.assertNotIn(b'synthetic criteria', first)
        self.assertEqual(self.remote('wallet')['available_g'], 925)

        self.stop()
        replacement = self.root / 'replacement.pub'
        fp = self.cli('replacement', 'node-keygen', replacement)['fingerprint']
        restored = self.root / 'restored'
        restored.mkdir(mode=0o700)
        shutil.copy(self.root / 'replacement' / 'mlkem768.key', restored)
        verify = ('verify-key', replacement, '--fingerprint', fp)
        self.cli('restored', *verify, '--private')
        self.start(self.guild, '--rpc-home', restored, '--resume-timers')
        self.remote('me', error='client_error')  # trusted TLS is not a substitute for the node pin
        self.remote(*post, error='client_error')  # cannot recover even a committed receipt with the old pin
        self.assertNotIn(b'synthetic criteria', self.relay.requests[-1][1])
        self.cli('A', *verify)
        self.cli('A', 'pin-node', replacement, '--fingerprint', fp)
        replacement.replace(self.pin)
        self.assertEqual(self.remote('me')['member_id'], member['member_id'])
        receipt = self.remote(*post)
        self.assertNotEqual(first[:32], self.relay.requests[-1][1][:32])
        self.assertEqual(self.remote(*post), receipt)
        self.remote(post[0], 'changed', *post[2:], error='idempotency_conflict')
        self.assertEqual(self.remote('wallet')['available_g'], 925)
        self.assertEqual([t['task_id'] for t in self.remote('postings')['items']], [receipt['task_id']])
        paths = [path for path, _ in self.relay.requests]
        self.assertEqual(paths, ['/rpc/challenge', '/rpc'] * (len(paths) // 2))

    def test_lost_member_rotation_reply(self):
        self.remote('join', 'A', self.guild / 'root.invite')
        me = self.remote('me')
        old = me['credential_id']
        current = self.pin.parent / 'member.key'
        state = self.root / 'separate state'
        options = ('--home', state, '--key', current)
        short = self.remote(*options, '--brief', 'me')['member_id']
        args = (*options, 'rotate', '--credential-id', old)
        pending = self.pin.parent / f'member.{old}.next'
        original = current.read_bytes()
        self.relay.fault = 'drop_second'  # allow preflight me, discard the committed rotation
        self.remote(*args, error='client_error')
        self.relay.fault = None
        self.assertEqual(current.read_bytes(), original)
        candidate = pending.read_bytes()
        self.assertNotEqual(candidate, original)
        self.remote('me', error='unauthorized')
        self.stop()
        self.start(self.guild, '--rpc-home', self.node)
        receipt = self.remote(*args)
        self.assertEqual(current.read_bytes(), candidate)
        self.assertFalse(pending.exists())
        self.assertEqual(self.remote(*args), receipt)
        self.assertEqual(self.remote('me'), me | {'credential_id': receipt['credential_id']})
        self.assertEqual(self.remote(*options, 'resolve', short)['ids'], [me['member_id']])
        self.assertFalse(list(state.glob('*.next')))
        for _, frame in self.relay.requests:
            self.assertNotIn(candidate.strip(), frame)
            self.assertNotIn(original.strip(), frame)

    def test_declared_reply_length_must_match(self):
        self.remote('join', 'A', self.guild / 'root.invite')
        for fault in ('short', 'oversize'):
            with self.subTest(fault=fault):
                self.relay.fault = fault
                self.remote('me', error='client_error')
        self.relay.fault = None
        self.assertEqual(self.remote('me')['name'], 'A')
