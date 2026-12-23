"""One-use encrypted RPC frames. No HTTP, credential storage or business logic."""

from collections import OrderedDict
import json
import os
from threading import Lock
import time

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .common import encode, unique_fields
from .sealed import suite

REQUEST = b'yonder:rpc:v1:request:'
RESPONSE = b'yonder:rpc:v1:response:'
UPLOAD = b'yonder:rpc:upload:'
DOWNLOAD = b'yonder:rpc:download:'
MAX_CHALLENGES = 4096
CHALLENGE_TTL = 60


def reply(reply_key, challenge, status, result):
    payload = encode([status, result])
    nonce = os.urandom(12)
    return nonce + AESGCM(reply_key).encrypt(nonce, payload, RESPONSE + challenge)


class Challenges:
    """Single-process challenge pool shared by the two transport implementations."""

    def __init__(self):
        self.lock = Lock()
        self.pending = OrderedDict()

    def challenge(self):
        with self.lock:
            now = time.monotonic()
            # Equal TTLs keep insertion order identical to expiry order.
            while self.pending and next(iter(self.pending.values())) <= now:
                self.pending.popitem(last=False)
            if len(self.pending) >= MAX_CHALLENGES:
                return None  # refuse new work rather than evict an in-flight request
            value = os.urandom(32)
            self.pending[value] = now + CHALLENGE_TTL
            return value

    def consume(self, challenge):
        with self.lock:
            if self.pending.pop(challenge, 0) <= time.monotonic():
                raise ValueError('unknown or expired challenge')


class Receiver(Challenges):
    def __init__(self, private):
        super().__init__()
        self.private = private

    def receive(self, frame, *, upload=False):
        challenge = frame[:32]
        self.consume(challenge)
        try:
            info = (UPLOAD if upload else REQUEST) + challenge
            message = suite().decrypt(frame[32:], self.private, info)
        except InvalidTag:
            raise ValueError('invalid request') from None
        payload = message[32:]
        decryptor = None
        if upload:
            # Detached GCM tag inside the authenticated HPKE envelope. No
            # provisional plaintext is acted on until finalize() succeeds.
            decryptor = Cipher(algorithms.AES256(payload[:32]), modes.GCM(payload[32:44], payload[44:60])).decryptor()
            decryptor.authenticate_additional_data(info)
            payload = payload[60:]
        fields = json.loads(payload.decode(), object_pairs_hook=unique_fields)
        if not isinstance(fields, list) or len(fields) != 4:
            raise ValueError('invalid field count')
        proof, action, data, key = fields
        if not all(isinstance(s, str) for s in (proof, action, key)) or not isinstance(data, dict):
            raise ValueError('invalid request format')
        return message[:32], challenge, proof, action, data, key, decryptor


async def encrypt_original(source, key, challenge):
    nonce = os.urandom(12)
    encryptor = Cipher(algorithms.AES256(key), modes.GCM(nonce)).encryptor()
    encryptor.authenticate_additional_data(DOWNLOAD + challenge)
    yield nonce
    async for block in source:
        yield encryptor.update(block)
    yield encryptor.finalize() + encryptor.tag
