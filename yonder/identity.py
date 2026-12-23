"""Verify member proofs at the API boundary. Private credentials stay in the clients."""

import base64
import hashlib
import re

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric import mldsa

from .common import encode

PROOF_SCHEME = 'Yonder1'
SIGNATURE_DOMAIN = 'yonder:request:v1'
CANDIDATE_PREFIX = 'accept:'


def b64(raw):
    return base64.b64encode(raw).decode('ascii')


def unpack(text, size):
    raw = base64.b64decode(text, validate=True)
    if len(raw) != size or b64(raw) != text:
        raise ValueError('invalid key material')
    return raw


def fingerprint(public):
    return hashlib.sha256(public.public_bytes_raw()).hexdigest()


def message(challenge, action, data, key):
    if not isinstance(challenge, str) or not re.fullmatch('[0-9a-f]{64}', challenge):
        raise ValueError('invalid challenge')
    return encode([SIGNATURE_DOMAIN, challenge, action, key, data])


def verify(proof, challenge, action, data, key):
    try:
        scheme, nonce, public, signature = proof.split(' ')
        if scheme != PROOF_SCHEME or nonce != challenge:
            raise ValueError('wrong challenge')
        raw = unpack(public, 1952)
        verifier = mldsa.MLDSA65PublicKey.from_public_bytes(raw)
        verifier.verify(unpack(signature, 3309), message(nonce, action, data, key))
        return fingerprint(verifier)
    except (InvalidSignature, ValueError, TypeError, RecursionError):
        raise ValueError('invalid member proof') from None


KEY_CHANGES = {'rotate', 'enroll-recovery', 'recover'}


def verify_request(proof, challenge, action, data, key):
    handle = verify(proof, challenge, action, data, key)
    if action in KEY_CHANGES:
        if not isinstance(data, dict) or not isinstance(data.get('candidate_proof'), str):
            raise ValueError('missing candidate proof')
        # Verification must leave the original signed body intact for schema validation.
        data = data.copy()
        candidate = data.pop('candidate_proof')
        if verify(candidate, challenge, CANDIDATE_PREFIX + action, [handle, data], key) != data.get('new_key_hash'):
            raise ValueError('wrong candidate proof')
    return handle
