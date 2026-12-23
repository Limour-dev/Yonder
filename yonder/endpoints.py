"""HTTP and encrypted RPC admission. The node supplies execution and commit notifications."""

import asyncio
import re

from . import rpc, relay_stream
from .channels import Channels
from .common import MAX_BODY, WRITES, encode, rpc_body_size
from .frames import decode_json, reply_page
from .httpd import BINARY, read_body
from .identity import KEY_CHANGES, verify_request
from .limits import RATE_LIMITED, Buckets, client_address
from .sessions import READ_ACTIONS, ReadSessions
from .store import Problem


def allowed_origin(headers, trusted_proxy):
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
        return origins == ['https://' + host]
    return (re.fullmatch(r'(127\.0\.0\.1|localhost)(:[0-9]{1,5})?', host) and
            (not origins or origins == ['http://' + host]))


class Endpoints:
    def __init__(self, waits, receiver, *, https_proxy, outcome, receive_packet, guest_read):
        self.outcome = outcome
        self.receive_packet = receive_packet
        self.guest_read = guest_read
        self.https_proxy = str(https_proxy) if https_proxy is not None else None
        self.waits = waits
        self.receiver = receiver
        self.challenges = rpc.Challenges()
        self.sessions = ReadSessions()
        self.challenge_limits = Buckets(128, 32)
        self.request_limits = Buckets(256, 64)
        self.read_limits = Buckets(64, 16)
        self.write_limits = Buckets(32, 4)
        self.streams = Channels(self.outcome)
        self.guest_limits = Buckets(24, 8)

    async def dispatch(self, method, path, headers, reader, peer):
        trusted_proxy = peer == self.https_proxy
        address = client_address(peer, headers, trusted_proxy)
        if method == 'POST' and relay_stream.HEADER in headers:
            if not self.streams.stream_addresses.allow(address):
                return 429, BINARY, b''
            if self.receiver is not None:
                if path != '/rpc' or 'Origin' in headers:
                    return 403, BINARY, b''
            elif path != '/v1/relay' or not allowed_origin(headers, trusted_proxy):
                return 403, BINARY, b''
            return await self.streams.stream_post(headers, reader)
        challenge = '/rpc/challenge' if self.receiver is not None else '/v1/challenge'
        budget = self.challenge_limits if method == 'POST' and path == challenge else self.request_limits
        if not budget.allow(address):
            if self.receiver is not None:
                return 429, BINARY, b''
            return 429, 'application/json; charset=utf-8', encode(RATE_LIMITED)
        if method != 'POST':
            return 405, 'text/plain', b'Method not allowed'
        if self.receiver is not None:
            return await self.encrypted_post(path, headers, reader)
        try:
            status, result = await self.plain_post(path, headers, reader, trusted_proxy, address)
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

    async def plain_post(self, path, headers, reader, trusted_proxy, address):
        if not allowed_origin(headers, trusted_proxy):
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
        if action in ('guest-catalogue', 'guest-article'):
            if not self.guest_limits.allow(address):
                return 429, RATE_LIMITED
            return await self.guest_read(action, data)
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

    async def admit(self, handle, action, data, key, reader, *, token=None):
        if action == 'relay':
            return await self.streams.admit(handle, data, key)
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
