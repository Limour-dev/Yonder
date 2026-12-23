"""Shared wire vocabulary and pure codecs. No file, stream, database or service access."""

import base64
import hashlib
import json
import re

from .api_generated import (ARTICLE_RELATIONS, COMMUNICATION, DISCUSSION, ID_CURSORS, ID_PATTERN,
                            ID_ROLES as ROLE_NAMES, INVITE_ALPHABET, INVITE_PATTERN, KEY_PATTERN,
                            MAX_BODY, MAX_REPLY, MEMORY_PREFIX, OPPORTUNITY_REASONS, ORIGINAL_FIELDS, PORT,
                            READ_ACTIONS, RELAY_BLOCK, RELAY_KEY, SEALED_PREFIX, WRITES)

ORIGINAL_WRITES = frozenset(ORIGINAL_FIELDS)
REQUEST_KEY = re.compile(KEY_PATTERN)
INVITE_CODE = re.compile(INVITE_PATTERN)
ID = re.compile(ID_PATTERN)
ID_ROLES = frozenset(ROLE_NAMES)


def valid_id(value):
    return type(value) is str and ID.fullmatch(value) is not None and int(value, 16) > 0


def hex_id(value):
    return f'{value:016x}'


def original_field(action):
    return ORIGINAL_FIELDS.get(action)


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()


def encoded_blocks(value):
    """Same canonical JSON as encode for wire objects, including very long strings."""
    if isinstance(value, dict):
        yield b'{'
        for i, key in enumerate(sorted(value)):
            if i:
                yield b','
            yield from encoded_blocks(key)
            yield b':'
            yield from encoded_blocks(value[key])
        yield b'}'
    elif isinstance(value, (tuple, list)):
        yield b'['
        for i, item in enumerate(value):
            if i:
                yield b','
            yield from encoded_blocks(item)
        yield b']'
    elif isinstance(value, str) and len(value) > 8192:
        yield b'"'
        for start in range(0, len(value), 8192):
            yield encode(value[start:start + 8192])[1:-1]
        yield b'"'
    else:
        yield encode(value)


def encoded_size(value, budget):
    size = 0
    for block in encoded_blocks(value):
        size += len(block)
        if size > budget:
            break
    return size


def encoded_slice(value, offset=0, limit=0):
    """Digest the complete value while retaining only the requested byte range."""
    size, digest, part = 0, hashlib.sha256(), bytearray()
    for block in encoded_blocks(value):
        digest.update(block)
        if size < offset + limit and size + len(block) > offset:
            part.extend(block[max(0, offset - size):offset + limit - size])
        size += len(block)
    return size, digest.hexdigest(), part


def rpc_body_size(headers, limit):
    """Both HTTP peers require one length-delimited, untransformed binary body."""
    lengths = headers.get_all('Content-Length', [])
    if (len(headers.get_all('Content-Type', [])) != 1 or
            headers['Content-Type'].lower() != 'application/octet-stream' or
            'Transfer-Encoding' in headers or 'Content-Encoding' in headers or
            len(lengths) != 1 or not re.fullmatch('[0-9]+', lengths[0])):
        raise ValueError('invalid RPC envelope')
    size = int(lengths[0])
    if size > limit:
        raise ValueError('RPC body too large')
    return size


def unique_fields(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError('duplicate JSON field')
    return obj


def decode_sealed(body):
    """Check the v1 wire format only; authentication requires the recipient key."""
    if not isinstance(body, str) or not body.startswith(SEALED_PREFIX):
        raise ValueError('expected sealed body')
    payload = body[len(SEALED_PREFIX):]
    ciphertext = base64.b64decode(payload, validate=True)
    text_size = len(ciphertext) - 1088 - 16  # ML-KEM-768 encapsulation and AES-GCM tag
    if text_size < 1 or base64.b64encode(ciphertext).decode() != payload:
        raise ValueError('invalid ciphertext')
    return ciphertext


def unpack_memory(text):
    if not isinstance(text, str) or not text.startswith(MEMORY_PREFIX):
        raise ValueError('invalid memory envelope')
    raw = base64.b64decode(text[len(MEMORY_PREFIX):], validate=True)
    if len(raw) < 29 or base64.b64encode(raw).decode() != text[len(MEMORY_PREFIX):]:
        raise ValueError('invalid memory envelope')
    return raw


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def parse_invite(value):
    """Normalize before hashing or sending."""
    value = value.strip()
    if value.isascii():
        raw = value.replace('-', '').upper()
        value = '-'.join(raw[i:i + 4] for i in range(0, len(raw), 4))
    if not INVITE_CODE.fullmatch(value):
        raise ValueError('invalid invitation code')
    return value
