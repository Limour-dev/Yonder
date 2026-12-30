"""Build CLI requests from expanded arguments and bounded input. No transport or local state."""

from .common import (ORIGINAL_WRITES, REQUEST_KEY, COMMAND_WRITES,
                     parse_invite, valid_id)


class InvalidRequest(ValueError):
    def __init__(self, error, hint):
        super().__init__(hint)
        self.result = {'error': error, 'hint': hint}


TEXT = {
    'publish-profile', 'publish-article', 'open-poll', 'open-space-poll', 'write-draft',
    'report', 'restrict', 'dismiss-report', 'lift-restriction', 'appeal-restriction',
    'post-issue', 'fulfil-promise',
}


def addressed(data):
    """Select a typed local form before resolving short codes or reserving a retry."""
    if 'describe' in data:
        data = dict(data, action='publish-profile')
        if (subject := data.pop('describe')) != 'self':
            data['object_id'] = subject
    elif 'space_id' in data:
        data = dict(data, action='send-space', version=data.get('version'))
    elif 'member_id' in data:
        data = dict(data, action='dm')
    elif 'public' in data:
        data = dict(data, action='chat')
        if data.pop('public') is not True:
            raise ValueError('public requires explicit consent')
    return data


def retry_key(action, data, key):
    if action == 'forget-memory':
        key = data['memory_id']
    if action == 'revoke-invite':
        key = data['invite_id']
        if not valid_id(key):
            raise InvalidRequest('invalid_text', 'use the reference from invites, not the secret invitation')
    if action in COMMAND_WRITES - {'join', 'invite', 'rotate'} and not REQUEST_KEY.fullmatch(key):
        raise InvalidRequest('invalid_key', 'use 1..96 characters from A-Z a-z 0-9 _ . : -')
    return key


def needs_input(action, data):
    """Never read a body for a plain vote."""
    if action == 'poll-vote':
        return data.pop('with_reason')
    return action in TEXT and 'original_id' not in data


def body(action, raw):
    try:
        text = raw.decode()
    except UnicodeDecodeError:
        raise InvalidRequest('invalid_text', 'expected UTF-8; nothing sent') from None
    if action in ORIGINAL_WRITES and (not text.strip() or '\x00' in text):
        raise InvalidRequest('invalid_text', 'use nonblank text without NUL; nothing sent')
    return text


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
