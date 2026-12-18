"""Signed HTTP requests shared by the member CLI and the field trial collector."""

from base64 import b64encode
from contextlib import closing, contextmanager
from http.client import HTTPConnection, HTTPSConnection, HTTPException
from ipaddress import ip_address
import json
import re
from ssl import SSLError
from urllib.parse import unquote_to_bytes, urlsplit
from urllib.request import getproxies_environment, proxy_bypass_environment

from . import rpc
from .common import encode, read_rpc_body
from .identity import signed_data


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


def _tunnel(origin, value):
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
        connection = HTTPSConnection(proxy.hostname, proxy.port or 80, timeout=15)
        connection.set_tunnel(origin.hostname, origin.port or 443, headers=headers)
        return connection
    except ValueError as err:
        raise TransportError('proxy', err) from None


@contextmanager
def _connection(origin, port=None):
    proxy = _https_proxy(origin) if origin and origin.scheme == 'https' else None
    try:
        if proxy:
            connection = _tunnel(origin, proxy)
        elif origin is None:
            connection = HTTPConnection('127.0.0.1', port, timeout=15)
        else:
            cls = HTTPSConnection if origin.scheme == 'https' else HTTPConnection
            connection = cls(origin.hostname, origin.port, timeout=15)
        with closing(connection):
            yield connection
    except SSLError as err:
        raise TransportError('tls', err) from None
    except (OSError, HTTPException) as err:
        raise TransportError('proxy' if proxy else 'direct', err) from None


def request(port, member, action, data, key, origin=None):
    headers = {'Content-Type': 'application/json'}
    if origin is not None:
        if origin.scheme != 'https':
            raise ValueError('HTTPS required for remote signed requests')
        # Match the browser's Origin, including brackets and non-default ports.
        host = f'[{origin.hostname}]' if ':' in origin.hostname else origin.hostname
        if origin.port not in (None, 443):
            host += f':{origin.port}'
        headers.update({'Host': host, 'Origin': 'https://' + host})
    with _connection(origin, port) as connection:
        connection.request('POST', '/v1/challenge', b'{}', headers)
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError('challenge unavailable')
        challenge = json.loads(response.read(1024))
        if not isinstance(challenge, dict):
            raise ValueError('invalid challenge')
        data = signed_data(member, challenge.get('challenge'), action, data, key)
        headers['Authorization'] = member.authorize(challenge.get('challenge'), action, data, key)
        if key:
            headers['Idempotency-Key'] = key
        connection.request('POST', '/v1/' + action, encode(data), headers)
        response = connection.getresponse()
        if 300 <= response.status < 400:
            raise ValueError('unexpected redirect')
        return response.status, json.loads(response.read())


def encrypted_request(origin, public, member, action, data, key):
    def exchange(path, body, limit):
        with _connection(origin) as connection:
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
