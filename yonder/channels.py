"""Admission and lifetime of ephemeral relay streams, independent of HTTP routing."""

import asyncio
from dataclasses import dataclass
import ssl
from time import monotonic

from . import relay_stream
from . import contract
from .domains import OPERATIONS
from pydantic import ValidationError
from .common import RELAY_KEY
from .limits import RATE_LIMITED, Buckets
from .store import Problem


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


class Channels:
    def __init__(self, outcome, capacity):
        # Ticket lifetimes are bounded even when the peer never finishes TLS.
        # Leave the majority of writer slots for non-relay requests.
        self.capacity = capacity
        self.concurrent = max(2, capacity // 4)
        self.outcome = outcome
        self.relay_limits = Buckets(48, 16)
        self.relay_active = {}
        self.channels = {}
        self.stream_addresses = Buckets(1024, 512)
        self.stream_work = Buckets(512, 256)
        self.stream_bytes = Buckets(8 << 20, 4 << 20)

    async def admit(self, handle, data, key, channel=None):
        if (sum(self.relay_active.values()) >= self.concurrent or
                self.relay_active.get(handle, 0) >= max(1, self.concurrent // 8) or
                not (self.stream_work if channel else self.relay_limits).allow(handle)):
            return 429, RATE_LIMITED
        self.relay_active[handle] = self.relay_active.get(handle, 0) + 1
        try:
            return await self.relay_operation(handle, data, key, channel)
        finally:
            self.relay_active[handle] -= 1
            if not self.relay_active[handle]:
                del self.relay_active[handle]

    def expire_channels(self, transfer=None):
        now = monotonic()
        for name, channel in list(self.channels.items()):
            if channel.expires <= now or channel.transfer == transfer:
                del self.channels[name]

    def available(self, name):
        channel = self.channels.get(name)
        return channel is not None and channel.expires > monotonic()

    async def stream_post(self, name, records):
        try:
            # Admission happened before the await that read the frame.
            if not self.available(name):
                return 410, b''
            channel = self.channels[name]
            if channel.busy:
                return 409, b''
            channel.busy = True
            try:
                stream = channel.stream
                if channel.handshake:
                    response = stream.hello(records)
                    channel.handshake = False
                else:
                    try:
                        data = contract.adapter(OPERATIONS['relay'].domain_input).validate_python(stream.receive(records))
                    except ValidationError:
                        raise ValueError('invalid control') from None
                    if not channel.permits(data):
                        raise ValueError('wrong relay direction or binding')
                    reply = await self.admit(channel.handle, data, RELAY_KEY, channel)
                    status, result = reply
                    if status != 200:
                        reply = status, contract.error_payload(Problem(result['error'], result.get('hint'), status))
                    else:
                        reply = status, contract.adapter(OPERATIONS['relay'].result).validate_python(result)
                    response = stream.send(reply)
                channel.expires = monotonic() + 30
                return 200, response
            except BaseException:
                self.channels.pop(name, None)
                raise
            finally:
                channel.busy = False
        except (ValueError, RecursionError, TypeError, ssl.SSLError, asyncio.IncompleteReadError):
            return 400, b''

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
        try:
            result = await self.outcome(handle, 'relay', data, key)
        except Problem as exc:
            return exc.status, {'error': exc.code, 'hint': exc.hint}
        if data.get('operation') in ('complete', 'revoke', 'abort'):
            self.expire_channels(data['transfer'])
        if not charge(result.get('block')):
            # An offer is not an acknowledgement: retrying this offset is safe.
            return 429, RATE_LIMITED
        if opening:
            now = monotonic()
            transfer = result['transfer'] if op == 'create' else data['transfer']
            download = op in ('claim', 'pull')
            # One slot per transfer direction, replaced on reauthentication.
            for name, old in list(self.channels.items()):
                if old.expires <= now or (old.transfer == transfer and old.download == download):
                    del self.channels[name]
            if len(self.channels) >= self.capacity:
                return 429, RATE_LIMITED
            self.channels[ticket['name']] = Channel(handle, transfer, data['secret'], download, stream, now + 30)
            result = result | dict(stream=ticket)
        return 200, result
