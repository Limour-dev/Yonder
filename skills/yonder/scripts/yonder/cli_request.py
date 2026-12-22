"""Build CLI requests from expanded arguments and bounded input. No transport or local state."""
import hashlib
import json
import re

from .common import (COMMUNICATION, EVIDENCE, EXPERIMENT, REQUEST_KEY, WRITES, decode_sealed, digest, encode,
                     parse_invite, unique_fields, valid_id)


class InvalidRequest(ValueError):
    def __init__(self, error, hint):
        super().__init__(hint)
        self.result = {'error': error, 'hint': hint}


STRUCTURED = {
    'offer-handoff': {'purpose', 'forwarding', 'goal', 'progress', 'unverified', 'next_step', 'sources'},
    'record-experiment': EXPERIMENT.keys(),
    'review-experiment': EVIDENCE.keys(),
}
TEXT = {
    'chat', 'dm', 'send', 'publish-profile', 'publish-article', 'discuss', 'reply-discussion', 'ask', 'answer',
    'open-work', 'update-work', 'review-work', 'checkpoint-work', 'open-window', 'record-window',
    'open-poll', 'open-space-poll', 'request-review', 'send-space', 'publish-brief',
    'report', 'restrict', 'dismiss-report', 'lift-restriction', 'appeal-restriction',
    'proxy-submit', 'enter-bounty', 'reject-entry', 'submit', 'abandon', 'dispute', 'vote', 'appeal',
}


def retry_key(action, data, key):
    if action == 'forget-memory':
        key = data['memory_id']
    if action == 'revoke-invite':
        key = data['invite_id']
        if not valid_id(key):
            raise InvalidRequest('invalid_text', 'use the full invite_id from invites, not the code')
    if action in WRITES - {'join', 'invite', 'rotate'} and not REQUEST_KEY.fullmatch(key):
        raise InvalidRequest('invalid_key', 'use 1..96 characters from A-Z a-z 0-9 _ . : -')
    return key


def live_target(data):
    return {'public': True} if data.get('public') else {'room_id': data['room_id']}


def needs_input(action, data):
    """Reject incomplete citations before asking for text; never read a body for a plain vote."""
    if action == 'publish-article' and 'cite_id' not in data:
        for option in ('cite_post_id', 'relation'):
            if option in data:
                flag = '--cite-post' if option == 'cite_post_id' else '--relation'
                raise InvalidRequest('invalid_fields', f'{flag} requires --cite ARTICLE_ID; nothing sent')
    if action == 'poll-vote':
        return data['with_reason']
    if action == 'respond':
        return data['response'] == 'complete'
    return action in TEXT or action in STRUCTURED


def structured(action, raw):
    # Never let stdin replace the target, sharing consent or other CLI arguments.
    required = STRUCTURED[action]
    optional = {'failed_attempts'} if action == 'record-experiment' else set()
    try:
        if len(raw) > 32768:
            raise ValueError
        fields = json.loads(raw.decode(), object_pairs_hook=unique_fields)
        if not isinstance(fields, dict) or not required <= fields.keys() <= required | optional:
            raise ValueError
        return fields
    except (ValueError, RecursionError):
        error = 'invalid_handoff' if action == 'offer-handoff' else 'invalid_experiment'
        raise InvalidRequest(error, f'check JSON fields in {action} --help; nothing sent') from None


def split_send(data, key):
    """Plan every write before sending. The base receipt binds even the unsent suffix."""
    body = data['body']
    ids = data.get('message_ids', [])
    if len(ids) > 20 or not all(map(valid_id, ids)) or len(set(ids)) != len(ids):
        raise InvalidRequest('invalid_fields', 'check the oldest 1..20 distinct incoming IDs; nothing sent')
    if len(body) <= 1000:
        return [(key, data)]
    # Reserve the widest [NN/NN] prefix. Preserve separators in the preceding part.
    chunks = []
    while len(body) > 992:
        window = body[:992]
        cut = max((m.end() for m in re.finditer(r'(?:\r?\n){2,}', window)), default=0)
        if not cut:
            cut = window.rfind('\n') + 1
        if not cut:
            cut = max((m.end() for m in re.finditer(r'[。！？!?]|\.(?=\s)', window)), default=len(window))
        chunks.append(body[:cut])
        body = body[cut:]
    chunks.append(body)
    count = len(chunks)
    if count > 99:
        raise InvalidRequest('invalid_text', 'split exceeds 99 parts; nothing sent')
    plan = hashlib.sha256(encode([key, data, chunks])).hexdigest()
    writes = []
    for i, chunk in enumerate(chunks, 1):
        part = data | dict(body=f'[{i}/{count}] {chunk}', split_hash=plan)
        if i != count:
            part.pop('message_ids', None)
        writes.append((key if i == 1 else f'split:{plan}:{i}', part))
    return writes


def payload(action, options, raw=None):
    data = options.copy()
    if action == 'post':
        notes = {k: data.pop(k) for k in COMMUNICATION if k in data}
        if notes:
            data['communication'] = notes
    if action == 'poll-vote':
        del data['with_reason']
    if raw is None:
        return data
    if action in STRUCTURED:
        return data | structured(action, raw)
    expected = data.pop('ciphertext_sha256', None)
    if expected is None:
        message = action in ('send', 'dm', 'chat')
        if message and len(raw) > 32768:
            raise InvalidRequest('invalid_text', 'messages accept at most 32768 UTF-8 bytes; nothing sent')
        data['body'] = raw.decode()
        if message:
            if not data['body'].strip() or '\x00' in data['body']:
                raise InvalidRequest('invalid_text', 'use nonblank text without NUL; nothing sent')
            if len(data['body']) > 1000:
                data['split'] = True
    else:
        # Check the same bytes we send, before even requesting an RPC challenge.
        try:
            data['body'] = raw.decode('ascii')
            decode_sealed(data['body'])
            if digest(data['body']) != expected:
                raise ValueError
        except ValueError:
            raise InvalidRequest('invalid_ciphertext',
                                 'restore the original sealed file and SHA-256 from seal; nothing sent') from None
    return data


def lobby(options, *, registered):
    data = options.copy()
    name, path = data.pop('join', None), data.pop('invite_file', None)
    if path is not None and name is None:
        raise InvalidRequest('invalid_fields', '--invite-file requires --join')
    if name is not None and not registered:
        return 'join', {'name': name, 'file': path}, data
    return 'lobby', data, None


def invitation(raw):
    if len(raw) > 128:
        raise ValueError('overlong code')
    return parse_invite(raw)


def join(name, code):
    return {'name': name, 'invite': code} if name.strip() else {'invite': code}


def compact_lobby(action, data, compact):
    # Also covers wake and the first lobby after joining.
    if action == 'lobby' and compact:
        return {'chat_limit': 0, **data, 'skip_tasks': True}
    return data
