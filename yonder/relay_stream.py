"""One TLS 1.3 stream per relay direction. HTTP carries opaque records, not TLS state."""
import json
import secrets
import ssl

from cryptography.hazmat.primitives.asymmetric.mlkem import MLKEM768PublicKey

from .common import RELAY_BLOCK, encode, unique_fields
from .identity import b64, unpack
from .sealed import suite

HEADER = 'Yonder-Relay'
RECORD_PAYLOAD = 4 * ((RELAY_BLOCK + 2) // 3) + 2048  # base64 relay block and control fields
LIMIT = RECORD_PAYLOAD + 4096  # TLS record overhead and handshake
INFO = b'yonder:relay:tls13:psk:'
OPERATIONS = ('push', 'probe', 'pull')


class Stream:
    def __init__(self, key):
        # External PSK only. No certificates, tickets, early data or TLS resumption.
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_3
        ctx.num_tickets = 0
        ctx.set_psk_server_callback(lambda identity: key if identity == 'relay' else b'')
        self.incoming = ssl.MemoryBIO()
        self.outgoing = ssl.MemoryBIO()
        self.tls = ctx.wrap_bio(self.incoming, self.outgoing, server_side=True)

    def hello(self, records=b''):
        self.incoming.write(records)
        try:
            self.tls.do_handshake()
        except ssl.SSLWantReadError:
            if self.outgoing.pending:
                return self.outgoing.read()
        raise ValueError('expected a TLS hello')

    def send(self, value):
        raw = encode(value) + b'\n'
        if len(raw) > RECORD_PAYLOAD or self.tls.write(raw) != len(raw):
            raise ValueError('invalid relay frame')
        return self.outgoing.read()

    def receive(self, records):
        self.incoming.write(records)
        self.tls.do_handshake()
        raw = bytearray()
        while self.incoming.pending or self.tls.pending():
            part = self.tls.read(RECORD_PAYLOAD)
            if not part or len(raw) + len(part) > RECORD_PAYLOAD:
                raise ValueError('invalid relay frame')
            raw.extend(part)
        # Only execute a complete, authenticated message, even on a truncated HTTP body.
        if not raw.endswith(b'\n') or raw.count(b'\n') != 1:
            raise ValueError('incomplete relay frame')
        return json.loads(raw.decode(), object_pairs_hook=unique_fields)


def accept(public):
    # The fresh return key was signed with the first operation. Even on loopback
    # the TLS secret is never a bearer value visible in an HTTP response.
    recipient = MLKEM768PublicKey.from_public_bytes(unpack(public, 1184))
    name, key = secrets.token_hex(16), secrets.token_bytes(32)
    wrapped = suite().encrypt(key, recipient, INFO + name.encode())
    return Stream(key), dict(name=name, wrapped=b64(wrapped))
