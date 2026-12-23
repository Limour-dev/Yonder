"""HTTP and encrypted RPC admission. The node supplies execution and commit notifications."""

from abc import ABC, abstractmethod
import asyncio
import json
from pathlib import Path
import re
from time import monotonic
from dataclasses import dataclass
import ssl

from base64 import b64encode

from . import rpc, relay_stream
from .common import MAX_BODY, RELAY_KEY, WRITES, encode, encoded_size, encoded_slice, rpc_body_size, unique_fields
from .httpd import read_body
from .identity import KEY_CHANGES, verify_request
from .limits import Buckets, client_address
from .sessions import READ_ACTIONS, ReadSessions
from .store import Problem

WEB = Path(__file__).with_name('web')
ASSETS = {
    '/': ('index.html', 'text/html; charset=utf-8'),
    **{f'/{name}.js': (f'{name}.js', 'text/javascript; charset=utf-8') for name in (
        'app', 'identity', 'mldsa', 'library', 'reader', 'guest', 'discussions', 'chat', 'live-chat', 'market',
        'tasks', 'listings', 'cards', 'account', 'ui', 'runtime',
    )},
    '/style.css': ('style.css', 'text/css; charset=utf-8'),
    '/horizon.svg': ('horizon.svg', 'image/svg+xml'),
}
BINARY = 'application/octet-stream'
RATE_LIMITED = {'error': 'rate_limited', 'hint': 'wait before retrying with the same key and input'}


def web_request(headers, trusted_proxy, *, post=False):
    if len(headers.get_all('Host', [])) != 1:
        return False
    host = headers['Host']
    origins = headers.get_all('Origin', [])
    if trusted_proxy and 'X-Forwarded-Proto' in headers:
        # The proxy terminates TLS and overwrites this field, never appends to it.
        if headers.get_all('X-Forwarded-Proto') != ['https']:
            return False
        if not re.fullmatch(r'(?:[a-zA-Z0-9.-]+|\[[a-fA-F0-9:]+\])(?::[0-9]{1,5})?', host):
            return False
        return origins == ['https://' + host] or (not post and not origins)
    return (re.fullmatch(r'(127\.0\.0\.1|localhost)(:[0-9]{1,5})?', host) and
            (not origins or origins == ['http://' + host]))


def decode_json(raw):
    data = json.loads(raw.decode(), object_pairs_hook=unique_fields)
    encoded_size(data, float('inf'))  # reject unpaired UTF-16 surrogates in escaped JSON
    return data


def reply_page(result, cursor):
    """Only large structured fields travel separately. Re-run authorization for each read."""
    if cursor is None and encoded_size(result, rpc.MAX_REPLY) < rpc.MAX_REPLY - 1024:
        return 200, result
    if cursor is None:
        inline, large = {}, {}
        budget = rpc.MAX_REPLY // 4
        for name, value in result.items():
            size = encoded_size(value, budget)
            if size > budget:
                large[name] = value
            else:
                inline[name] = value
                budget -= size
        offset = 0
    else:
        fields = cursor.get('fields')
        if not isinstance(fields, list) or not all(type(k) is str and k in result for k in fields):
            return 409, {'error': 'state_changed'}
        inline, large = {}, {k: result[k] for k in fields}
        offset = cursor['offset']
    size, digest, part = encoded_slice(large, offset, rpc.MAX_REPLY // 2)
    if offset >= size or (cursor and cursor['sha256'] != digest):
        return 409, {'error': 'state_changed', 'hint': 'refresh the original request'}
    return 200, dict(inline=inline, reply_part=b64encode(part).decode(),
                     sha256=digest, offset=offset, fields=list(large), size=size)


@dataclass
class Channel:
    handle: str
    transfer: str
    secret: str
    download: bool
    stream: relay_stream.Stream
    expires: float
    handshake: bool = True
    busy: bool = False

    def permits(self, data):
        return (isinstance(data, dict) and data.get('operation') in relay_stream.OPERATIONS and
                (data['operation'] == 'pull') == self.download and data.get('transfer') == self.transfer and
                data.get('secret') == self.secret)


class Endpoints(ABC):
    async def receive_packet(self, handle, action, data, key):
        raise NotImplementedError

    def __init__(self, waits, receiver=None, *, https_proxy=None):
        self.https_proxy = str(https_proxy) if https_proxy is not None else None
        self.waits = waits
        self.receiver = receiver
        self.challenges = rpc.Challenges()
        self.sessions = ReadSessions()
        self.challenge_limits = Buckets(128, 32)
        self.request_limits = Buckets(256, 64)
        self.read_limits = Buckets(64, 16)
        self.write_limits = Buckets(32, 4)
        self.relay_limits = Buckets(48, 16)
        self.relay_active = {}
        self.channels = {}
        self.stream_addresses = Buckets(1024, 512)
        self.stream_work = Buckets(512, 256)
        self.stream_bytes = Buckets(8 << 20, 4 << 20)
        self.guest_limits = Buckets(24, 8)

    async def dispatch(self, method, path, headers, reader, peer):
        trusted_proxy = peer == self.https_proxy
        address = client_address(peer, headers, trusted_proxy)
        if method == 'POST' and relay_stream.HEADER in headers:
            if not self.stream_addresses.allow(address):
                return 429, BINARY, b''
            if self.receiver is not None:
                if path != '/rpc' or 'Origin' in headers:
                    return 403, BINARY, b''
            elif path != '/v1/relay' or not web_request(headers, trusted_proxy, post=True):
                return 403, BINARY, b''
            return await self.stream_post(headers, reader)
        challenge = '/rpc/challenge' if self.receiver is not None else '/v1/challenge'
        budget = self.challenge_limits if method == 'POST' and path == challenge else self.request_limits
        if not budget.allow(address):
            if self.receiver is not None:
                return 429, BINARY, b''
            return 429, 'application/json; charset=utf-8', encode(RATE_LIMITED)
        if method == 'GET':
            if self.receiver is not None or not web_request(headers, trusted_proxy):
                return 403, 'text/plain', b'Use a local address or a trusted HTTPS proxy'
            if re.fullmatch(r'/library(?:/[0-7][0-9a-f]{15})?\?login', path):
                path = '/'  # Explicit sign-in, not an article lookup.
            elif path == '/library' or path.startswith(('/library?', '/library/')):
                if not self.guest_limits.allow(address):
                    return 429, 'text/plain', b'Too many library requests'
                return await self.guest_page(path)
            if path not in ASSETS:
                return 404, 'text/plain', b'Not found'
            filename, mime = ASSETS[path]
            return 200, mime, await asyncio.to_thread((WEB / filename).read_bytes)
        if method != 'POST':
            return 405, 'text/plain', b'Method not allowed'
        if self.receiver is not None:
            return await self.encrypted_post(path, headers, reader)
        try:
            status, result = await self.plain_post(path, headers, reader, trusted_proxy)
        except Problem as err:
            status, result = err.status, {'error': err.code, 'hint': err.hint}
        return status, 'application/json; charset=utf-8', await asyncio.to_thread(encode, result)

    async def encrypted_post(self, path, headers, reader):
        try:
            if 'Origin' in headers or path not in ('/rpc/challenge', '/rpc'):
                raise ValueError('invalid RPC')
            if path == '/rpc/challenge':
                rpc_body_size(headers, 0)
                challenge = await asyncio.to_thread(self.receiver.challenge)
                if challenge is None:
                    return 503, BINARY, b''
                return 200, BINARY, challenge
            frame = await read_body(reader, rpc_body_size(headers, rpc.MAX_FRAME))
            reply_key, challenge, proof, action, data, key = await asyncio.to_thread(self.receiver.receive, frame)
            handle = await asyncio.to_thread(verify_request, proof, challenge.hex(), action, data, key)
        except (ValueError, RecursionError, TypeError, OSError, asyncio.IncompleteReadError):
            return 400, BINARY, b''
        status, result = await self.admit(handle, action, data, key, reader)
        return 200, BINARY, await asyncio.to_thread(rpc.reply, reply_key, challenge, status, result)

    async def plain_post(self, path, headers, reader, trusted_proxy):
        if not web_request(headers, trusted_proxy, post=True):
            raise Problem('forbidden', 'use an allowed address and matching origin', 403)
        if not path.startswith('/v1/'):
            raise Problem('not_found', 'use /v1/<action>', 404)
        if (headers.get_content_type() != 'application/json' or 'Transfer-Encoding' in headers or
                len(headers.get_all('Content-Length', [])) != 1 or
                not re.fullmatch('[0-9]+', headers['Content-Length'])):
            raise Problem('invalid_request', 'send length-delimited JSON')
        try:
            size = int(headers['Content-Length'])
            if not 0 < size <= MAX_BODY:
                raise Problem('invalid_size', 'use 1..65536 bytes', 413)
            raw = await read_body(reader, size)
            data = await asyncio.to_thread(decode_json, raw)
        except (ValueError, RecursionError, asyncio.IncompleteReadError):
            raise Problem('invalid_json', 'send valid UTF-8 JSON') from None
        if path == '/v1/challenge':
            nonce = self.challenges.challenge()
            if nonce is None:
                raise Problem('busy', 'retry later', 503)
            return 200, {'challenge': nonce.hex()}
        action = path[4:]
        try:
            [auth] = headers.get_all('Authorization', [])
            [key] = headers.get_all('Idempotency-Key', [''])
            read = action in READ_ACTIONS and action not in WRITES and not key
            if auth.startswith('Bearer '):
                discard = action == 'end-session' and data == {} and not key
                if not discard and not read:
                    raise ValueError('signature required')
                handle = self.sessions.resolve(auth[7:], discard=discard)
                if handle is None:
                    raise Problem('invalid_token', 'sign a fresh read', 401)
                if discard:
                    self.waits.notify()  # Recheck parked reads even without a database write.
                    return 200, {}
                # execute rechecks this exact credential and all permissions in the read snapshot.
                return await self.admit(handle, action, data, key, reader, token=auth[7:])
            _, nonce, _, _ = auth.split(' ')
            self.challenges.consume(bytes.fromhex(nonce))
            handle = await asyncio.to_thread(verify_request, auth, nonce, action, data, key)
        except ValueError:
            raise Problem('unauthorized', 'expected signed member request', 401) from None
        # Opt-in must be part of the signed input, never an unsigned request header.
        issue = read and isinstance(data, dict) and data.get('read_session') is True
        if issue:
            del data['read_session']
        status, result = await self.admit(handle, action, data, key, reader)
        if issue and status == 200:
            result = result | self.sessions.issue(handle)
        return status, result

    def expire_channels(self, transfer=None):
        now = monotonic()
        for name, channel in list(self.channels.items()):
            if channel.expires <= now or channel.transfer == transfer:
                del self.channels[name]

    async def stream_post(self, headers, reader):
        try:
            [name] = headers.get_all(relay_stream.HEADER, [])
            size = rpc_body_size(headers, relay_stream.LIMIT)
            channel = self.channels.get(name)
            if not channel or channel.expires <= monotonic():
                return 410, BINARY, b''
            records = await read_body(reader, size)
            if channel.busy or self.channels.get(name) is not channel or channel.expires <= monotonic():
                return 409, BINARY, b''
            channel.busy = True
            try:
                stream = channel.stream
                if channel.handshake:
                    response = stream.hello(records)
                    channel.handshake = False
                else:
                    data = stream.receive(records)
                    if not channel.permits(data):
                        raise ValueError('wrong relay direction or binding')
                    reply = await self.admit(channel.handle, 'relay', data, RELAY_KEY, reader, channel=channel)
                    response = stream.send(reply)
                channel.expires = monotonic() + 30
                return 200, BINARY, response
            except BaseException:
                self.channels.pop(name, None)
                raise
            finally:
                channel.busy = False
        except (ValueError, RecursionError, TypeError, ssl.SSLError, asyncio.IncompleteReadError):
            return 400, BINARY, b''

    async def relay_operation(self, handle, data, key, channel):
        if not isinstance(data, dict):
            return 400, {'error': 'invalid_fields'}
        op = data.get('operation')
        opening = channel is None and op in ('create', 'claim', *relay_stream.OPERATIONS)
        if opening:
            if not getattr(ssl, 'HAS_PSK', False):
                return 503, {'error': 'tls_psk_unavailable'}
            data = data.copy()
            public = data.pop('stream_key', None)
            try:
                stream, ticket = await asyncio.to_thread(relay_stream.accept, public)
            except (TypeError, ValueError):
                return 400, {'error': 'invalid_stream_key'}

        def charge(block):
            if not isinstance(block, str):
                return True
            # Payload bytes, including retries. Canonical Base64 has at most two pad bytes.
            size = len(block) // 4 * 3 - int(block.endswith('=')) - int(block.endswith('=='))
            return self.stream_bytes.allow(handle, max(0, size))

        if not charge(data.get('block')):
            return 429, RATE_LIMITED
        status, result = await self.outcome(handle, 'relay', data, key)
        if status == 200 and data.get('operation') in ('complete', 'revoke', 'abort'):
            self.expire_channels(data['transfer'])
        if status == 200 and not charge(result.get('block')):
            # An offer is not an acknowledgement: retrying this offset is safe.
            return 429, RATE_LIMITED
        if opening and status == 200:
            now = monotonic()
            transfer = result['transfer'] if op == 'create' else data['transfer']
            download = op in ('claim', 'pull')
            # One slot per transfer direction, replaced on reauthentication.
            for name, old in list(self.channels.items()):
                if old.expires <= now or (old.transfer == transfer and old.download == download):
                    del self.channels[name]
            if len(self.channels) >= 128:
                return 429, RATE_LIMITED
            self.channels[ticket['name']] = Channel(handle, transfer, data['secret'], download, stream, now + 30)
            result = result | dict(stream=ticket)
        return status, result

    async def admit(self, handle, action, data, key, reader, *, token=None, channel=None):
        # Both transports and all read sessions for a signing key share these
        # budgets. Do not queue rejected work, or throttle the settlement scan.
        if action == 'relay':
            if (sum(self.relay_active.values()) >= 16 or self.relay_active.get(handle, 0) >= 2 or
                    not (self.stream_work if channel else self.relay_limits).allow(handle)):
                return 429, RATE_LIMITED
            self.relay_active[handle] = self.relay_active.get(handle, 0) + 1
            try:
                return await self.relay_operation(handle, data, key, channel)
            finally:
                self.relay_active[handle] -= 1
                if not self.relay_active[handle]:
                    del self.relay_active[handle]
        budget = self.write_limits if action in WRITES else self.read_limits
        if not budget.allow(handle):
            return 429, RATE_LIMITED
        cursor = None
        if isinstance(data, dict):
            try:
                if 'packet' in data:
                    if action in KEY_CHANGES or not isinstance(data['packet'], dict):
                        raise Problem('invalid_fields', 'expected a structured request')
                    data = await self.receive_packet(handle, action, data, key)
                    if type(data) is int:
                        return 200, {'packet_offset': data}
                if 'reply_cursor' in data:
                    data = data.copy()
                    cursor = data.pop('reply_cursor')
                    if (not isinstance(cursor, dict) or type(cursor.get('offset')) is not int
                            or cursor['offset'] <= 0 or not isinstance(cursor.get('sha256'), str)):
                        raise Problem('invalid_fields', 'check continuation')
            except Problem as err:
                return err.status, {'error': err.code, 'hint': err.hint}
            except (OSError, MemoryError):
                return 503, {'error': 'resource_unavailable', 'hint': 'check storage; retry same input'}
        if action == 'wait':
            def check_session():
                if token is not None and self.sessions.resolve(token) != handle:
                    raise Problem('invalid_token', 'sign a fresh read', 401)

            async def snapshot():
                check_session()
                reply = await self.outcome(handle, action, data, key)
                check_session()  # Expiry or logout while the read was in flight.
                return reply

            reply = await self.waits.poll(reader, data, snapshot)
            check_session()  # Disconnect cleanup also yields to the event loop.
        else:
            reply = await self.outcome(handle, action, data, key)
        if reply[0] != 200:
            return reply
        return await asyncio.to_thread(reply_page, reply[1], cursor)

    @abstractmethod
    async def guest_page(self, path):
        """Serve a read-only library document within the node's reader budget."""

    @abstractmethod
    async def outcome(self, handle, action, data, key):
        """Recheck the verified fingerprint inside the guild transaction; return status and body."""
