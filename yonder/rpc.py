"""One-use encrypted RPC frames. No HTTP, credential storage or business logic."""

from collections import OrderedDict
import json
import os
from threading import Lock
import time

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .common import MAX_BODY, encode, unique_fields
from .sealed import suite

REQUEST = b'yonder:rpc:v1:request:'
RESPONSE = b'yonder:rpc:v1:response:'
MAX_FRAME = MAX_BODY + 9216  # HPKE envelope plus member public key and signature
MAX_REPLY = 2**21
MAX_CHALLENGES = 4096
CHALLENGE_TTL = 60


def pack(public, challenge, proof, action, data, key):
    if len(challenge) != 32:
        raise ValueError('invalid challenge')
    if len(encode(data)) > MAX_BODY:
        raise ValueError('request too large')
    reply_key = AESGCM.generate_key(bit_length=256)
    message = reply_key + encode([proof, action, data, key])
    frame = challenge + suite().encrypt(message, public, REQUEST + challenge)
    if len(frame) > MAX_FRAME:
        raise ValueError('request too large')
    return frame, reply_key


def reply(reply_key, challenge, status, result):
    payload = encode([status, result])
    if len(payload) + 28 > MAX_REPLY:  # 12-byte nonce and 16-byte tag
        payload = encode([500, {'error': 'reply_too_large', 'hint': 'check outcome; retry same key/input'}])
    nonce = os.urandom(12)
    return nonce + AESGCM(reply_key).encrypt(nonce, payload, RESPONSE + challenge)


def unpack(reply_key, challenge, frame):
    if not 28 <= len(frame) <= MAX_REPLY:
        raise ValueError('invalid reply size')
    try:
        payload = AESGCM(reply_key).decrypt(frame[:12], frame[12:], RESPONSE + challenge)
    except InvalidTag:
        raise ValueError('invalid reply') from None
    status, result = json.loads(payload)
    if type(status) is not int or not isinstance(result, dict):
        raise ValueError('invalid reply format')
    return status, result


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

    def receive(self, frame):
        if not 32 < len(frame) <= MAX_FRAME:
            raise ValueError('invalid frame size')
        challenge = frame[:32]
        self.consume(challenge)
        try:
            message = suite().decrypt(frame[32:], self.private, REQUEST + challenge)
        except InvalidTag:
            raise ValueError('invalid request') from None
        fields = json.loads(message[32:].decode(), object_pairs_hook=unique_fields)
        if not isinstance(fields, list) or len(fields) != 4:
            raise ValueError('invalid field count')
        proof, action, data, key = fields
        if not all(isinstance(s, str) for s in (proof, action, key)) or not isinstance(data, dict):
            raise ValueError('invalid request format')
        if len(encode(data)) > MAX_BODY:
            raise ValueError('request too large')
        return message[:32], challenge, proof, action, data, key
