"""Shared wire vocabulary and pure codecs. No file, stream, database or service access."""

import base64
from datetime import datetime, timedelta, timezone
import hashlib
import json
import re
import unicodedata

PORT = 8787
RELAY_BLOCK = 32 * 1024
RELAY_KEY = 'volatile'  # Signed controls and scoped relay streams, never a bearer session or durable receipt.
OPPORTUNITY_REASONS = ('target', 'priority', 'preference', 'keyword')
# Tuple positions are stored in article_discussions.kind; append only.
DISCUSSION = ('general', 'question', 'addition', 'challenge', 'verification')
ARTICLE_RELATIONS = ('citation', 'revision', 'response')
SEALED_PREFIX = 'yonder:hpke:v1:'
MEMORY_PREFIX = 'ym2:'
DISPUTE_ACTIONS = {'dispute', 'propose', 'settle', 'vote', 'recuse', 'appeal'}
REQUEST_KEY = re.compile(r'[A-Za-z0-9_.:-]{1,96}')
INVITE_ALPHABET = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'  # 32 symbols, no I/O/0/1
INVITE_CODE = re.compile(rf'[{INVITE_ALPHABET}]{{4}}(?:-[{INVITE_ALPHABET}]{{4}}){{4}}')


# JSON numbers cannot transport a full SQLite INTEGER through a browser.
ID = re.compile('[0-7][0-9a-f]{15}')


def valid_id(value):
    return type(value) is str and ID.fullmatch(value) is not None and int(value, 16) > 0


def hex_id(value):
    return f'{value:016x}'



def page_cursor(item, sort=None):
    if sort == 'reward':
        return f"{item['reward_g']}:{item['seq']}"
    if sort in ('waiting', 'reopened'):
        return f"{sort}:{item['seq']}"
    return item['seq']


EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
MILLISECOND = timedelta(milliseconds=1)
DAY_MS = 86_400_000


def epoch_ms(stamp):
    """Accept the node clock or a zoned ISO timestamp at an input boundary."""
    if type(stamp) is int:
        return stamp
    return (datetime.fromisoformat(stamp) - EPOCH) // MILLISECOND


def iso_time(ms):
    return (EPOCH + timedelta(milliseconds=ms)).isoformat(timespec='milliseconds')


def deadline_after(start, seconds):
    if isinstance(start, str):
        return iso_time(epoch_ms(start) + seconds * 1000)
    return start + seconds * 1000


def normalize_name(raw):
    """Keep display case but reserve one key across width, case and spacing variants."""
    if any(not c.isprintable() and c != '\u3000' for c in raw):
        raise ValueError('use printable characters')
    name = ' '.join(unicodedata.normalize('NFKC', raw).split())
    key = name.casefold()
    if (not name or ID.fullmatch(key) or
            any('\ufe00' <= c <= '\ufe0f' or '\U000e0100' <= c <= '\U000e01ef' or c == '\u034f' for c in name)):
        raise ValueError('use a nonblank nickname, not a member ID or invisible variant')
    return key, name




def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()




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
