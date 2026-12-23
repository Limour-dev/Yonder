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
IDLE = 60  # Release a stalled socket's descriptor and reserved buffers, not a text length limit.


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

    def check(self, request):
        path = request.url.path.encode()
        if request.scope.get('raw_path', path) != path or request.query_params:
            raise Problem('not_found', 'use the operation path without a query', 404)
        node = request.app.state.endpoints
        headers = request.headers
        address, trusted = node.source(request)
        request.state.address = address
        if self.encrypted:
            if 'Origin' in headers or 'Authorization' in headers:
                raise Problem('forbidden', 'encrypted endpoint only', 403)
        elif not allowed_origin(headers, trusted):
            raise Problem('forbidden', 'invalid origin', 403)
        if any(len(headers.getlist(name)) > 1 for name in ('Authorization', 'Idempotency-Key', 'Content-Type',
                                                            relay_stream.HEADER, 'Content-Length', 'X-Forwarded-Proto')):
            raise Problem('invalid_request', 'ambiguous headers')
        if 'Transfer-Encoding' in headers or 'Content-Encoding' in headers:
            raise Problem('invalid_request', 'use untransformed bytes and Content-Length')
        length = headers.get('Content-Length', '')
        if not re.fullmatch('[0-9]{1,19}', length):
            raise Problem('length_required', 'supply Content-Length', 411)
        request.state.size = int(length)

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http' or scope['method'] not in ('POST', 'PUT'):
            return await self.app(scope, receive, send)
        try:
            request = Request(scope)
            self.check(request)
        except Problem as exc:
            return await JSONResponse(contract.error_payload(exc), exc.status)(scope, receive, send)
        cost = received = 0

        def claim(amount):
            nonlocal cost
            if amount + self.reserved > memory_budget():
                raise Problem('resource_unavailable', 'insufficient parsing memory; stream originals', 503)
            cost += amount
            self.reserved += amount

        def reserve(block, opaque=False):
            # Decoded Unicode, canonical signing bytes and validation buffers. Dense
            # structures also allocate Python containers, keys and validation paths.
            # HPKE hides density, so reserve for dense input until decryption.
            entries = len(block) // 2 if opaque else sum(block.count(c) for c in b',:[{')
            claim(len(block) * 10 + entries * 256)

        request.state.claim = claim
        request.state.reserve = reserve
        try:
            complete = False

            async def timed_receive():
                nonlocal complete, received
                if complete:
                    return await receive()  # Long polls and downloads only watch for disconnects.
                # Only stalled sockets time out; there is no total transfer deadline.
                async with asyncio.timeout(IDLE):
                    message = await receive()
                complete = not message.get('more_body', False)
                if message['type'] == 'http.request':
                    received += len(message.get('body', b''))
                    if received > request.state.size or (complete and received != request.state.size):
                        raise Problem('invalid_size', 'check Content-Length')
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
            async with asyncio.timeout(IDLE):
                await send(message)

        await self.app(scope, receive, secure)
