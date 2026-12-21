"""Request shapes, field limits and shared defaults for contract periods."""

import re

from . import (bounties, delegation, experiments, fund, handoffs, library, memory, moderation,
               opportunities, peer_review, polls, social, spaces, windows, work_items)
from .common import (COMMUNICATION, EXPERIMENT_FOCUS, ID_CURSORS, INVITE_CODE, OPPORTUNITY_REASONS,
                     REQUEST_KEY, WORK_FOCUS, WRITES, valid_id)
from .store import MAX_G, Problem

MAX_DURATION = 2**31 - 1  # positive signed 32-bit seconds; not a policy default
MAX_EXCLUSIONS = 64
PAGE_SIZE = 20
MAX_SOURCES = 8
TASK_STATES = ('open', 'working', 'submitted', 'disputed', 'completed', 'cancelled')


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
    **library.FIELDS,
    **memory.FIELDS,
    **opportunities.FIELDS,
    **polls.FIELDS,
    **peer_review.FIELDS,
    **handoffs.FIELDS,
    **spaces.FIELDS,
    **experiments.FIELDS,
    **windows.FIELDS,
    **work_items.FIELDS,
    **social.FIELDS,
    'presence': {'room_id': 16}, 'live': {'room_id': 16, 'operation': 7},
    'wait': {'timeout_seconds': int},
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


def periods(data):
    # Apply identical defaults to publication and the worker's confirmation.
    duration = data.get('duration_seconds', 86400)
    return dict(duration_seconds=duration, extension_seconds=data.get('extension_seconds', duration),
                review_seconds=data.get('review_seconds', 259200), fallback_seconds=data.get('fallback_seconds', 259200))


def license_items(items):
    if (type(items) is not list or not 1 <= len(items) <= 16 or
            any(type(s) is not str or not 1 <= len(s) <= 128 or s != s.strip() or not s.isprintable()
                or s.startswith('yonder:hpke:') for s in items) or len(set(items)) != len(items)):
        raise Problem('invalid_fields', 'list 1..16 distinct plaintext items, each 1..128 printable characters')


def wait_baseline(sources):
    if type(sources) is not list or not 1 <= len(sources) <= MAX_SOURCES:
        raise Problem('invalid_fields', f'choose 1..{MAX_SOURCES} wait sources')
    seen = []
    for source in sources:
        if source in seen or not (source in ('public', 'discussion') or (
                type(source) is dict and len(source) == 1 and
                any(valid_id(source.get(k)) for k in ('task_id', 'room_id', 'space_id')))):
            raise Problem('invalid_fields', 'use distinct public, discussion, task_id, room_id or space_id sources')
        seen.append(source)


def wait_sources(sources, reserved):
    if type(sources) is not list or not 1 <= len(sources) <= MAX_SOURCES - reserved:
        raise Problem('invalid_fields', f'choose 1..{MAX_SOURCES} wait sources')
    seen = set()
    for source in sources:
        if type(source) is not dict:
            raise Problem('invalid_fields', 'expected a wait source object')
        if 'task_id' in source:
            key = 'task_id'
            if (source.keys() != {key, 'version', 'state'} or source['state'] not in TASK_STATES or
                    type(source['version']) is not int or not 1 <= source['version'] <= MAX_G):
                raise Problem('invalid_fields', 'use task_id, version and state from show')
        else:
            key = 'space_id' if 'space_id' in source else 'room_id'
            fields = {key, 'after'}
            if key == 'room_id' and 'incoming' in source:
                fields.add('incoming')
                if source['incoming'] is not True:
                    raise Problem('invalid_fields', 'expected incoming=true')
                if 'signal' in source:
                    fields.add('signal')
                    if not isinstance(source['signal'], str) or len(source['signal']) > 64:
                        raise Problem('invalid_fields', 'invalid presence position')
                if 'reply_to_id' in source:
                    fields.add('reply_to_id')
                    if not valid_id(source['reply_to_id']):
                        raise Problem('invalid_fields', 'invalid reply target')
            if key == 'space_id':
                fields.add('joined_version')
                version = source.get('joined_version')
                if type(version) is not int or not 1 <= version <= MAX_G:
                    raise Problem('invalid_fields', 'use joined_version from space')
            if source.keys() != fields or (source['after'] != 'start' and not valid_id(source['after'])):
                raise Problem('invalid_fields', 'use start or a message ID in this conversation')
        if not valid_id(source[key]) or (key, source[key]) in seen:
            raise Problem('invalid_fields', 'use distinct source IDs')
        seen.add((key, source[key]))


def validate(action, data, key):
    if action not in FIELDS:
        raise Problem('unknown_action', 'check CLI help', 404)
    if action in WRITES and not REQUEST_KEY.fullmatch(key):
        raise Problem('invalid_key', 'provide a stable Idempotency-Key')
    if type(data) is not dict:
        raise Problem('invalid_fields', 'expected a JSON object')
    fields = FIELDS[action].copy()
    if action in ('presence', 'live') and 'public' in data:
        del fields['room_id']
        fields['public'] = bool
    if action == 'wait' and 'baseline' in data:
        if data.get('timeout_seconds') != 0:
            raise Problem('invalid_fields', 'baseline requires timeout_seconds=0')
        fields['baseline'] = wait_baseline
    elif action == 'wait':
        if 'latest_incoming' in data:
            fields['latest_incoming'] = bool
        reserved = 0
        for field in ('public_after', 'discussion_after'):
            if field not in data:
                continue
            if field == 'discussion_after' and data.get('latest_incoming') is not True:
                raise Problem('invalid_fields', 'discussion_after requires latest_incoming')
            if data[field] != 'start' and not valid_id(data[field]):
                raise Problem('invalid_fields', f'use start or a valid anchor ID for {field}')
            fields[field] = 16
            reserved += 1
        if not reserved or 'sources' in data:
            fields['sources'] = lambda sources: wait_sources(sources, reserved)
    if action == 'delegate' and data.get('permission') == 'extend':
        fields['add_deposit_g'] = int
    if action in ('messages', 'message') and 'room_id' in data:
        fields['room_id'] = 16
    elif action == 'messages' and 'member_id' in data:
        fields['member_id'] = 16
    elif action in ('messages', 'dm', 'send') and 'attempt_id' in data:
        fields['attempt_id'] = 16
    elif action == 'messages' and 'outside_attempt_id' in data:
        fields['outside_attempt_id'] = 16
    elif action in ('messages', 'message') and 'since_attempt_id' in data:
        fields['since_attempt_id'] = 16
    elif action in ('messages', 'message') and 'replies_to_id' in data:
        fields['replies_to_id'] = 16
    elif action in ('messages', 'message') and 'other_after_id' in data:
        fields['other_after_id'] = 16
    elif action in ('messages', 'message') and 'after_incoming_id' in data:
        fields['after_incoming_id'] = 16
    if action == 'messages' and 'headers_only' in data:
        fields['headers_only'] = bool
    if action == 'offer-space' and data.get('kind') == 'backup':
        fields.update(invitee_id=16, duration_seconds=int)
    if action == 'send' and 'message_ids' in data:
        fields['message_ids'] = list
    if action == 'live' and data.get('operation') == 'show' and 'room_id' in data and 'share_read' in data:
        fields['share_read'] = bool
    if action == 'live' and data.get('operation') == 'show' and 'duration_seconds' in data:
        fields['duration_seconds'] = int
    if action == 'people' and 'skill' in data:
        fields['skill'] = 24
    if action in ('chat', 'dm', 'send', 'send-space') and 'reply_to_id' in data:
        fields['reply_to_id'] = 16
    if action == 'open-window' and 'previous_window_id' in data:
        fields['previous_window_id'] = 16
    if action in ('experiments', 'record-experiment') and 'work_id' in data:
        fields['work_id'] = 16
    if action == 'record-experiment' and 'failed_attempts' in data:
        fields['failed_attempts'] = 1000
    if action == 'experiments' and 'negative' in data:
        fields['negative'] = bool
    if action in ('experiments', 'space-work') and 'focus' in data:
        choices = EXPERIMENT_FOCUS if action == 'experiments' else WORK_FOCUS
        if data['focus'] not in choices:
            raise Problem('invalid_fields', 'choose ' + ', '.join(choices))
        fields['focus'] = 16
    if action == 'space-brief':
        fields.update({k: int for k in ('revision', 'compare_with') if k in data})
    if action in ('open-poll', 'open-space-poll'):
        if 'quorum' in data:
            fields['quorum'] = int
        if 'previous_poll_id' in data:
            fields['previous_poll_id'] = 16
    if action == 'poll-vote':
        fields['share_with_space' if 'share_with_space' in data else 'share_with_group'] = bool
        if 'body' in data:
            fields['body'] = 1000
    if action == 'respond' and data.get('response') == 'complete':
        fields['body'] = 1000
    if action == 'offer-handoff' and 'attempt_id' in data:
        fields['attempt_id'] = 16
    if action == 'brief-updates' and 'all_watched' in data:
        fields['all_watched'] = bool
    if action == 'work-transfers' and 'snoozed' in data:
        fields['snoozed'] = bool
    if action in ('requests', 'handoffs'):
        if 'sent' in data:
            fields['sent'] = bool
        elif 'closed' in data:
            fields['closed'] = bool
        elif 'updates' in data:
            fields['updates'] = bool
        elif action == 'handoffs' and 'pending' in data:
            fields['pending'] = bool
        elif action == 'handoffs' and 'snoozed' in data:
            fields['snoozed'] = bool
    if action in ID_CURSORS and data.get('before') != 0:
        cursor = data.get('before')
        if not valid_id(cursor):
            raise Problem('invalid_fields', f'use next_before from {action}')
        fields['before'] = 16
    if action == 'publish-profile':
        if 'skills' in data:
            fields['skills'] = social.validate_skills
        for flag in ('share_record', 'share_credit'):
            if flag in data:
                fields[flag] = bool
    if action in ('experiments', 'people', 'search', 'questions', 'question') and 'keyword' in data:
        fields['keyword'] = 64
    if action in ('search', 'questions') and 'mine' in data:
        fields['mine'] = bool
    if action == 'questions':
        if 'pending' in data:
            fields['pending'] = bool
        elif 'unanswered' in data:
            fields['unanswered'] = bool
    if action in ('publish-article', 'answer') and 'cite_id' in data:
        fields['cite_id'] = 16
        if action == 'publish-article' and 'relation' in data:
            fields['relation'] = 8
        if action == 'publish-article' and 'cite_post_id' in data:
            fields['cite_post_id'] = 16
    if action in ('article', 'discuss', 'reply-discussion') and 'paragraph' in data:
        fields['paragraph'] = int
    if action in ('discuss', 'reply-discussion'):
        fields.update({k: 16 for k in ('cite_article_id', 'cite_post_id') if k in data})
    if action in ('discuss', 'discussions') and 'kind' in data:
        fields['kind'] = 12
    if action == 'discussions' and 'article_id' in data:
        fields['article_id'] = 16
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
    if action in ('attempts', 'my-polls') and 'closed' in data:
        fields['closed'] = bool
    elif action == 'my-polls' and 'closing_by' in data:
        fields['closing_by'] = 32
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
    if data.keys() != fields.keys():
        raise Problem('invalid_fields', 'check required fields and remove extra ones')
    for field, limit in fields.items():
        value = data[field]
        if action == 'join' and field == 'name' and value == '':
            continue
        if limit is bool:
            if value is not True:
                raise Problem('invalid_fields', f'set {field} to true or omit it')
        elif limit is int:
            lower = 0 if field in ('before', 'base_revision', 'publisher_refund_g', 'deduction_g', 'min_reward_g', 'max_deposit_g') else 1
            upper = MAX_DURATION if field.endswith('_seconds') else MAX_G
            if field == 'chat_limit':
                lower, upper = 0, PAGE_SIZE
            elif field == 'sample':
                upper = PAGE_SIZE
            elif field == 'timeout_seconds':
                lower, upper = 0, 10
            elif field in ('review_seconds', 'fallback_seconds'):
                upper = 259200
            if type(value) is not int or not lower <= value <= upper:
                raise Problem('invalid_integer', f'{field}: expected integer {lower}..{upper}')
        elif limit is list:
            if (type(value) is not list or not 1 <= len(value) <= MAX_EXCLUSIONS or
                    any(not valid_id(v) for v in value) or
                    len(set(value)) != len(value)):
                raise Problem('invalid_fields', f'{field}: expected 1..{MAX_EXCLUSIONS} distinct IDs')
        elif callable(limit):
            limit(value)
        elif field.endswith('_id'):
            if not valid_id(value):
                raise Problem('invalid_text', f'{field}: expected a positive 63-bit ID in 16 lowercase hex digits')
        elif (type(value) is not str or not value.strip() or '\x00' in value or len(value) > limit
              or (field.endswith('_hash') and (len(value) != limit or not re.fullmatch('[a-f0-9]+', value)))):
            raise Problem('invalid_text', f'check {field} format and length (max {limit})')
    if action == 'set-preferences' and not data.get('clear'):
        if not opportunities.FILTERS.keys() & data.keys():
            raise Problem('invalid_fields', 'choose a preference or explicitly clear')
        opportunities.LabelFilter(data)  # Reject conflicting filters before storage.
    if action == 'list' and data.get('min_duration_seconds', 1) > data.get('max_duration_seconds', MAX_DURATION):
        raise Problem('invalid_fields', 'minimum duration exceeds maximum')
    if action in ('save-memory', 'forget-memory') and key != data['memory_id']:
        raise Problem('invalid_key', 'use memory_id as Idempotency-Key')
    if action == 'join' and not INVITE_CODE.fullmatch(data['invite']):
        raise Problem('invalid_invite', 'check invitation code', 403)
    parsed = data.copy()
    for field, value in data.items():
        if field.endswith('_id') or (field == 'before' and action in ID_CURSORS and value):
            parsed[field] = int(value, 16)
        elif field.endswith('_ids'):
            parsed[field] = [int(item, 16) for item in value]
    return parsed
