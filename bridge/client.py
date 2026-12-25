"""A dedicated signing identity bound to one JSON API origin. No redirects."""
from base64 import b64encode
from http.client import HTTPConnection, HTTPSConnection
import json
import os
from secrets import token_hex
from urllib.parse import urlsplit

from cryptography.hazmat.primitives.asymmetric.mldsa import MLDSA65PrivateKey

from .api import DOMAIN, PATHS, SCHEME, WAIT_SECONDS


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()


def origin_url(origin):
    url = urlsplit(origin)
    if (not url.hostname or url.username is not None or url.path or url.query or url.fragment or
            (url.scheme != 'https' and not (url.scheme == 'http' and url.hostname in ('127.0.0.1', 'localhost')))):
        raise ValueError('use an HTTPS origin or HTTP loopback, without a path')
    return url


class Rejected(Exception):
    def __init__(self, operation, status, error):
        super().__init__(f'{operation}: HTTP {status} {error.get("error", "unexpected response")}')
        self.retry = status >= 500 or status == 429 or error.get('recovery') in ('retry', 'refresh', 'unavailable')
        # A temporary letter may disappear between listing, downloading and replying.
        # The serve loop polls the inbox afresh rather than retrying a stale ID.
        if operation in ('send', 'download-unread') and status == 404 and error.get('error') == 'not_found':
            self.retry = True


class Client:
    def __init__(self, home, origin=None):
        path = home / 'bridge.key'
        if origin is not None:
            origin_url(origin)
            home.mkdir(parents=True, mode=0o700, exist_ok=True)
            try:
                fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError:
                pass  # A lost join response must not generate another identity.
            else:
                with os.fdopen(fd, 'wb') as file:
                    file.write(encode({'origin': origin, 'seed': os.urandom(32).hex()}))
                    file.flush()
                    os.fsync(fd)
        saved = json.loads(path.read_bytes())
        self.origin = saved['origin']
        if origin is not None and origin != self.origin:
            raise ValueError('identity bound to another origin')
        self.url = origin_url(self.origin)
        self.signer = MLDSA65PrivateKey.from_seed_bytes(bytes.fromhex(saved['seed']))
        self.public = b64encode(self.signer.public_key().public_bytes_raw()).decode()

    def publish(self, profile, *, key=None):
        return self.call('publish-profile', profile, key or 'profile:' + token_hex(16))

    def dm(self, member_id, body, *, key, **fields):
        return self.call('dm', dict(member_id=member_id, body=body, **fields), key)

    def wait(self, after='start', timeout=30):
        data = {'dm_after': after, 'timeout_seconds': min(timeout, WAIT_SECONDS)}
        return self.call('wait', data)['events']

    def call(self, operation, data, key=''):
        headers = {'Content-Type': 'application/json', 'Origin': self.origin}
        if operation != 'challenge':
            nonce = self.call('challenge', {})['challenge']
            signed = encode([DOMAIN, nonce, operation, key, data])
            proof = b64encode(self.signer.sign(signed)).decode()
            headers['Authorization'] = f'{SCHEME} {nonce} {self.public} {proof}'
        if key:
            headers['Idempotency-Key'] = key
        connection = HTTPSConnection if self.url.scheme == 'https' else HTTPConnection
        timeout = 30 + data['timeout_seconds'] if operation == 'wait' else 30
        conn = connection(self.url.hostname, self.url.port, timeout=timeout)
        try:
            conn.request('POST', PATHS[operation], encode(data), headers)
            response = conn.getresponse()
            raw = response.read()
            if response.status != 200:
                try:
                    error = json.loads(raw)
                except ValueError:
                    error = {}
                raise Rejected(operation, response.status, error)
            if operation.startswith('download-'):
                return raw.decode()
            return json.loads(raw)
        finally:
            conn.close()
