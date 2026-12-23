"""One TLS 1.3 stream per relay direction. HTTP carries opaque records, not TLS state."""
import json
import ssl

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.asymmetric.mlkem import MLKEM768PrivateKey

from .common import MAX_BODY, encode, unique_fields
from .identity import b64, unpack
from .sealed import suite
from .api_generated import (RELAY_HEADER as HEADER, RELAY_INFO as INFO, RELAY_LIMIT as LIMIT,
                            STREAM_OPERATIONS as OPERATIONS)


class Stream:
    def __init__(self, key):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_3
        ctx.check_hostname = False
        # Keep CERT_REQUIRED with an empty trust store: a peer cannot switch
        # to certificate authentication instead of proving the external PSK.
        ctx.set_psk_client_callback(lambda hint: ('relay', key))
        self.incoming = ssl.MemoryBIO()
        self.outgoing = ssl.MemoryBIO()
        self.tls = ctx.wrap_bio(self.incoming, self.outgoing)

    def hello(self, records=b''):
        self.incoming.write(records)
        try:
            self.tls.do_handshake()
        except ssl.SSLWantReadError:
            if self.outgoing.pending:
                return self.outgoing.read()
        raise ValueError('expected a TLS hello')

    def finish_handshake(self, records):
        self.incoming.write(records)
        self.tls.do_handshake()
        if self.tls.getpeercert(binary_form=True) is not None:
            raise ValueError('expected PSK authentication')

    def send(self, value):
        raw = encode(value) + b'\n'
        if len(raw) > MAX_BODY or self.tls.write(raw) != len(raw):
            raise ValueError('invalid relay frame')
        return self.outgoing.read()

    def receive(self, records):
        self.incoming.write(records)
        self.tls.do_handshake()
        raw = bytearray()
        while self.incoming.pending or self.tls.pending():
            part = self.tls.read(MAX_BODY)
            if not part or len(raw) + len(part) > MAX_BODY:
                raise ValueError('invalid relay frame')
            raw.extend(part)
        # Only execute a complete, authenticated message, even on a truncated HTTP body.
        if not raw.endswith(b'\n') or raw.count(b'\n') != 1:
            raise ValueError('incomplete relay frame')
        return json.loads(raw.decode(), object_pairs_hook=unique_fields)


def offer():
    if not getattr(ssl, 'HAS_PSK', False):
        raise ValueError('TLS PSK support required')
    private = MLKEM768PrivateKey.generate()
    return private, b64(private.public_key().public_bytes_raw())


def connect(private, reply):
    name = reply['name']
    if not isinstance(name, str) or len(name) != 32 or not name.isalnum() or not name.isascii():
        raise ValueError('invalid stream name')
    try:
        key = suite().decrypt(unpack(reply['wrapped'], 1088 + 32 + 16), private, INFO + name.encode())
    except InvalidTag:
        raise ValueError('invalid stream key') from None
    return name, Stream(key)
