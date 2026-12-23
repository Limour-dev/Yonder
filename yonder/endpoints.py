"""HTTP and encrypted RPC admission. The node supplies execution and commit notifications."""

import asyncio
from dataclasses import dataclass
import re

from . import rpc, relay_stream
from .channels import Channels
from .common import MAX_BODY, WRITES, rpc_body_size
from .frames import decode_json, reply_page
from .httpd import BINARY, WEB_ORIGIN_PATTERN, read_body
from .identity import KEY_CHANGES, verify_request
from .limits import RATE_LIMITED, Buckets, client_address
from .sessions import READ_ACTIONS, ReadSessions
from .store import Problem


def allowed_origin(headers, trusted_proxy):
    if len(headers.getlist('Host')) != 1:
        return False
    host = headers['Host']
    origins = headers.getlist('Origin')
    if origins and (len(origins) != 1 or not re.fullmatch(WEB_ORIGIN_PATTERN, origins[0])):
        return False
    if trusted_proxy and 'X-Forwarded-Proto' in headers:
        # The proxy terminates TLS and overwrites this field, never appends to it.
        return (bool(origins) and headers.getlist('X-Forwarded-Proto') == ['https'] and
                re.fullmatch(r'(?:[a-zA-Z0-9.-]+|\[[a-fA-F0-9:]+\])(?::[0-9]{1,5})?', host) is not None)
    return re.fullmatch(r'(127\.0\.0\.1|localhost)(:[0-9]{1,5})?', host) is not None


@dataclass(frozen=True)
class Member:
    handle: str
    key: str = ''
    token: str | None = None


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

    def source(self, request):
        peer = request.client.host if request.client else ''
        trusted = peer == self.https_proxy
        return client_address(peer, request.headers, trusted), trusted

    async def binary_post(self, action, request):
        headers = request.headers
        address, trusted_proxy = self.source(request)
        if relay_stream.HEADER in headers:
            if not self.streams.stream_addresses.allow(address):
                return 429, BINARY, b''
            if self.receiver is not None:
                if action != 'rpc' or 'Origin' in headers:
                    return 403, BINARY, b''
            elif action != 'relay' or not allowed_origin(headers, trusted_proxy):
                return 403, BINARY, b''
            return await self.streams.stream_post(headers, request)
        budget = self.challenge_limits if action == 'rpc-challenge' else self.request_limits
        if not budget.allow(address):
            return 429, BINARY, b''
        return await self.encrypted_post(action, headers, request)

    async def encrypted_post(self, operation, headers, reader):
        try:
            if 'Origin' in headers:
                raise ValueError('invalid RPC')
            if operation == 'rpc-challenge':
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

    async def json_input(self, action, reader, address, trusted_proxy):
        headers = reader.headers
        budget = self.challenge_limits if action == 'challenge' else self.request_limits
        if not budget.allow(address):
            raise Problem(RATE_LIMITED['error'], RATE_LIMITED['hint'], 429)
        if relay_stream.HEADER in headers or not allowed_origin(headers, trusted_proxy):
            raise Problem('forbidden', 'use an allowed address and origin', 403)
        if (len(headers.getlist('Content-Type')) != 1 or
                headers['Content-Type'].partition(';')[0].strip().lower() != 'application/json' or
                'Transfer-Encoding' in headers or len(headers.getlist('Content-Length')) != 1 or
                not re.fullmatch('[0-9]+', headers['Content-Length'])):
            raise Problem('invalid_request', 'send length-delimited JSON')
        try:
            size = int(headers['Content-Length'])
            if not 0 < size <= MAX_BODY:
                raise Problem('invalid_size', 'use 1..65536 bytes', 413)
            raw = await read_body(reader, size)
            return raw, await asyncio.to_thread(decode_json, raw)
        except (ValueError, RecursionError, asyncio.IncompleteReadError):
            raise Problem('invalid_json', 'send valid UTF-8 JSON') from None

    async def authenticate(self, action, request, auth, key=''):
        """Authenticate the original JSON before FastAPI validates the body fields."""
        headers = request.headers
        try:
            if not auth or len(headers.getlist('Authorization')) != 1:
                raise ValueError('expected a single authorization')
            if headers.getlist('Idempotency-Key') != ([key] if key else []):
                raise ValueError('unexpected key')
            if auth.startswith('Bearer '):
                if action not in READ_ACTIONS or action in WRITES:
                    raise ValueError('signature required')
                token = auth[7:]
                handle = self.sessions.resolve(token)
                if handle is None:
                    raise Problem('invalid_token', 'sign a fresh read', 401)
                return Member(handle, token=token)
            _, nonce, _, _ = auth.split(' ')
            self.challenges.consume(bytes.fromhex(nonce))
            data = await request.json()
            # Candidate verification removes a randomized signature. Keep the
            # original object intact for subsequent strict body validation.
            if action in KEY_CHANGES and isinstance(data, dict):
                data = data.copy()
            handle = await asyncio.to_thread(verify_request, auth, nonce, action, data, key)
            return Member(handle, key)
        except ValueError:
            raise Problem('unauthorized', 'expected signed member request', 401) from None

    async def member_post(self, action, request, data, member):
        if action in KEY_CHANGES:
            del data['candidate_proof']
        issue = action in READ_ACTIONS and not member.token and data.pop('read_session', False)
        status, result = await self.admit(member.handle, action, data, member.key, request, token=member.token)
        if issue and status == 200:
            result = result | self.sessions.issue(member.handle)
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
