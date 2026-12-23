"""Small HTTP/1 adapter for the isolated preview, with bounded sequential reuse."""

import asyncio
from http import HTTPStatus
from http.client import HTTPMessage
import re
import sys

IO_TIMEOUT = 10
MAX_CONNECTIONS = 128
MAX_REQUESTS = 32


def parse_head(raw):
    # Only origin-form requests and unfolded fields. Preserve duplicate headers
    # for the application's Host, Origin and body framing checks.
    line, *fields = raw[:-4].decode('latin-1').split('\r\n')
    request = re.fullmatch(r'([A-Z]+) (/[!-~]*) HTTP/(1\.[01])', line)
    if not request or len(fields) > 100:
        raise ValueError('invalid request')
    headers = HTTPMessage()
    for field in fields:
        if not re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+:[\t -~\x80-\xff]*", field):
            raise ValueError('invalid header')
        name, value = field.split(':', 1)
        headers[name] = value.strip(' \t')
    method, path, version = request.groups()
    return method, path, headers, version


def reusable(method, path, headers, version):
    if version != '1.1' or 'Transfer-Encoding' in headers or 'Expect' in headers:
        return False
    if [v.lower() for v in headers.get_all('Connection', [])] not in ([], ['keep-alive']):
        return False
    # A successful /v1/ POST consumed exactly one validated Content-Length.
    # GET never reads a body, and ordinary encrypted RPC remains single-request.
    if method == 'GET':
        return 'Content-Length' not in headers
    return method == 'POST' and (path.startswith('/v1/') or (path == '/rpc' and 'Yonder-Relay' in headers))


async def read_body(reader, size):
    async with asyncio.timeout(IO_TIMEOUT):
        return await reader.readexactly(size)


async def respond(writer, status, mime, body, keep_alive):
    connection = 'keep-alive' if keep_alive else 'close'
    head = (f'HTTP/1.1 {status} {HTTPStatus(status).phrase}\r\n'
            f'Content-Type: {mime}\r\n'
            f'Content-Length: {len(body)}\r\n'
            f'Connection: {connection}\r\n'
            'Cache-Control: no-store\r\n'
            'X-Content-Type-Options: nosniff\r\n'
            'Referrer-Policy: same-origin\r\n'
            "Content-Security-Policy: default-src 'self'; object-src 'none'; "
            "base-uri 'none'; frame-ancestors 'none'; form-action 'none'\r\n\r\n")
    async with asyncio.timeout(IO_TIMEOUT):
        writer.write(head.encode('ascii'))
        writer.write(body)
        await writer.drain()
        if not keep_alive:
            writer.close()
            await writer.wait_closed()


class Connections:
    def __init__(self, dispatch):
        self.dispatch = dispatch
        self.active = set()
        self.stopping = False

    def stop(self):
        self.stopping = True
        for task in self.active:
            task.cancel()

    async def __call__(self, reader, writer):
        if self.stopping or len(self.active) >= MAX_CONNECTIONS:
            writer.close()
            return
        peer = writer.get_extra_info('peername')
        if not peer:
            writer.close()
            return
        task = asyncio.current_task()
        self.active.add(task)
        try:
            for count in range(1, MAX_REQUESTS + 1):
                keep_alive = False
                try:
                    async with asyncio.timeout(IO_TIMEOUT):
                        raw = await reader.readuntil(b'\r\n\r\n')
                    method, path, headers, version = parse_head(raw)
                except (ValueError, asyncio.LimitOverrunError):
                    response = 400, 'text/plain', b'Bad request'
                else:
                    response = await self.dispatch(method, path, headers, reader, peer[0])
                    keep_alive = (response[0] == 200 and count < MAX_REQUESTS and
                                  reusable(method, path, headers, version))
                await respond(writer, *response, keep_alive)
                if not keep_alive:
                    break
        except (ConnectionError, TimeoutError, asyncio.IncompleteReadError):
            pass  # a disconnected client can replay a receipt
        except Exception as err:
            # Never log request lines, headers, or bodies.
            print('connection error:', type(err).__name__, file=sys.stderr)
        finally:
            self.active.remove(task)
            writer.transport.abort()  # also discard pending output on timeout
