"""Run Uvicorn on the node's event loop; the node owns startup and shutdown."""

import asyncio
from functools import partial

from starlette.requests import ClientDisconnect
from uvicorn import Config
from uvicorn.protocols.http.h11_impl import H11Protocol
from uvicorn.server import ServerState

# Static clients can run on any secure origin. No paths, opaque origins or userinfo.
WEB_ORIGIN_PATTERN = r'(?:https://(?:[a-zA-Z0-9.-]+|\[[a-fA-F0-9:]+\])|http://(?:127\.0\.0\.1|localhost))(?::[0-9]{1,5})?'
BINARY = 'application/octet-stream'
IO_TIMEOUT = 10
MAX_CONNECTIONS = 128
MAX_REQUESTS = 32


async def read_body(request, size):
    # The caller has checked the framing and the endpoint-specific size limit.
    body = bytearray()
    try:
        async with asyncio.timeout(IO_TIMEOUT):
            async for block in request.stream():
                if len(body) + len(block) > size:
                    raise ValueError('excess data')
                body.extend(block)
    except (ClientDisconnect, TimeoutError):
        raise ValueError('incomplete body') from None
    if len(body) != size:
        raise ValueError('incomplete body')
    return bytes(body)


class BoundedHTTP(H11Protocol):
    """Bound idle/partial headers too, before there is an ASGI request to time out."""

    def connection_made(self, transport):
        super().connection_made(transport)
        self.access_log = False
        self.remaining = MAX_REQUESTS
        self.deadline = self.loop.call_later(IO_TIMEOUT, transport.abort)
        if len(self.connections) > MAX_CONNECTIONS:
            transport.abort()

    def handle_events(self):
        previous = self.cycle
        super().handle_events()
        if self.cycle is not previous:
            self.deadline.cancel()
            self.remaining -= 1
            if not self.remaining:
                # Tell persistent clients to reconnect before sending another frame.
                self.scope['state']['close_connection'] = True

    def on_response_complete(self):
        self.deadline = self.loop.call_later(IO_TIMEOUT, self.transport.abort)
        super().on_response_complete()

    def connection_lost(self, exc):
        self.deadline.cancel()
        super().connection_lost(exc)


class Connections:
    def __init__(self, app):
        # Never trust Uvicorn's default loopback forwarding policy. The node checks
        # the actual socket peer before looking at any proxy headers.
        self.config = Config(app, http=BoundedHTTP, ws='none', lifespan='off', proxy_headers=False,
                             access_log=False, log_config=None, timeout_keep_alive=IO_TIMEOUT,
                             h11_max_incomplete_event_size=65536)
        self.state = ServerState()

    async def bind(self, host, port):
        factory = partial(BoundedHTTP, self.config, self.state, {})
        return await asyncio.get_running_loop().create_server(factory, host, port, start_serving=False)

    async def stop(self):
        for connection in self.state.connections:
            connection.transport.abort()
        for task in self.state.tasks:
            task.cancel()
        await asyncio.gather(*self.state.tasks, return_exceptions=True)
