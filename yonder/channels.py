"""Admission and lifetime of ephemeral relay streams, independent of HTTP routing."""

import asyncio
from dataclasses import dataclass
import ssl
from time import monotonic

from . import relay_stream
from .common import RELAY_KEY, rpc_body_size
from .httpd import BINARY, read_body
from .limits import RATE_LIMITED, Buckets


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
    def __init__(self, outcome):
        self.outcome = outcome
        self.relay_limits = Buckets(48, 16)
        self.relay_active = {}
        self.channels = {}
        self.stream_addresses = Buckets(1024, 512)
        self.stream_work = Buckets(512, 256)
        self.stream_bytes = Buckets(8 << 20, 4 << 20)

    async def admit(self, handle, data, key, channel=None):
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
                    reply = await self.admit(channel.handle, data, RELAY_KEY, channel)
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
