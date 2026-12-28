"""Signed HTTP requests shared by the member CLI and the field trial collector."""

from base64 import b64encode
from tempfile import TemporaryFile
from contextlib import closing, contextmanager, ExitStack
import errno
from http.client import HTTPConnection, HTTPSConnection, HTTPException, IncompleteRead
from ipaddress import ip_address
import json
import re
from secrets import token_hex
from socket import EAI_AGAIN, gaierror
from ssl import SSLEOFError, SSLError
from time import monotonic
from urllib.parse import unquote_to_bytes, urlsplit
from urllib.request import getproxies_environment, proxy_bypass_environment

from . import rpc, relay_stream
from .api_generated import AUTH_HEADER, KEY_HEADER, ORIGINAL_HEADER, PATHS
from .common import BLOCK, encode, rpc_body_size, unique_fields
from .secret_files import read_input, require_memory
from .identity import signed_data


def read_rpc_body(headers, stream, limit):
    size = rpc_body_size(headers, limit)
    require_memory(size)
    body = stream.read(size)
    if len(body) != size:
        raise IncompleteRead(b'', size - len(body))
    return body


def parse_origin(url):
    origin = urlsplit(url)
    if (origin.scheme not in ('http', 'https') or not origin.hostname or origin.port == 0
            or origin.path not in ('', '/') or re.search(r'[\x00-\x20\x7f?#]', url)
            or not re.fullmatch(r'(?:[a-zA-Z0-9.-]+|\[[a-fA-F0-9:]+\])(?::[0-9]{1,5})?', origin.netloc)):
        raise ValueError('expected HTTP(S) origin')
    return origin


class TransportError(ValueError):
    """Only expose the connection category and exception type, never proxy responses or URLs."""

    def __init__(self, connection, cause):
        self.connection = connection
        self.reason = type(cause).__name__
        # RemoteDisconnected is a ConnectionResetError. Never classify by exception text.
        self.transient = isinstance(cause, (TimeoutError, ConnectionResetError, ConnectionAbortedError,
                                             BrokenPipeError, IncompleteRead, SSLEOFError))
        # Only an in-progress relay opts into waiting for a missing route. Do not
        # broaden read retries or classify TLS and permanent DNS errors as offline.
        self.offline = (isinstance(cause, ConnectionRefusedError) or
                        isinstance(cause, gaierror) and cause.errno == EAI_AGAIN or
                        type(cause) is OSError and cause.errno in (errno.ENETDOWN, errno.ENETUNREACH,
                                                                   errno.EHOSTUNREACH, errno.ENETRESET))
        super().__init__(connection + ': ' + self.reason)


def check_gateway(response):
    # A proxy's HTML (including on challenge and encrypted routes) is never guild data.
    if response.status in (502, 504) or (response.status >= 400 and
                                         response.headers.get_content_type() != 'application/json'):
        error = TransportError('gateway', HTTPException())
        error.reason = f'HTTP {response.status}'
        error.transient = response.status in (502, 503, 504)
        raise error

def _https_proxy(origin):
    proxies = getproxies_environment()
    proxy = proxies.get('https')
    host = origin.hostname.rstrip('.')
    if not proxy or host == 'localhost' or host.endswith('.localhost'):
        return None
    # Never resolve the guild locally to decide whether to use the proxy.
    try:
        address = ip_address(host)
    except ValueError:
        pass
    else:
        if address.is_loopback or (address.version == 6 and address.ipv4_mapped and address.ipv4_mapped.is_loopback):
            return None
    authority = f'[{host}]' if ':' in host else host
    if proxy_bypass_environment(f'{authority}:{origin.port or 443}', proxies):
        return None
    return proxy


def _tunnel(origin, value, timeout):
    try:
        proxy = urlsplit(value if '://' in value else 'http://' + value)
        if (proxy.scheme != 'http' or not proxy.hostname or proxy.port == 0
                or proxy.path not in ('', '/') or re.search(r'[\x00-\x20\x7f?#]', value)):
            raise ValueError('expected HTTP CONNECT proxy')
        headers = {}
        if proxy.username is not None:
            credentials = unquote_to_bytes(proxy.username) + b':' + unquote_to_bytes(proxy.password or '')
            headers['Proxy-Authorization'] = 'Basic ' + b64encode(credentials).decode('ascii')
        # HTTPSConnection uses the tunnel target for TLS SNI and certificate verification.
        connection = HTTPSConnection(proxy.hostname, proxy.port or 80, timeout=timeout)
        connection.set_tunnel(origin.hostname, origin.port or 443, headers=headers)
        return connection
    except ValueError as err:
        raise TransportError('proxy', err) from None


@contextmanager
def _connection(origin, port=None, timeout=15):
    proxy = _https_proxy(origin) if origin and origin.scheme == 'https' else None
    try:
        if proxy:
            connection = _tunnel(origin, proxy, timeout)
        elif origin is None:
            connection = HTTPConnection('127.0.0.1', port, timeout=timeout)
        else:
            cls = HTTPSConnection if origin.scheme == 'https' else HTTPConnection
            connection = cls(origin.hostname, origin.port, timeout=timeout)
        with closing(connection):
            yield connection
    except SSLError as err:
        raise TransportError('tls', err) from None
    except (OSError, HTTPException) as err:
        raise TransportError('proxy' if proxy else 'direct', err) from None


def remaining(deadline):
    seconds = deadline - monotonic()
    if seconds <= 0:
        raise TransportError('direct', TimeoutError())
    return seconds


def multipart(metadata, source, *, encrypted=False):
    """Length-delimited multipart, streaming the exact bytes covered by the proof."""
    boundary = token_hex(24)

    def part(name, media):
        return (f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; filename="{name}"\r\n'
                f'Content-Type: {media}\r\n\r\n').encode('ascii')

    binary = 'application/octet-stream'
    prefix = (part('metadata', binary if encrypted else 'application/json') + metadata + b'\r\n' +
              part('original', binary if encrypted else 'text/plain'))
    suffix = f'\r\n--{boundary}--\r\n'.encode('ascii')
    length = len(prefix) + source.seek(0, 2) + len(suffix)
    source.seek(0)

    def chunks():
        yield prefix
        while block := source.read(BLOCK):
            yield block
        yield suffix

    return chunks(), {'Content-Type': f'multipart/form-data; boundary={boundary}', 'Content-Length': str(length)}


def site_headers(origin):
    if origin.scheme != 'https':
        raise ValueError('HTTPS required for remote signed requests')
    host = f'[{origin.hostname}]' if ':' in origin.hostname else origin.hostname
    if origin.port not in (None, 443):
        host += f':{origin.port}'
    return {'Host': host, 'Origin': 'https://' + host}


class RelayLink:
    """A lost response discards both TLS sequence spaces, not the logical claim."""
    def __init__(self, signed, origin, port, encrypted):
        self.signed, self.origin, self.port = signed, origin, port
        self.path = PATHS['rpc-stream' if encrypted else 'relay-stream']
        self.headers = {} if encrypted or origin is None else site_headers(origin)
        self.stack = ExitStack()
        self.stream = None

    def close(self):
        self.stack.close()
        self.stream = None

    def post(self, records, deadline):
        connection = self.connection
        connection.timeout = remaining(deadline)
        if connection.sock is not None:
            connection.sock.settimeout(connection.timeout)
        headers = self.headers | {'Content-Type': 'application/octet-stream', relay_stream.HEADER: self.name}
        connection.request('POST', self.path, records, headers)
        response = connection.getresponse()
        if response.status in (409, 410, 429):
            raise ConnectionResetError
        if response.status != 200:
            raise ValueError('invalid relay stream')
        return read_rpc_body(response.headers, response, relay_stream.LIMIT)

    def __call__(self, data, timeout):
        if data['operation'] not in relay_stream.OPERATIONS:
            self.close()
            if data['operation'] not in ('create', 'claim'):
                return self.signed(data, timeout)
        if self.stream is None:
            private, public = relay_stream.offer()
            status, result = self.signed(data | dict(stream_key=public), timeout)
            if status == 200:
                self.name, self.stream = relay_stream.connect(private, result.pop('stream'))
                self.connection = None
            return status, result
        deadline = monotonic() + timeout
        try:
            if self.connection is None:
                self.connection = self.stack.enter_context(_connection(self.origin, self.port, timeout))
                self.stream.finish_handshake(self.post(self.stream.hello(), deadline))
            status, result = self.stream.receive(self.post(self.stream.send(data), deadline))
            if type(status) is not int or not isinstance(result, dict):
                raise ValueError('invalid relay response')
            return status, result
        except (HTTPException, OSError) as err:
            self.close()
            raise TransportError('relay', err) from None


def request(port, member, action, data, key, origin=None, *, bearer=None, timeout=15, source=None, stage=None):
    if source is not None:
        action = 'upload-' + action
    path = PATHS[action]
    deadline = monotonic() + timeout
    headers = {'Content-Type': 'application/json'}
    if origin is not None:
        headers.update(site_headers(origin))
    with _connection(origin, port, timeout) as connection, ExitStack() as responses:
        if action == 'guest-article':
            if member is not None or key or bearer:
                raise ValueError('guest reads never carry credentials')
        elif bearer is not None:
            if origin is None or action not in ('wait', 'end-session') or key:
                raise ValueError('expected an HTTPS wait session')
            headers[AUTH_HEADER] = 'Bearer ' + bearer
        else:
            connection.request('POST', PATHS['challenge'], b'{}', headers)
            response = responses.enter_context(closing(connection.getresponse()))
            check_gateway(response)
            if response.status != 200:
                raise ValueError('challenge unavailable')
            raw = response.read(1024)
            if len(raw) < 1024 and response.length:
                raise IncompleteRead(b'', response.length)
            challenge = json.loads(raw)
            if not isinstance(challenge, dict):
                raise ValueError('invalid challenge')
            data = signed_data(member, challenge.get('challenge'), action, data, key)
            headers[AUTH_HEADER] = member.authorize(challenge.get('challenge'), action, data, key)
            if key:
                headers[KEY_HEADER] = key
            # The challenge and signed operation share one socket budget, even on reconnect.
            connection.timeout = remaining(deadline)
            if connection.sock is not None:
                connection.sock.settimeout(connection.timeout)
        if source is None:
            connection.request('POST', path, encode(data), headers)
        else:
            body, form = multipart(encode(data), source)
            connection.request('PUT', path, body, headers | form)
        response = responses.enter_context(closing(connection.getresponse()))
        check_gateway(response)
        if 300 <= response.status < 400:
            raise ValueError('unexpected redirect')
        try:
            if response.status == 200 and (action.startswith('download-') or action == 'guest-article'):
                if response.headers.get_content_type() != 'text/plain':
                    raise ValueError('invalid original')
                if stage is not None:
                    while block := response.read(BLOCK):
                        stage.write(block)
                    if response.length:
                        raise IncompleteRead(b'', response.length)
                    return 200, None
                return 200, read_input(response)
            body = response.read()
        except (OSError, HTTPException):
            if response.status != 200:
                raise ValueError('incomplete error response') from None
            raise
        return response.status, json.loads(body, object_pairs_hook=unique_fields)


def encrypted_request(origin, public, member, action, data, key, *, timeout=15, source=None, stage=None):
    if source is not None:
        action = 'upload-' + action
        source.seek(0)
    deadline = monotonic() + timeout

    def exchange(path, body, *, envelope=None, limit=None):
        headers = {'Content-Type': 'application/octet-stream'}
        if envelope is not None:
            body, headers = multipart(envelope, body, encrypted=True)
        with _connection(origin, timeout=remaining(deadline)) as connection, ExitStack() as responses:
            connection.request('PUT' if envelope is not None else 'POST', PATHS[path], body, headers)
            response = responses.enter_context(closing(connection.getresponse()))
            check_gateway(response)
            if response.status != 200:
                raise ValueError('invalid RPC response')
            original = response.headers.get(ORIGINAL_HEADER) == 'true'
            if original and (limit is not None or not action.startswith('download-')):
                raise ValueError('unexpected RPC original')
            if original and stage is not None:
                size = rpc_body_size(response.headers, None)
                rpc.stage_original(reply_key, challenge, response, size, stage)
                return None, True
            return read_rpc_body(response.headers, response, limit), original

    challenge, _ = exchange('rpc-challenge', b'', limit=32)
    data = signed_data(member, challenge.hex(), action, data, key)
    proof = member.authorize(challenge.hex(), action, data, key)
    if source is None:
        frame, reply_key = rpc.pack(public, challenge, proof, action, data, key)
        response, original = exchange('rpc', frame)
    else:
        with TemporaryFile() as ciphertext:
            envelope, reply_key = rpc.pack(public, challenge, proof, action, data, key,
                                           source=source, ciphertext=ciphertext)
            response, original = exchange('rpc-upload', ciphertext, envelope=envelope)
    if original and stage is not None:
        return 200, None
    return rpc.unpack(reply_key, challenge, response, original=original)
