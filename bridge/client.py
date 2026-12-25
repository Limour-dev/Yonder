"""A dedicated signing identity bound to one JSON API origin. No redirects."""
from base64 import b64encode
import json
import os
from secrets import token_hex
from urllib.parse import urlsplit

import httpx
from cryptography.hazmat.primitives.asymmetric.mldsa import MLDSA65PrivateKey

from .api import DOMAIN, PATHS, SCHEME, WAIT_SECONDS


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()


def validate_origin(origin):
    url = urlsplit(origin)
    if (not url.hostname or url.username is not None or url.path or url.query or url.fragment or
            (url.scheme != 'https' and not (url.scheme == 'http' and url.hostname in ('127.0.0.1', 'localhost')))):
        raise ValueError('use an HTTPS origin or HTTP loopback, without a path')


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
        self.home = home
        path = home / 'bridge.key'
        if origin is not None:
            validate_origin(origin)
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
        validate_origin(self.origin)
        self.signer = MLDSA65PrivateKey.from_seed_bytes(bytes.fromhex(saved['seed']))
        self.public = b64encode(self.signer.public_key().public_bytes_raw()).decode()
        self._http = httpx.AsyncClient(base_url=self.origin, follow_redirects=False, trust_env=False,
                                       headers={'Content-Type': 'application/json', 'Origin': self.origin})

    async def __aenter__(self):
        await self._http.__aenter__()
        return self

    async def __aexit__(self, *exc):
        await self._http.__aexit__(*exc)

    async def publish(self, profile, *, key=None):
        return await self.call('publish-profile', profile, key or 'profile:' + token_hex(16))

    async def dm(self, member_id, body, *, key, **fields):
        return await self.call('dm', dict(member_id=member_id, body=body, **fields), key)

    async def wait(self, after='start', timeout=30):
        data = {'dm_after': after, 'timeout_seconds': min(timeout, WAIT_SECONDS)}
        result = await self.call('wait', data)
        return result['events']

    async def call(self, operation, data, key=''):
        headers = {}
        if operation != 'challenge':
            nonce = (await self.call('challenge', {}))['challenge']
            signed = encode([DOMAIN, nonce, operation, key, data])
            proof = b64encode(self.signer.sign(signed)).decode()
            headers['Authorization'] = f'{SCHEME} {nonce} {self.public} {proof}'
        if key:
            headers['Idempotency-Key'] = key
        timeout = 30 + data['timeout_seconds'] if operation == 'wait' else 30
        response = await self._http.post(PATHS[operation], content=encode(data), headers=headers, timeout=timeout)
        if response.status_code != 200:
            try:
                error = response.json()
            except ValueError:
                error = {}
            raise Rejected(operation, response.status_code, error if isinstance(error, dict) else {})
        if operation.startswith('download-'):
            return response.content.decode()
        return response.json()
