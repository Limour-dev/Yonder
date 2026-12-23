"""Admission before FastAPI buffers a body. No request or connection ownership."""
import asyncio
import os
from pathlib import Path
import re

from starlette.datastructures import MutableHeaders
from starlette.requests import Request
from starlette.responses import JSONResponse

from . import contract, relay_stream
from .store import Problem

WEB_ORIGIN_PATTERN = r'(?:https://(?:[a-zA-Z0-9.-]+|\[[a-fA-F0-9:]+\])|http://(?:127\.0\.0\.1|localhost))(?::[0-9]{1,5})?'
BINARY = 'application/octet-stream'


def allowed_origin(headers, trusted_proxy):
    if len(headers.getlist('Host')) != 1:
        return False
    host = headers['Host']
    origins = headers.getlist('Origin')
    if origins and (len(origins) != 1 or not re.fullmatch(WEB_ORIGIN_PATTERN, origins[0])):
        return False
    if trusted_proxy and 'X-Forwarded-Proto' in headers:
        return (bool(origins) and headers.getlist('X-Forwarded-Proto') == ['https'] and
                re.fullmatch(r'(?:[a-zA-Z0-9.-]+|\[[a-fA-F0-9:]+\])(?::[0-9]{1,5})?', host) is not None)
    return re.fullmatch(r'(127\.0\.0\.1|localhost)(:[0-9]{1,5})?', host) is not None


def memory_budget():
    # Reserve at least half the available memory for the interpreter, SQLite,
    # replies and the OS. A container may see a much larger host via sysconf.
    free = os.sysconf('SC_AVPHYS_PAGES') * os.sysconf('SC_PAGE_SIZE')
    try:
        root = Path('/sys/fs/cgroup')
        limit = int((root / 'memory.max').read_text())
        free = min(free, limit - int((root / 'memory.current').read_text()))
    except (OSError, ValueError):
        pass
    return max(0, free // 2)


class Admission:
    def __init__(self, app, encrypted):
        self.app = app
        self.encrypted = encrypted
        self.reserved = 0
        self.capacity = memory_budget()

    def check(self, request):
        node = request.app.state.endpoints
        headers = request.headers
        path = request.url.path
        address, trusted = node.source(request)
        request.state.address = address
        if self.encrypted:
            if 'Origin' in headers or 'Authorization' in headers:
                raise Problem('forbidden', 'encrypted endpoint only', 403)
        elif not allowed_origin(headers, trusted):
            raise Problem('forbidden', 'invalid origin', 403)
        stream = path in ('/rpc/stream', '/v1/relay-stream')
        challenge = path in ('/rpc/challenge', '/v1/challenge')
        budget = node.streams.stream_addresses if stream else node.challenge_limits if challenge else node.request_limits
        if not budget.allow(address):
            raise Problem('rate_limited', 'retry later', 429)
        if any(len(headers.getlist(name)) > 1 for name in ('Authorization', 'Idempotency-Key', 'Content-Type',
                                                            'Yonder-Input', 'Yonder-Envelope', relay_stream.HEADER, 'Content-Length')):
            raise Problem('invalid_request', 'ambiguous headers')
        if 'Transfer-Encoding' in headers or 'Content-Encoding' in headers:
            raise Problem('invalid_request', 'use untransformed bytes and Content-Length')
        length = headers.get('Content-Length', '')
        if not re.fullmatch('[0-9]{1,19}', length):
            raise Problem('length_required', 'supply Content-Length', 411)
        size = int(length)
        media = headers.get('Content-Type', '').partition(';')[0].strip().lower()
        upload = request.method == 'PUT'
        expected = BINARY if self.encrypted or stream else 'text/plain' if upload else 'application/json'
        if media != expected:
            raise Problem('unsupported_media_type', 'expected ' + expected, 415)
        if stream:
            if size > relay_stream.LIMIT:
                raise Problem('invalid_size', 'invalid TLS record length', 413)
            if not node.streams.available(headers.get(relay_stream.HEADER)):
                raise Problem('gone', 'reopen stream', 410)
        elif relay_stream.HEADER in headers:
            raise Problem('invalid_request', 'unexpected relay ticket')
        if upload:
            return 0  # Request.stream(), authenticated before disk reservation.
        if self.encrypted and challenge and size:
            raise Problem('invalid_request', 'send an empty body')
        # Account for dense arrays/objects, UTF-8 decoding, validation and
        # signature canonicalization, not just the raw request buffer.
        cost = size * (4 if stream else 128)
        if cost > self.capacity - self.reserved:
            raise Problem('resource_unavailable', 'insufficient parsing memory; stream originals', 503)
        return cost

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http' or scope['method'] not in ('POST', 'PUT'):
            return await self.app(scope, receive, send)
        try:
            cost = self.check(Request(scope))
        except Problem as exc:
            return await JSONResponse(contract.error_payload(exc), exc.status)(scope, receive, send)
        self.reserved += cost
        try:
            complete = False

            async def timed_receive():
                nonlocal complete
                if complete:
                    return await receive()  # Long polls and downloads only watch for disconnects.
                async with asyncio.timeout(15):
                    message = await receive()
                complete = not message.get('more_body', False)
                return message

            await self.app(scope, timed_receive, send)
        finally:
            self.reserved -= cost


class ResponseHeaders:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            return await self.app(scope, receive, send)

        async def secure(message):
            if message['type'] == 'http.response.start':
                headers = MutableHeaders(scope=message)
                headers['Cache-Control'] = 'no-store'
                headers['X-Content-Type-Options'] = 'nosniff'
                headers['Referrer-Policy'] = 'same-origin'
                csp = "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'"
                if scope['path'] == '/docs':
                    csp += "; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:"
                headers['Content-Security-Policy'] = csp
            async with asyncio.timeout(15):
                await send(message)

        await self.app(scope, receive, secure)
