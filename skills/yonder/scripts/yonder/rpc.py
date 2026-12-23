"""One-use encrypted RPC frames. No HTTP, credential storage or business logic."""

import json

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .common import MAX_BODY, MAX_REPLY, encode
from .sealed import suite

REQUEST = b'yonder:rpc:v1:request:'
RESPONSE = b'yonder:rpc:v1:response:'
MAX_FRAME = MAX_BODY + 9216  # HPKE envelope plus member public key and signature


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
