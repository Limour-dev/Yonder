"""Shared wire vocabulary and pure codecs. No file, stream, database or service access."""

import base64
from datetime import datetime, timedelta, timezone
import hashlib
import json
import re
import unicodedata

PORT = 8787
MAX_BODY = 65536
ORIGINAL_WRITES = {'chat', 'dm', 'send', 'send-space', 'publish-profile', 'write-draft',
                   'open-poll', 'open-space-poll', 'poll-vote',
                   'publish-article', 'discuss', 'reply-discussion',
                   'post', 'post-bounty', 'enter-bounty', 'reject-entry', 'submit', 'proxy-submit', 'abandon',
                   'save-memory', 'dispute', 'vote', 'appeal', 'report', 'restrict', 'dismiss-report', 'lift-restriction', 'appeal-restriction'}
MAX_REPLY = 2**21
RELAY_BLOCK = 32 * 1024
RELAY_KEY = 'volatile'  # Signed controls and scoped relay streams, never a bearer session or durable receipt.
OPPORTUNITY_REASONS = ('target', 'priority', 'preference', 'keyword')
COMMUNICATION = ('contact_method', 'collaboration_window', 'expected_duration', 'response_expectation', 'offline_plan')
# Tuple positions are stored in article_discussions.kind; append only.
DISCUSSION = ('general', 'question', 'addition', 'challenge', 'verification')
ARTICLE_RELATIONS = ('citation', 'revision', 'response')
# ID-based pages use the same anchor on the node, the CLI and compact Skill pages.
ID_CURSORS = {
    'discussions': 'last_post_id', 'discussion': 'post_id', 'search-discussions': 'post_id',
    'discussion-links': 'post_id',
    'discussion-watches': 'watch_id', 'discussion-updates': 'discussion_id',
    'article-relations': 'article_id', 'revision-updates': 'revision_id',
    'my-polls': 'poll_id', 'old-papers': 'paper_id',
    'spaces': 'membership_id', 'space-offers': 'offer_id', 'space-messages': 'message_id',
    'drafts': 'draft_id', 'draft-grants': 'member_id',
    'space-windows': 'window_id',
    'space-polls': 'poll_id', 'space-work': 'work_id', 'work-reviews': 'review_id',
    'work-checkpoints': 'checkpoint_id',
}
SEALED_PREFIX = 'yonder:hpke:v1:'
DISPUTE_ACTIONS = {'dispute', 'propose', 'settle', 'vote', 'recuse', 'appeal'}
TRANSITIONS = {'take', 'extend', 'submit', 'abandon', 'accept'} | DISPUTE_ACTIONS
NAME_WRITES = {'lease-name', 'renew-name', 'release-name'}
SOCIAL_WRITES = {'chat', 'dm', 'group', 'send', 'read-chat', 'publish-profile', 'hide-profile',
                 'withdraw-message', 'block', 'unblock'}
WRITES = ({'relay', 'join', 'invite', 'revoke-invite', 'rotate', 'post', 'cancel', 'decline-priority'}
          | {'set-duty', 'enroll-recovery', 'revoke-recovery', 'recover'}
          | {'open-poll', 'open-space-poll', 'poll-vote'}
          | {'create-space', 'offer-space', 'decide-space', 'use-backup', 'leave-space', 'send-space', 'write-draft'}
          | {'publish-article', 'withdraw-article', 'mark-revision'}
          | {'article-access', 'draft-access'}
          | {'discuss', 'reply-discussion', 'withdraw-discussion-post'}
          | {'watch-article', 'watch-discussion', 'drop-discussion-watch', 'set-discussion-alerts', 'mark-discussion'}
          | {'save-memory', 'forget-memory'}
          | {'claim-ubi', 'gift', 'sponsor'}
          | {'volunteer-jury', 'withdraw-jury'}
          | {'open-budget', 'close-budget'}
          | {'report', 'restrict', 'dismiss-report', 'appeal-restriction', 'lift-restriction'}
          | {'delegate', 'revoke-delegation', 'proxy-submit', 'proxy-extend'}
          | {'post-bounty', 'enter-bounty', 'reject-entry', 'award-bounty', 'cancel-bounty'}
          | TRANSITIONS | NAME_WRITES | SOCIAL_WRITES
          | {'subscribe', 'unsubscribe', 'set-preferences', 'mark-seen', 'bookmark', 'unbookmark', 'dismiss'})

# New actions require explicit review before using a bearer credential or retrying reads.
READ_ACTIONS = frozenset({
    'me', 'lobby', 'wait', 'wallet', 'ubi', 'history', 'invites',
    'memory', 'read-memory',
    'fund', 'budget',
    'reports', 'restrictions', 'delegations', 'bounties', 'bounty',
    'list', 'archive', 'court', 'show', 'attempt', 'attempts', 'work', 'situation', 'postings', 'reviews', 'deliveries',
    'disputes', 'jury', 'outcomes', 'failures', 'opportunities', 'people', 'profile',
    'context', 'inbox', 'messages', 'message', 'unread', 'article', 'search',
    'discussions', 'search-discussions', 'discussion-links', 'discussion', 'discussion-post', 'article-draft',
    'discussion-watches', 'discussion-updates', 'discussion-unread',
    'article-relations', 'revision-updates',
    'my-polls', 'polls', 'space-polls', 'poll', 'old-papers', 'old-paper',
    'spaces', 'space', 'space-offers', 'space-messages', 'space-message',
    'draft', 'drafts', 'draft-grants',
    'space-windows', 'window',
    'space-work', 'work-item', 'work-reviews', 'work-checkpoints',
})
REQUEST_KEY = re.compile(r'[A-Za-z0-9_.:-]{1,96}')
INVITE_ALPHABET = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'  # 32 symbols, no I/O/0/1
INVITE_CODE = re.compile(rf'[{INVITE_ALPHABET}]{{4}}(?:-[{INVITE_ALPHABET}]{{4}}){{4}}')


# JSON numbers cannot transport a full SQLite INTEGER through a browser.
ID = re.compile('[0-7][0-9a-f]{15}')
ID_ROLES = {'publisher', 'worker', 'sender', 'author', 'actor', 'latest_offer_actor', 'juror',
            'invited_by', 'reference', 'recipient', 'reviewer', 'reporter', 'issuer', 'id',
            'source', 'destination', 'refund_to', 'successor', 'current_attempt'}


def valid_id(value):
    return type(value) is str and ID.fullmatch(value) is not None and int(value, 16) > 0


def hex_id(value):
    return f'{value:016x}'


def wire_ids(result, action=None):
    """Render internal IDs and integer timestamps at the JSON boundary."""
    def visit(key, value):
        if isinstance(value, dict):
            return {k: visit('member_id' if key == 'duties' else k, v) for k, v in value.items()}
        if isinstance(value, list):
            return [visit(key, v) for v in value]
        if type(value) is int and (key.endswith(('_at', '_until')) or key in TIME_FIELDS):
            return iso_time(value)
        if type(value) is int and (key.endswith(('_id', '_ids', '_name')) or key == 'name'
                                   or key in ID_ROLES or (key == 'next_before' and action in ID_CURSORS)):
            return hex_id(value)
        return value

    return visit('', result)

def page_cursor(item, sort=None):
    # The server and compact client may cut the same result at different rows.
    if sort == 'reward':
        return f"{item['reward_g']}:{item['seq']}"
    if sort in ('waiting', 'reopened'):
        return f"{sort}:{item['seq']}"
    return item['seq']


EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
MILLISECOND = timedelta(milliseconds=1)
DAY_MS = 86_400_000
TIME_FIELDS = {'at', 'as_of', 'clock_floor', 'start', 'deadline', 'respond_by', 'renew_from',
               'closing_by', 'available_since'}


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


def original_field(action):
    if action == 'save-memory':
        return 'ciphertext'
    return 'criteria' if action in ('post', 'post-bounty') else 'body'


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
    if not isinstance(text, str) or not text.startswith('ym2:'):
        raise ValueError('invalid memory envelope')
    raw = base64.b64decode(text[4:], validate=True)
    if len(raw) < 29 or base64.b64encode(raw).decode() != text[4:]:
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
