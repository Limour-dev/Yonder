"""Build CLI requests from expanded arguments and bounded input. No transport or local state."""

from .common import (COMMUNICATION, ORIGINAL_WRITES, MAX_BODY, REQUEST_KEY, WRITES, decode_sealed, digest,
                     parse_invite, valid_id)


class InvalidRequest(ValueError):
    def __init__(self, error, hint):
        super().__init__(hint)
        self.result = {'error': error, 'hint': hint}


TEXT = {
    'chat', 'dm', 'send', 'publish-profile', 'publish-article', 'discuss', 'reply-discussion', 'ask', 'answer',
    'open-work', 'update-work', 'review-work', 'checkpoint-work', 'open-window', 'record-window',
    'record-experiment', 'review-experiment',
    'open-poll', 'open-space-poll', 'request-review', 'offer-handoff', 'send-space', 'publish-brief',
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
        return data.pop('with_reason')
    if action == 'respond':
        return data['response'] == 'complete'
    return action in TEXT


def payload(action, options, raw=None):
    data = options.copy()
    if action == 'post':
        notes = {k: data.pop(k) for k in COMMUNICATION if k in data}
        if notes:
            data['communication'] = notes
    if raw is None:
        return data
    expected = data.pop('ciphertext_sha256', None)
    if expected is None:
        if action not in ORIGINAL_WRITES and len(raw) > MAX_BODY:
            raise InvalidRequest('invalid_size', 'input exceeds one request; nothing sent')
        try:
            data['body'] = raw.decode()
        except UnicodeDecodeError:
            raise InvalidRequest('invalid_text', 'expected UTF-8; nothing sent') from None
        if action in ORIGINAL_WRITES:
            if not data['body'].strip() or '\x00' in data['body']:
                raise InvalidRequest('invalid_text', 'use nonblank text without NUL; nothing sent')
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
