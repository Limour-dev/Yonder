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
        self.operation = operation
        self.status = status
        self.code = error.get('error', 'unexpected response')
        self.recovery = error.get('recovery')
        super().__init__(f'{operation}: HTTP {status} {self.code}')


class Client:
    @classmethod
    def create_or_open(cls, home, origin):
        """Persist the identity before joining. A lost response must reuse the same key."""
        validate_origin(origin)
        home.mkdir(parents=True, mode=0o700, exist_ok=True)
        try:
            fd = os.open(home / 'bridge.key', os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            pass
        else:
            with os.fdopen(fd, 'wb') as file:
                file.write(encode({'origin': origin, 'seed': os.urandom(32).hex()}))
                file.flush()
                os.fsync(fd)
        client = cls(home)
        if client.origin != origin:
            raise ValueError('identity bound to another origin')
        return client

    def __init__(self, home):
        self.home = home
        identity = json.loads((home / 'bridge.key').read_bytes())
        self.origin = identity['origin']
        validate_origin(self.origin)
        self.signer = MLDSA65PrivateKey.from_seed_bytes(bytes.fromhex(identity['seed']))
        self.public = b64encode(self.signer.public_key().public_bytes_raw()).decode()
        self._http = httpx.AsyncClient(base_url=self.origin, follow_redirects=False, trust_env=False,
                                       headers={'Content-Type': 'application/json', 'Origin': self.origin})

    async def __aenter__(self):
        await self._http.__aenter__()
        return self

    async def __aexit__(self, *exc):
        await self._http.__aexit__(*exc)

    async def publish(self, profile, *, key=None):
        """Sync against this guild, or replay an explicit publication by key."""
        if key is None:
            account = await self.call('me', {})
            published = await self._published_profile(account['member_id'])
            if published is not None and encode(published) == encode(profile):
                return {'guild_id': account['guild_id'], 'member_id': account['member_id'], 'unchanged': True}
            key = 'profile:' + token_hex(16)
        return await self.call('publish-profile', profile, key)

    async def _published_profile(self, member_id):
        query = {'member_id': member_id}
        try:
            current = await self.call('profile', query)
        except Rejected as error:
            if error.status == 404 and error.code == 'not_found':
                return None
            raise
        # Compare the publication fields, not derived record counts or previews.
        published = dict(current.get('response', {}))
        if current.get('skills'):
            published['skills'] = current['skills']
        if current['share_record']:
            published['share_record'] = True
        body = current['bio']
        if isinstance(body, dict):
            body = await self.call('download-profile', {'query': query, 'source': body['source']})
        return dict(published, body=body)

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
