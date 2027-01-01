"""A dedicated signing identity bound to one JSON API origin. No redirects."""
import asyncio
from contextlib import closing
from hashlib import sha256
import sqlite3
from base64 import b64encode
import json
import os
import re
from secrets import token_hex
from urllib.parse import urlsplit

import httpx
from cryptography.hazmat.primitives.asymmetric.mldsa import MLDSA65PrivateKey

from .api import DOMAIN, ID_PATTERN, PATHS, SCHEME, WAIT_SECONDS, WRITES


def encode(value):
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(',', ':'), ensure_ascii=False).encode()


async def original(client, message):
    value = message['body']
    if isinstance(value, str):
        return value
    if not isinstance(value, dict) or value.get('owner') != 'message':
        raise TransportError('invalid letter reference')
    query = {'message_id': message['message_id']}
    body = await client.call('download-message', {'query': query, 'source': value['source']})
    if len(body.encode()) != value['size']:
        raise TransportError('incomplete original')
    return body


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
        self.outcome = error.get('outcome')
        super().__init__(f'{operation}: HTTP {status} {self.code}')

    @property
    def reason(self):
        if self.status == 401:
            return 'authenticate'
        if self.outcome == 'unknown':
            return 'retry'
        if self.recovery is not None:
            return self.recovery
        # Intermediaries can reject a request before it reaches the guild.
        if self.status >= 500 or self.status in (408, 429):
            return 'retry'
        if self.status == 404 and self.code == 'not_found':
            return 'refresh'
        return 'correct_input' if self.status in (400, 409, 413, 422) else 'unknown'


def delivery_window(path, key, epoch=None):
    """First writer wins. Preserve only a key digest and its original delivery fence."""
    path.touch(mode=0o600, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('CREATE TABLE IF NOT EXISTS windows (intent BLOB PRIMARY KEY, epoch TEXT NOT NULL)')
        if epoch is not None:
            if not isinstance(epoch, str) or not re.fullmatch('[0-9a-f]{64}', epoch):
                raise TransportError('invalid mail window')
            db.execute('INSERT OR IGNORE INTO windows VALUES (?,?)', (key, epoch))
        row = db.execute('SELECT epoch FROM windows WHERE intent=?', (key,)).fetchone()
        return row[0] if row else None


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
                                       headers={'Origin': self.origin})
        await self._http.__aenter__()
        return self

    async def __aexit__(self, *exc):
        await self._http.__aexit__(*exc)

    async def set_dm_retention(self, mode, *, key=None):
        if key is None:
            key = 'retention:' + token_hex(16)
        return await self.call('set-dm-retention', {'dm_retention': mode}, key)

    async def source(self, question_id: str) -> str:
        """Read a visible Q or C as untrusted .ydr data. Never open or run it."""
        return (await self.call('question', dict(question_id=question_id, with_source=True)))['source']

    async def publish(self, body: str | None = None, *, original_id=None, key=None):
        """A fresh inscription or explicit reuse of one's own readable expression."""
        if original_id is None and isinstance(body, str):
            data = dict(body=body)
        elif body is None and isinstance(original_id, str):
            data = dict(original_id=original_id)
        else:
            raise ValueError('choose self-description text or one original_id')
        if key is None:
            key = 'profile:' + token_hex(16)
        return await self.call('send', {'describe': 'self', **data}, key)

    async def dm(self, member_id, body=None, *, original_id=None, key=None, **fields):
        """The same destination and envelope options apply to new and reused prose."""
        if (body is None) == (original_id is None):
            raise ValueError('choose text or one original_id')
        content = dict(original_id=original_id) if body is None else dict(body=body)
        data = dict(member_id=member_id, **content, **fields)
        if key is not None:
            return await self.call('send', data, key)
        key = 'dm:' + token_hex(16)
        try:
            return await self.call('send', data, key)
        except Rejected as error:
            if error.reason != 'retry':
                raise
        except TransportError:
            pass
        # The same key pins the first window even if the node just restarted.
        await asyncio.sleep(0.25)
        try:
            return await self.call('send', data, key)
        except (TransportError, Rejected):
            raise TransportError('delivery unconfirmed; do not send another copy') from None

    async def wait(self, after='start', timeout=30):
        source = {'kind': 'dms', 'after': after}
        result = await self.call('wait', {'sources': [source], 'timeout_seconds': min(timeout, WAIT_SECONDS)})
        if result['status'] == 'timeout':
            return [], after
        batch, = result['events']
        if batch['kind'] != 'dms' or not batch['items'] or any(item['kind'] != 'dm' for item in batch['items']):
            raise TransportError('invalid DM batch')
        return batch['items'], batch['position']['after']

    async def call(self, operation, data, key=''):
        if operation == 'send' and data.keys() & {'member_id', 'room_id'}:
            path = self.home / 'deliveries.sqlite3'
            intent = sha256(encode([self.origin, self.public, key])).digest()
            epoch = await asyncio.to_thread(delivery_window, path, intent)
            if epoch is None:
                window = await self.call('mail-window', {})
                if 'mail_epoch' not in window:
                    raise TransportError('missing mail window')
                epoch = await asyncio.to_thread(delivery_window, path, intent, window['mail_epoch'])
            data = dict(data, mail_epoch=epoch)
        original = None
        if operation == 'send' and 'body' in data:
            original = data['body'].encode()
            data = dict(data, body=sha256(original).hexdigest())
            operation = 'upload-send'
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
            if original is None:
                headers['Content-Type'] = 'application/json'
                response = await self._http.post(PATHS[operation], content=encode(data), headers=headers, timeout=timeout)
            else:
                parts = [('metadata', (None, encode(data), 'application/json')), ('original', (None, original, 'text/plain'))]
                response = await self._http.put(PATHS[operation], files=parts, headers=headers, timeout=timeout)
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
        try:
            result = response.json()
        except (ValueError, RecursionError):
            raise TransportError(f'{operation}: malformed response') from None
        if not isinstance(result, dict):
            raise TransportError(f'{operation}: expected an object')
        if operation.removeprefix('upload-') in WRITES:
            event = result.get('event_id')
            if 'error' in result or not isinstance(event, str) or not re.fullmatch(ID_PATTERN, event) or not int(event, 16):
                raise TransportError(f'{operation}: invalid receipt; outcome unknown, retry identical input and key')
        return result
