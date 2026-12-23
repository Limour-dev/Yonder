"""One-use encrypted RPC messages. No HTTP, credential storage or business logic."""
import json
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .api_generated import DOWNLOAD, REQUEST, RESPONSE, UPLOAD
from .common import BLOCK, encode, unique_fields
from .sealed import suite


def pack(public, challenge, proof, action, data, key, *, source=None, ciphertext=None):
    if len(challenge) != 32:
        raise ValueError('invalid challenge')
    reply_key = AESGCM.generate_key(bit_length=256)
    info = (REQUEST if source is None else UPLOAD) + challenge
    header = reply_key
    if source is not None:
        # The detached tag precedes the body. Keep the encrypted bytes for this attempt only.
        secret, nonce = AESGCM.generate_key(bit_length=256), os.urandom(12)
        enc = Cipher(algorithms.AES(secret), modes.GCM(nonce)).encryptor()
        enc.authenticate_additional_data(info)
        while block := source.read(BLOCK):
            ciphertext.write(enc.update(block))
        ciphertext.write(enc.finalize())
        header += secret + nonce + enc.tag
    message = header + encode([proof, action, data, key])
    return challenge + suite().encrypt(message, public, info), reply_key


def stage_original(reply_key, challenge, stream, size, stage):
    """Untrusted plaintext stays in a private scratch file until the final tag verifies."""
    def take(count):
        raw = stream.read(count)
        if len(raw) != count:
            raise ValueError('incomplete RPC original')
        return raw

    if size < 28:
        raise ValueError('invalid reply size')
    dec = Cipher(algorithms.AES(reply_key), modes.GCM(take(12))).decryptor()
    dec.authenticate_additional_data(DOWNLOAD + challenge)
    remaining = size - 28
    while remaining:
        block = take(min(BLOCK, remaining))
        stage.write(dec.update(block))
        remaining -= len(block)
    try:
        stage.write(dec.finalize_with_tag(take(16)))
    except InvalidTag:
        raise ValueError('invalid reply') from None


def unpack(reply_key, challenge, frame, *, original=False):
    if len(frame) < 28:
        raise ValueError('invalid reply size')
    info = (DOWNLOAD if original else RESPONSE) + challenge
    try:
        payload = AESGCM(reply_key).decrypt(frame[:12], frame[12:], info)
    except InvalidTag:
        raise ValueError('invalid reply') from None
    if original:
        return 200, payload
    status, result = json.loads(payload, object_pairs_hook=unique_fields)
    if type(status) is not int or not isinstance(result, dict):
        raise ValueError('invalid reply format')
    return status, result
