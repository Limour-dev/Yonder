"""HTTP and encrypted RPC admission. The node supplies execution and commit notifications."""

import asyncio
from dataclasses import dataclass
import re

from pydantic import ValidationError

from . import contract, rpc, relay_stream
from .channels import Channels
from .common import MAX_BODY, WRITES, rpc_body_size
from .domains import BY_ACTION
from .frames import decode_json, reply_page
from .httpd import WEB_ORIGIN_PATTERN, read_body
from .identity import KEY_CHANGES, verify_request
from .limits import RATE_LIMITED, Buckets, client_address
from .responses import response_model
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

    async def binary_input(self, action, request):
        """Check framing, source and budgets before FastAPI can buffer any bytes."""
        headers = request.headers
        address, trusted = self.source(request)
        if action in ('relay-stream', 'rpc-stream'):
            if not self.streams.stream_addresses.allow(address):
                raise Problem('rate_limited', 'retry later', 429)
            allowed = 'Origin' not in headers if action == 'rpc-stream' else allowed_origin(headers, trusted)
            if not allowed:
                raise Problem('forbidden', 'invalid origin', 403)
            [name] = headers.getlist(relay_stream.HEADER)
            size = rpc_body_size(headers, relay_stream.LIMIT)
            if not self.streams.available(name):
                raise Problem('gone', 'reopen stream', 410)
        else:
            budget = self.challenge_limits if action == 'rpc-challenge' else self.request_limits
            if not budget.allow(address):
                raise Problem('rate_limited', 'retry later', 429)
            if 'Origin' in headers or relay_stream.HEADER in headers:
                raise ValueError('invalid RPC')
            size = rpc_body_size(headers, 0 if action == 'rpc-challenge' else rpc.MAX_FRAME)
        return await read_body(request, size)

    async def encrypted_post(self, frame, reader):
        try:
            reply_key, challenge, proof, action, data, key = await asyncio.to_thread(self.receiver.receive, frame)
            handle = await asyncio.to_thread(verify_request, proof, challenge.hex(), action, data, key)
        except (ValueError, RecursionError, TypeError, OSError, asyncio.IncompleteReadError):
            return 400, b''
        status, result = await self.rpc_operation(action, reader, data, Member(handle, key))
        return 200, await asyncio.to_thread(rpc.reply, reply_key, challenge, status, result)

    async def rpc_operation(self, action, reader, data, member):
        """The decrypted operation has the same contract as a signed JSON route."""
        if action not in BY_ACTION:
            return 404, {'error': 'unknown_action', 'hint': 'check the action name'}
        try:
            contract.adapter(contract.key_type(action)).validate_python(member.key)
        except ValidationError:
            return 400, {'error': 'invalid_key', 'hint': 'check the operation key'}
        try:
            data = contract.adapter(contract.request_model(action)).validate_python(data)
        except ValidationError:
            return 400, contract.INVALID_FIELDS
        try:
            result = await self.member_post(action, reader, data, member)
        except Problem as exc:
            return exc.status, contract.error_payload(exc)
        try:
            return 200, contract.adapter(response_model(action)).validate_python(result)
        except ValidationError:
            return 500, contract.INVALID_RESPONSE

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
            handle = await asyncio.to_thread(verify_request, auth, nonce, action, data, key)
            return Member(handle, key)
        except ValueError:
            raise Problem('unauthorized', 'expected signed member request', 401) from None

    async def member_post(self, action, request, data, member):
        if action in KEY_CHANGES:
            del data['candidate_proof']  # Never persist or hash randomized signatures.
        issue = data.pop('read_session', False)
        if issue and (member.token or self.receiver is not None):
            raise Problem('invalid_fields', 'request a session on a signed JSON read')
        status, result = await self.admit(member.handle, action, data, member.key, request, token=member.token)
        if status != 200:
            # Additional FastAPI response models are documentation only. Validate
            # the failure before exposing any of it to HTTP or encrypted callers.
            try:
                error = contract.Error.model_validate(result)
            except ValidationError:
                raise Problem(contract.INVALID_RESPONSE['error'], contract.INVALID_RESPONSE['hint'], 500) from None
            raise Problem(error.error, error.hint, status)
        return result | self.sessions.issue(member.handle) if issue else result

    async def admit(self, handle, action, data, key, reader, *, token=None):
        if action == 'relay':
            return await self.streams.admit(handle, data, key)
        budget = self.write_limits if action in WRITES else self.read_limits
        if not budget.allow(handle):
            return 429, RATE_LIMITED
        if 'packet' in data:
            try:
                data = await self.receive_packet(handle, action, data, key)
            except Problem as err:
                return err.status, {'error': err.code, 'hint': err.hint}
            except (OSError, MemoryError):
                return 503, {'error': 'resource_unavailable', 'hint': 'check storage; retry same input'}
            if type(data) is int:
                return 200, {'packet_offset': data}
        cursor = data.pop('reply_cursor', None)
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
