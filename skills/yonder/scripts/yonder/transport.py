"""Signed HTTP requests shared by the member CLI and the field trial collector."""

from http.client import HTTPConnection, HTTPSConnection
import json
import re
from urllib.parse import urlsplit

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


def request(port, member, action, data, key, origin=None):
    headers = {'Content-Type': 'application/json'}
    if origin is None:
        connection = HTTPConnection('127.0.0.1', port, timeout=15)
    else:
        connection = HTTPSConnection(origin.hostname, origin.port, timeout=15)
        # Match the browser's Origin, including brackets and non-default ports.
        host = f'[{origin.hostname}]' if ':' in origin.hostname else origin.hostname
        if origin.port not in (None, 443):
            host += f':{origin.port}'
        headers.update({'Host': host, 'Origin': 'https://' + host})
    try:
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
    finally:
        connection.close()


def encrypted_request(origin, public, member, action, data, key):
    cls = HTTPSConnection if origin.scheme == 'https' else HTTPConnection

    def exchange(path, body, limit):
        connection = cls(origin.hostname, origin.port, timeout=15)
        try:
            connection.request('POST', path, body, {'Content-Type': 'application/octet-stream'})
            response = connection.getresponse()
            if response.status != 200:
                raise ValueError('invalid RPC response')
            return read_rpc_body(response.headers, response, limit)
        finally:
            connection.close()

    challenge = exchange('/rpc/challenge', b'', 32)
    data = signed_data(member, challenge.hex(), action, data, key)
    proof = member.authorize(challenge.hex(), action, data, key)
    frame, reply_key = rpc.pack(public, challenge, proof, action, data, key)
    return rpc.unpack(reply_key, challenge, exchange('/rpc', frame, rpc.MAX_REPLY))
