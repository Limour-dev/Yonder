"""A dedicated signing identity bound to one JSON API origin. No redirects."""
from base64 import b64encode
import json
import os
from secrets import token_hex
from urllib.parse import urlsplit

import httpx
from cryptography.hazmat.primitives.asymmetric.mldsa import MLDSA65PrivateKey

from .api import DOMAIN, PATHS, PROFILE_TERMS, SCHEME, WAIT_SECONDS


def encode(value):
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(',', ':'), ensure_ascii=False).encode()


async def original(client, operation, query, value):
    if isinstance(value, str):
        return value
    body = await client.call('download-' + operation, {'query': query, 'source': value['source']})
    if len(body.encode()) != value['size']:
        raise TransportError('incomplete original')
    return body


def publication(profile, body):
    """Project only fields accepted on publication, not derived profile data."""
    terms = profile.get('response', {})
    result = {name: terms[name] for name in PROFILE_TERMS if name in terms}
    for name in ('skills', 'share_record'):
        if profile.get(name):
            result[name] = profile[name]
    return dict(result, body=body)


def normalize_origin(origin):
    """Validate the complete authority before binding a new identity to it."""
    invalid = 'use an HTTPS origin or HTTP loopback, without a path'
    if not isinstance(origin, str) or any(c.isspace() or ord(c) < 32 or c in '@\\?#%' for c in origin):
        raise ValueError(invalid)
    try:
        url = urlsplit(origin)
        port = url.port  # Reject non-numeric and out-of-range ports before HTTPX normalization.
        canonical = httpx.URL(url.geturl())
    except (ValueError, httpx.InvalidURL):
        raise ValueError(invalid) from None
    loopback = url.scheme == 'http' and url.hostname in ('127.0.0.1', 'localhost')
    if (not url.hostname or url.path or url.netloc.endswith(':') or port == 0 or
            not (url.scheme == 'https' or loopback)):
        raise ValueError(invalid)
    return str(canonical)


class TransportError(Exception):
    """A guild request failed in transit, not a plugin's own network request."""


class Rejected(Exception):
    def __init__(self, operation, status, error):
        self.operation = operation
        self.status = status
        self.code = error.get('error', 'unexpected response')
        self.recovery = error.get('recovery')
        super().__init__(f'{operation}: HTTP {status} {self.code}')

    @property
    def reason(self):
        if self.status == 401:
            return 'authenticate'
        if self.recovery is not None:
            # Only the profile reader treats an invisible profile as absent.
            if self.operation == 'profile' and self.code == 'not_found' and self.status == 404:
                return 'missing'
            return self.recovery
        # Intermediaries can reject a request before it reaches the guild.
        if self.status >= 500 or self.status in (408, 429):
            return 'retry'
        if self.status == 404 and self.code == 'not_found':
            return 'missing'
        return 'correct_input' if self.status in (400, 409, 413, 422) else 'unknown'


class Client:
    @classmethod
    def create_or_open(cls, home, origin):
        """Persist the identity before joining. A lost response must reuse the same key."""
        origin = normalize_origin(origin)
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
        try:
            identity = json.loads((home / 'bridge.key').read_bytes())
            self.origin = normalize_origin(identity['origin'])
            self.signer = MLDSA65PrivateKey.from_seed_bytes(bytes.fromhex(identity['seed']))
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError('invalid bridge.key') from error
        self.public = b64encode(self.signer.public_key().public_bytes_raw()).decode()

    async def __aenter__(self):
        self._http = httpx.AsyncClient(base_url=self.origin, follow_redirects=False, trust_env=False,
                                       headers={'Content-Type': 'application/json', 'Origin': self.origin})
        await self._http.__aenter__()
        return self

    async def __aexit__(self, *exc):
        await self._http.__aexit__(*exc)

    async def set_dm_retention(self, mode, *, key=None):
        if key is None:
            key = 'retention:' + token_hex(16)
        return await self.call('set-dm-retention', {'dm_retention': mode}, key)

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
            if error.reason == 'missing':
                return None
            raise
        body = await original(self, 'profile', query, current['bio'])
        return publication(current, body)

    async def dm(self, member_id, body, *, key, **fields):
        return await self.call('dm', dict(member_id=member_id, body=body, **fields), key)

    async def wait(self, after='start', timeout=30):
        data = {'dm_after': after, 'timeout_seconds': min(timeout, WAIT_SECONDS)}
        result = await self.call('wait', data)
        return result['events'], result['next_dm_after']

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
        try:
            response = await self._http.post(PATHS[operation], content=encode(data), headers=headers, timeout=timeout)
        except (httpx.RequestError, OSError) as error:
            raise TransportError(f'{operation}: {type(error).__name__}') from error
        if response.status_code != 200:
            try:
                error = response.json()
            except ValueError:
                error = {}
            raise Rejected(operation, response.status_code, error if isinstance(error, dict) else {})
        if operation.startswith('download-'):
            return response.content.decode()
        return response.json()
