"""Signed HTTP requests shared by the member CLI and the field trial collector."""

from secrets import randbits
from base64 import b64encode
from base64 import b64decode
from hashlib import sha256
from time import sleep
from contextlib import closing, contextmanager
import errno
from http.client import HTTPConnection, HTTPSConnection, HTTPException, IncompleteRead
from ipaddress import ip_address
import json
import re
from socket import EAI_AGAIN, gaierror
from ssl import SSLEOFError, SSLError
from time import monotonic
from urllib.parse import unquote_to_bytes, urlsplit
from urllib.request import getproxies_environment, proxy_bypass_environment

from . import rpc
from .common import MAX_BODY, encode, rpc_body_size
from .identity import KEY_CHANGES, signed_data


def read_rpc_body(headers, stream, limit):
    size = rpc_body_size(headers, limit)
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


def transfer(exchange, action, data):
    """Frame structured inputs and responses; each exchange gets a fresh proof."""
    # Pin the draw, not the permissions or the candidate rows, across reply frames.
    if action == 'list' and 'sample' in data:
        data = data | {'sample_seed': randbits(48) + 1}
    def send(values):
        raw = encode(values)
        if len(raw) <= MAX_BODY:
            return exchange(values)
        session = action == 'wait' and values.get('read_session') is True
        if session:
            raw = encode({k: v for k, v in values.items() if k != 'read_session'})
        manifest = dict(bytes=len(raw), sha256=sha256(raw).hexdigest())
        offset = 0
        while offset < len(raw):
            part = b64encode(raw[offset:offset + 45 * 1024]).decode()
            packet = dict(packet=manifest | dict(offset=offset, part=part))
            if session and offset + 45 * 1024 >= len(raw):
                packet['read_session'] = True
            if action == 'join':
                packet['invite'] = values['invite']
            status, reply = exchange(packet)
            if status == 429 and reply.get('error') == 'rate_limited':
                sleep(.25)
                status, reply = exchange(packet)
            if status != 200 or 'packet_offset' not in reply:
                return status, reply
            pos = reply['packet_offset']
            if type(pos) is not int or not offset < pos < len(raw):
                raise ValueError('incomplete input')
            offset = pos

    status, reply = send(data)
    if status != 200 or 'reply_part' not in reply:
        return status, reply
    result, raw = reply['inline'] | {k: reply[k] for k in ('access_token', 'expires_in') if k in reply}, bytearray()
    size, digest = reply['size'], reply['sha256']
    while True:
        part = b64decode(reply['reply_part'], validate=True)
        if not part or reply['offset'] != len(raw) or reply['sha256'] != digest:
            raise ValueError('incomplete response')
        raw.extend(part)
        if len(raw) >= size:
            break
        cursor = dict(fields=reply['fields'], offset=len(raw), sha256=digest)
        status, reply = send(data | {'reply_cursor': cursor})
        if status != 200:
            return status, reply
    if len(raw) != size or sha256(raw).hexdigest() != digest:
        raise ValueError('invalid response')
    return 200, result | json.loads(raw)

def request(port, member, action, data, key, origin=None, *, bearer=None, timeout=15):
    def exchange(values):
        return http_frame(port, member, action, values, key, origin, bearer, timeout)
    return exchange(data) if action in KEY_CHANGES else transfer(exchange, action, data)


def http_frame(port, member, action, data, key, origin, bearer, timeout):
    deadline = monotonic() + timeout
    headers = {'Content-Type': 'application/json'}
    if origin is not None:
        if origin.scheme != 'https':
            raise ValueError('HTTPS required for remote signed requests')
        # Match the browser's Origin, including brackets and non-default ports.
        host = f'[{origin.hostname}]' if ':' in origin.hostname else origin.hostname
        if origin.port not in (None, 443):
            host += f':{origin.port}'
        headers.update({'Host': host, 'Origin': 'https://' + host})
    with _connection(origin, port, timeout) as connection:
        if bearer is not None:
            if origin is None or action not in ('wait', 'end-session') or key:
                raise ValueError('expected an HTTPS wait session')
            headers['Authorization'] = 'Bearer ' + bearer
        else:
            connection.request('POST', '/v1/challenge', b'{}', headers)
            response = connection.getresponse()
            if response.status != 200:
                raise ValueError('challenge unavailable')
            raw = response.read(1024)
            if len(raw) < 1024 and response.length:
                raise IncompleteRead(b'', response.length)
            challenge = json.loads(raw)
            if not isinstance(challenge, dict):
                raise ValueError('invalid challenge')
            data = signed_data(member, challenge.get('challenge'), action, data, key)
            headers['Authorization'] = member.authorize(challenge.get('challenge'), action, data, key)
            if key:
                headers['Idempotency-Key'] = key
            # The challenge and signed operation share one socket budget, even on reconnect.
            connection.timeout = remaining(deadline)
            if connection.sock is not None:
                connection.sock.settimeout(connection.timeout)
        connection.request('POST', '/v1/' + action, encode(data), headers)
        response = connection.getresponse()
        if 300 <= response.status < 400:
            raise ValueError('unexpected redirect')
        try:
            body = response.read()
        except (OSError, HTTPException):
            if response.status != 200:
                raise ValueError('incomplete error response') from None
            raise
        return response.status, json.loads(body)


def encrypted_request(origin, public, member, action, data, key, *, timeout=15):
    def send(values):
        return encrypted_frame(origin, public, member, action, values, key, timeout)
    return send(data) if action in KEY_CHANGES else transfer(send, action, data)


def encrypted_frame(origin, public, member, action, data, key, timeout):
    deadline = monotonic() + timeout

    def exchange(path, body, limit):
        with _connection(origin, timeout=remaining(deadline)) as connection:
            connection.request('POST', path, body, {'Content-Type': 'application/octet-stream'})
            response = connection.getresponse()
            if response.status != 200:
                raise ValueError('invalid RPC response')
            return read_rpc_body(response.headers, response, limit)

    challenge = exchange('/rpc/challenge', b'', 32)
    data = signed_data(member, challenge.hex(), action, data, key)
    proof = member.authorize(challenge.hex(), action, data, key)
    frame, reply_key = rpc.pack(public, challenge, proof, action, data, key)
    return rpc.unpack(reply_key, challenge, exchange('/rpc', frame, rpc.MAX_REPLY))
