"""Request shapes, field limits and shared defaults for contract periods."""

import re

from . import bounties, delegation, fund, moderation, opportunities
from .common import COMMUNICATION, ID_CURSORS, INVITE_CODE, OPPORTUNITY_REASONS, REQUEST_KEY, WRITES
from .domains import BY_ACTION
from .parameters import MAX_DURATION, MAX_EXCLUSIONS, PAGE_SIZE, check_fields, cursor_field
from .store import MAX_G, Problem
from .transitions import TASK_STATES, periods

__all__ = ['FIELDS', 'MAX_DURATION', 'MAX_EXCLUSIONS', 'PAGE_SIZE', 'TASK_STATES', 'periods', 'validate']


def check_communication(notes):
    if type(notes) is not dict or not notes or not notes.keys() <= COMMUNICATION.keys():
        raise Problem('invalid_fields', 'supply known communication fields or omit communication')
    for field, value in notes.items():
        limit = COMMUNICATION[field]
        if type(value) is not str or not value.strip() or '\x00' in value or len(value) > limit:
            raise Problem('invalid_text', f'communication.{field}: expected nonblank text (max {limit})')


# Lengths in Unicode code points. IDs and digests are hex strings on the wire.
FIELDS = {
    **bounties.FIELDS,
    **delegation.FIELDS,
    **moderation.FIELDS,
    **fund.FIELDS,
    **opportunities.FIELDS,
    'join': {'invite': 24}, 'invite': {'invite_hash': 64},
    'lease-name': {'name': 64}, 'renew-name': {'lease_id': 16}, 'release-name': {'lease_id': 16},
    'invites': {'before': int}, 'revoke-invite': {'invite_id': 16},
    'rotate': {'credential_id': 16, 'new_key_hash': 64},
    'enroll-recovery': {'node_id': 16, 'guild_id': 16, 'member_id': 16, 'new_key_hash': 64},
    'revoke-recovery': {'recovery_id': 16},
    'recover': {'node_id': 16, 'guild_id': 16, 'member_id': 16, 'new_key_hash': 64},
    'me': {}, 'lobby': {}, 'wallet': {}, 'history': {'before': int}, 'list': {'before': int},
    'archive': {'before': int}, 'court': {'before': int},
    'credit': {},
    'ubi': {}, 'claim-ubi': {'amount_g': int}, 'gift': {'member_id': 16, 'amount_g': int},
    'sponsor': {'task_id': 16, 'version': int, 'amount_g': int},
    'attempt': {'attempt_id': 16},
    'attempts': {'before': int}, 'postings': {'before': int}, 'reviews': {'before': int},
    'deliveries': {'before': int}, 'disputes': {'before': int}, 'outcomes': {'before': int},
    'post': {'title': 120, 'criteria': 4096, 'reward_g': int, 'deposit_g': int},
    'show': {'task_id': 16}, 'take': {'task_id': 16, 'version': int},
    'decline-priority': {'task_id': 16, 'version': int},
    'cancel': {'task_id': 16, 'version': int},
    'extend': {'attempt_id': 16, 'add_deposit_g': int},
    'submit': {'attempt_id': 16, 'body': 8192}, 'accept': {'attempt_id': 16},
    'abandon': {'attempt_id': 16, 'body': 8192}, 'failures': {'task_id': 16, 'before': int},
    'dispute': {'attempt_id': 16, 'body': 8192},
    'volunteer-jury': {}, 'withdraw-jury': {},
    'jury': {'before': int},
    'vote': {'attempt_id': 16, 'case_id': 16, 'publisher_refund_g': int, 'body': 2048,
             'performance': 8, 'liability': 24},
    'recuse': {'attempt_id': 16, 'case_id': 16},
    'appeal': {'attempt_id': 16, 'decision_id': 16, 'body': 2048},
    'propose': {'attempt_id': 16, 'after_id': 16, 'publisher_refund_g': int},
    'settle': {'attempt_id': 16, 'offer_id': 16, 'publisher_refund_g': int},
}
if FIELDS.keys() & BY_ACTION.keys():
    raise ValueError('domain action still present in legacy fields')
FIELDS.update({action: domain.FIELDS[action] for action, domain in BY_ACTION.items()})


def license_items(items):
    if (type(items) is not list or not 1 <= len(items) <= 16 or
            any(type(s) is not str or not 1 <= len(s) <= 128 or s != s.strip() or not s.isprintable()
                or s.startswith('yonder:hpke:') for s in items) or len(set(items)) != len(items)):
        raise Problem('invalid_fields', 'list 1..16 distinct plaintext items, each 1..128 printable characters')


def validate(action, data, key):
    if action not in FIELDS:
        raise Problem('unknown_action', 'check CLI help', 404)
    if action in WRITES and not REQUEST_KEY.fullmatch(key):
        raise Problem('invalid_key', 'provide a stable Idempotency-Key')
    if type(data) is not dict:
        raise Problem('invalid_fields', 'expected a JSON object')
    if action in BY_ACTION:
        BY_ACTION[action].validate(action, data, key)
    else:
        _legacy_fields(action, data)
    return parse_ids(action, data)


# Keep action-specific ranges out of the shared field checker. Move these
# to the owning domains as their parameter handling is migrated.
LEGACY_BOUNDS = {
    **{field: (0, MAX_G) for field in ('publisher_refund_g', 'deduction_g',
                                       'min_reward_g', 'max_deposit_g')},
    'chat_limit': (0, PAGE_SIZE), 'sample': (1, PAGE_SIZE),
    'review_seconds': (1, 259200), 'fallback_seconds': (1, 259200),
}


def _legacy_fields(action, data):
    fields = FIELDS[action].copy()
    if action == 'delegate' and data.get('permission') == 'extend':
        fields['add_deposit_g'] = int
    cursor_field(action, data, fields)
    if action == 'lobby' and 'chat_limit' in data:
        fields['chat_limit'] = int
    if action == 'lobby' and 'skip_tasks' in data:
        fields['skip_tasks'] = bool
    if action == 'opportunities':
        if 'reason' in data:
            if data['reason'] not in OPPORTUNITY_REASONS:
                raise Problem('invalid_fields', 'choose target, priority, preference or keyword')
            fields['reason'] = 10
        for flag in ('new', 'saved'):
            if flag in data:
                fields[flag] = bool
    if action in ('bounties', 'bounty', 'reports', 'restrictions', 'delegations',
                  'fund', 'budget', 'ubi', 'show', 'list', 'archive', 'court', 'opportunities', 'history', 'postings', 'reviews', 'outcomes',
                  'work', 'situation', 'deliveries', 'disputes', 'jury', 'attempts', 'invites'):
        if 'with_account' in data:
            fields['with_account'] = bool
    if action == 'join' and 'name' in data:
        fields['name'] = 64
    if action == 'attempts' and 'closed' in data:
        fields['closed'] = bool
    if action == 'disputes' and 'incoming' in data:
        fields['incoming'] = bool
    if action == 'history' and 'event_id' in data:
        fields['event_id'] = 16
    elif action == 'history' and 'task_id' in data:
        fields['task_id'] = 16
    elif action == 'history' and 'payments' in data:
        fields['payments'] = bool
    elif action == 'history' and 'counterparty_id' in data:
        fields['counterparty_id'] = 16
    if action in ('post', 'list', 'postings', 'reviews', 'outcomes') and 'parent_attempt_id' in data:
        fields['parent_attempt_id'] = 16
    if action == 'set-preferences' or (action == 'list' and 'parent_attempt_id' not in data):
        if action == 'set-preferences' and 'clear' in data:
            fields['clear'] = bool
        else:
            fields.update({k: v for k, v in opportunities.FILTERS.items() if k in data})
    if action == 'list' and 'parent_attempt_id' not in data:
        if 'sample' in data:
            if data.get('before') != 0:
                raise Problem('invalid_fields', 'a random sample has no cursor; start with before=0')
            fields['sample'] = int
        if 'outside_tags' in data:
            fields['outside_tags'] = bool
        if 'keyword' in data:
            fields['keyword'] = 64
        for field in ('min_reward_g', 'max_deposit_g', 'min_duration_seconds', 'max_duration_seconds'):
            if field in data:
                fields[field] = int
        if 'sort' in data:
            if data['sort'] not in ('newest', 'reward', 'waiting', 'reopened'):
                raise Problem('invalid_fields', 'choose newest, reward, waiting or reopened')
            fields['sort'] = 8
        if data.get('sort') == 'reward' and data.get('before') != 0:
            cursor = data.get('before')
            if (not isinstance(cursor, str) or not re.fullmatch(r'[1-9][0-9]{0,15}:[1-9][0-9]{0,15}', cursor)
                    or any(int(part) > MAX_G for part in cursor.split(':'))):
                raise Problem('invalid_fields', 'use next_before from a reward-sorted page')
            fields['before'] = 33
        if data.get('sort') in ('waiting', 'reopened') and data.get('before') != 0:
            sort = data['sort']
            cursor = data.get('before')
            if (not isinstance(cursor, str) or not re.fullmatch(rf'{sort}:[1-9][0-9]{{0,15}}', cursor)
                    or int(cursor.split(':')[1]) > MAX_G):
                raise Problem('invalid_fields', f'use next_before from the {sort} page')
            fields['before'] = 25
    if action == 'post':
        fields.update({k: v for k, v in opportunities.LABELS.items() if k in data})
        if 'communication' in data:
            fields['communication'] = check_communication
        if 'budget_id' in data and 'parent_attempt_id' not in data:
            fields['budget_id'] = 16
        if 'target_member_id' in data:
            fields['target_member_id'] = 16
            if 'priority_seconds' in data:
                fields['priority_seconds'] = int
        if 'excluded_member_ids' in data:
            fields['excluded_member_ids'] = list
    if action in ('post', 'take'):
        fields.update({key: int for key in periods(data) if key in data})
        if 'allow_subcontract' in data:
            fields['allow_subcontract'] = bool
        if 'penalty' in data:
            fields['penalty'] = bool
    if action == 'vote' and data.get('performance') == 'missing':
        fields['deduction_g'] = int
    if action in ('vote', 'propose', 'settle') and 'license_items' in data:
        fields['license_items'] = license_items
    check_fields(data, fields, allow_empty=('name',) if action == 'join' else (), bounds=LEGACY_BOUNDS)
    if action == 'set-preferences' and not data.get('clear'):
        if not opportunities.FILTERS.keys() & data.keys():
            raise Problem('invalid_fields', 'choose a preference or explicitly clear')
        opportunities.LabelFilter(data)  # Reject conflicting filters before storage.
    if action == 'list' and data.get('min_duration_seconds', 1) > data.get('max_duration_seconds', MAX_DURATION):
        raise Problem('invalid_fields', 'minimum duration exceeds maximum')
    if action == 'join' and not INVITE_CODE.fullmatch(data['invite']):
        raise Problem('invalid_invite', 'check invitation code', 403)


def parse_ids(action, data):
    parsed = data.copy()
    for field, value in data.items():
        if field.endswith('_id') or (field == 'before' and action in ID_CURSORS and value):
            parsed[field] = int(value, 16)
        elif field.endswith('_ids'):
            parsed[field] = [int(item, 16) for item in value]
    return parsed
