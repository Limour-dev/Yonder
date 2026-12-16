"""Authenticated operations. The caller supplies neither actor nor clock."""

from datetime import datetime, timedelta
import json
import re

from . import (arbitration, attempts, bounties, delegation, fund, handoffs, income, library, memory,
               moderation, names, opportunities, peer_review, polls, social, spaces, work_items)
from .opportunities import eligible, priority_active
from .common import (DISPUTE_ACTIONS, ID_CURSORS, INVITE_CODE, NAME_WRITES, OPPORTUNITY_REASONS, REQUEST_KEY,
                     SOCIAL_WRITES, TRANSITIONS, WRITES, deadline_after, digest, encode, page_cursor)
from .store import MAX_G, Problem, connect, transfer, uid, utc_now, wallet

# Lengths in Unicode code points. IDs and stored invite digests are hex strings.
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
    **work_items.FIELDS,
    **social.FIELDS,
    'join': {'invite': 24}, 'invite': {'invite_hash': 64},
    'rare-names': {'before': int}, 'lease-name': {'name': 64},
    'name-notices': {'before': int}, 'read-name-notice': {'bid_id': 32},
    'renew-name': {'lease_id': 32, 'price_g': int}, 'release-name': {'lease_id': 32},
    'bid-name': {'auction_id': 32, 'amount_g': int},
    'invites': {'before': int}, 'revoke-invite': {'invite_id': 32},
    'rotate': {'credential_id': 32, 'new_key_hash': 64},
    'me': {}, 'lobby': {}, 'wallet': {}, 'history': {'before': int}, 'list': {'before': int},
    'archive': {'before': int}, 'court': {'before': int},
    'credit': {},
    'ubi': {}, 'claim-ubi': {'amount_g': int}, 'gift': {'member_id': 32, 'amount_g': int},
    'sponsor': {'task_id': 32, 'version': int, 'amount_g': int},
    'attempt': {'attempt_id': 32},
    'attempts': {'before': int}, 'postings': {'before': int}, 'reviews': {'before': int},
    'deliveries': {'before': int}, 'disputes': {'before': int}, 'outcomes': {'before': int},
    'post': {'title': 120, 'criteria': 4096, 'reward_g': int, 'deposit_g': int},
    'show': {'task_id': 32}, 'take': {'task_id': 32, 'version': int},
    'decline-priority': {'task_id': 32, 'version': int},
    'cancel': {'task_id': 32, 'version': int},
    'extend': {'attempt_id': 32, 'add_deposit_g': int},
    'submit': {'attempt_id': 32, 'body': 8192}, 'accept': {'attempt_id': 32},
    'claim-payment': {'attempt_id': 32},
    'abandon': {'attempt_id': 32, 'body': 8192}, 'failures': {'task_id': 32, 'before': int},
    'dispute': {'attempt_id': 32, 'body': 8192},
    'arbitrate': {'attempt_id': 32, 'dispute_id': 32}, 'jury': {'before': int},
    'vote': {'attempt_id': 32, 'case_id': 32, 'publisher_refund_g': int, 'body': 2048},
    'recuse': {'attempt_id': 32, 'case_id': 32},
    'replace-juror': {'attempt_id': 32, 'case_id': 32, 'juror_id': 32, 'reserve_id': 32},
    'appeal': {'attempt_id': 32, 'decision_id': 32, 'body': 2048},
    'propose': {'attempt_id': 32, 'after_id': 32, 'publisher_refund_g': int},
    'settle': {'attempt_id': 32, 'offer_id': 32, 'publisher_refund_g': int},
}
TERMS = {
    'currency': 'G', 'delivery': 'text',
    'eligible': 'one_other_member', 'subcontract': False,
    'acceptance': 'manual_or_worker_claim_from_submission_plus_review_seconds',
    'release': 'pay_reward_and_return_deposit_on_accept_or_undisputed_claim',
    'deadline': 'exclusive_from_take_utc', 'timeout': 'deposit_to_reward_reopen',
    'downtime': 'counts', 'timer_stops': 'on_submit',
    'cancellation': {'who': 'publisher', 'when': 'before_first_take', 'refund': 'full_by_source'},
    'rights': 'nonexclusive_use', 'contract_visibility': 'members',
    'delivery_visibility': 'parties',
}
ABANDON_TERMS = {
    'when': 'working_before_deadline', 'requires': 'nonblank_text_max_8192',
    'visibility': 'publisher_and_attempt_worker',
    'refund': 'sum_floor_per_segment_unused_full_elapsed_zero',
    'remainder': 'add_to_reward_and_reopen',
}
EXTEND_TERMS = {
    'when': 'working_before_deadline', 'period': 'append_extension_seconds_to_deadline',
    'additional_deposit': 'equal_to_total_deposit_g',
}
DISPUTE_TERMS = {
    'when': 'submitted_before_accept_or_claim', 'who': 'either_party',
    'requires': 'nonblank_text_max_8192', 'visibility': 'publisher_and_attempt_worker',
    'release': 'other_party_confirms_latest_offer_id_and_publisher_refund_g',
    'worker': 'remaining_reward_and_all_attempt_deposits',
    'no_agreement': 'auto_release_from_dispute_unless_settled_or_awarded',
}
SUBCONTRACT_TERMS = {
    'when': 'working_before_deadline', 'who': 'attempt_worker',
    'funding': 'worker_wallet', 'link_visibility': 'members',
    'settlement': 'independent', 'parent_responsibility': 'unchanged',
}
UNAUTHORIZED = ('unauthorized', 'check member.key and guild', 401)
FORBIDDEN = ('forbidden', 'check your role in this operation', 403)
CONFLICT = ('state_changed', 'refresh the task and check its version, terms and attempt', 409)
MISSING = ('not_found', 'check the task or attempt ID', 404)
EXPIRED = ('expired', 'attempt timed out; refresh the task before taking a new version', 409)
MAX_DURATION = 2**31 - 1  # positive signed 32-bit seconds; not a policy default
MAX_EXCLUSIONS = 64
PAGE_SIZE = 20


def periods(data):
    # Apply identical defaults to publication and the worker's confirmation.
    duration = data.get('duration_seconds', 86400)
    return dict(duration_seconds=duration, extension_seconds=data.get('extension_seconds', duration),
                review_seconds=data.get('review_seconds', 259200), fallback_seconds=data.get('fallback_seconds', 259200))


def validate(action, data, key):
    if action not in FIELDS:
        raise Problem('unknown_action', 'check CLI help', 404)
    if action in WRITES and not REQUEST_KEY.fullmatch(key):
        raise Problem('invalid_key', 'provide a stable Idempotency-Key')
    if type(data) is not dict:
        raise Problem('invalid_fields', 'expected a JSON object')
    fields = FIELDS[action].copy()
    if action == 'delegate' and data.get('permission') == 'extend':
        fields['add_deposit_g'] = int
    if action in ('messages', 'message') and 'room_id' in data:
        fields['room_id'] = 32
    elif action == 'messages' and 'member_id' in data:
        fields['member_id'] = 32
    elif action in ('messages', 'dm', 'send') and 'attempt_id' in data:
        fields['attempt_id'] = 32
    elif action == 'messages' and 'outside_attempt_id' in data:
        fields['outside_attempt_id'] = 32
    if action in ('chat', 'dm', 'send', 'send-space') and 'reply_to_id' in data:
        fields['reply_to_id'] = 32
    if action in ('open-poll', 'open-space-poll'):
        if 'quorum' in data:
            fields['quorum'] = int
        if 'previous_poll_id' in data:
            fields['previous_poll_id'] = 32
    if action == 'poll-vote':
        fields['share_with_space' if 'share_with_space' in data else 'share_with_group'] = bool
        if 'body' in data:
            fields['body'] = 1000
    if action == 'respond' and data.get('response') == 'complete':
        fields['body'] = 1000
    if action == 'offer-handoff' and 'attempt_id' in data:
        fields['attempt_id'] = 32
    if action in ('requests', 'handoffs'):
        if 'sent' in data:
            fields['sent'] = bool
        elif 'closed' in data:
            fields['closed'] = bool
    if action in ID_CURSORS and data.get('before') != 0:
        cursor = data.get('before')
        if not isinstance(cursor, str) or not re.fullmatch('[a-f0-9]{32}', cursor):
            raise Problem('invalid_fields', f'use next_before from {action}')
        fields['before'] = 32
    if action == 'publish-profile':
        for flag in ('share_record', 'share_credit'):
            if flag in data:
                fields[flag] = bool
    if action in ('people', 'search', 'questions', 'question') and 'keyword' in data:
        fields['keyword'] = 64
    if action in ('search', 'questions') and 'mine' in data:
        fields['mine'] = bool
    if action == 'questions':
        if 'pending' in data:
            fields['pending'] = bool
        elif 'unanswered' in data:
            fields['unanswered'] = bool
    if action in ('publish-article', 'answer') and 'cite_id' in data:
        fields['cite_id'] = 32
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
                  'work', 'deliveries', 'disputes', 'jury', 'attempts', 'invites', 'rare-names', 'name-notices'):
        if 'with_account' in data:
            fields['with_account'] = bool
    if action == 'join' and 'name' in data:
        fields['name'] = 64
    if action == 'bid-name' and 'replace_lease_id' in data:
        fields['replace_lease_id'] = 32
    if action in ('attempts', 'my-polls') and 'closed' in data:
        fields['closed'] = bool
    if action == 'disputes' and 'incoming' in data:
        fields['incoming'] = bool
    if action == 'history' and 'event_id' in data:
        fields['event_id'] = 32
    elif action == 'history' and 'task_id' in data:
        fields['task_id'] = 32
    elif action == 'history' and 'payments' in data:
        fields['payments'] = bool
    elif action == 'history' and 'counterparty_id' in data:
        fields['counterparty_id'] = 32
    if action in ('post', 'list', 'postings', 'reviews', 'outcomes') and 'parent_attempt_id' in data:
        fields['parent_attempt_id'] = 32
    if action == 'set-preferences' or (action == 'list' and 'parent_attempt_id' not in data):
        if action == 'set-preferences' and 'clear' in data:
            fields['clear'] = bool
        else:
            fields.update({k: v for k, v in opportunities.FILTERS.items() if k in data})
    if action == 'list' and 'parent_attempt_id' not in data:
        if 'keyword' in data:
            fields['keyword'] = 64
        for field in ('min_reward_g', 'max_deposit_g', 'min_duration_seconds', 'max_duration_seconds'):
            if field in data:
                fields[field] = int
        if 'sort' in data:
            if data['sort'] not in ('newest', 'reward', 'waiting'):
                raise Problem('invalid_fields', 'choose newest, reward or waiting')
            fields['sort'] = 7
        if data.get('sort') == 'reward' and data.get('before') != 0:
            cursor = data.get('before')
            if (not isinstance(cursor, str) or not re.fullmatch(r'[1-9][0-9]{0,15}:[1-9][0-9]{0,15}', cursor)
                    or any(int(part) > MAX_G for part in cursor.split(':'))):
                raise Problem('invalid_fields', 'use next_before from a reward-sorted page')
            fields['before'] = 33
        if data.get('sort') == 'waiting' and data.get('before') != 0:
            cursor = data.get('before')
            if (not isinstance(cursor, str) or not re.fullmatch(r'waiting:[1-9][0-9]{0,15}', cursor)
                    or int(cursor.split(':')[1]) > MAX_G):
                raise Problem('invalid_fields', 'use next_before from a waiting page')
            fields['before'] = 24
    if action == 'post':
        fields.update({k: v for k, v in opportunities.LABELS.items() if k in data})
        if 'budget_id' in data and 'parent_attempt_id' not in data:
            fields['budget_id'] = 32
        if 'target_member_id' in data:
            fields['target_member_id'] = 32
            if 'priority_seconds' in data:
                fields['priority_seconds'] = int
        if 'excluded_member_ids' in data:
            fields['excluded_member_ids'] = list
    if action in ('post', 'take'):
        fields.update({key: int for key in periods(data) if key in data})
        if 'allow_subcontract' in data:
            fields['allow_subcontract'] = bool
        if ('juror_ids' in data and 'allow_subcontract' not in data
                and 'parent_attempt_id' not in data):
            fields['juror_ids'] = list
            if 'reserve_ids' in data:
                fields.update(reserve_ids=list, replacement_seconds=int)
            if 'appeal_juror_ids' in data:
                fields.update(appeal_juror_ids=list, appeal_seconds=int)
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
            lower = 0 if field in ('before', 'publisher_refund_g', 'price_g', 'min_reward_g', 'max_deposit_g') else 1
            upper = MAX_DURATION if field.endswith('_seconds') else MAX_G
            if field == 'chat_limit':
                lower, upper = 0, PAGE_SIZE
            if type(value) is not int or not lower <= value <= upper:
                raise Problem('invalid_integer', f'{field}: expected integer {lower}..{upper}')
        elif limit is list:
            if (type(value) is not list or not 1 <= len(value) <= MAX_EXCLUSIONS or
                    any(type(v) is not str or not re.fullmatch('[a-f0-9]{32}', v) for v in value) or
                    len(set(value)) != len(value)):
                raise Problem('invalid_fields', f'{field}: expected 1..{MAX_EXCLUSIONS} distinct IDs')
        elif callable(limit):
            limit(value)
        elif (type(value) is not str or not value.strip() or '\x00' in value or len(value) > limit
              or (field.endswith(('_id', '_hash')) and
                  (len(value) != limit or not re.fullmatch('[a-f0-9]+', value)))):
            raise Problem('invalid_text', f'check {field} format and length (max {limit})')
    if action == 'set-preferences' and not data.get('clear'):
        if not opportunities.FILTERS.keys() & data.keys():
            raise Problem('invalid_fields', 'choose a preference or explicitly clear')
        opportunities.LabelFilter(data)  # Reject conflicting filters before storage.
    if action == 'list' and data.get('min_duration_seconds', 1) > data.get('max_duration_seconds', MAX_DURATION):
        raise Problem('invalid_fields', 'minimum duration exceeds maximum')
    if action in ('save-memory', 'forget-memory') and key != data['memory_id']:
        raise Problem('invalid_key', 'use memory_id as Idempotency-Key')
    if action == 'read-name-notice' and key != data['bid_id']:
        raise Problem('invalid_key', 'use bid_id as Idempotency-Key')
    if action == 'join' and not INVITE_CODE.fullmatch(data['invite']):
        raise Problem('invalid_invite', 'check invitation code', 403)


def register(db, key_hash, data, now):
    invitation = db.execute("SELECT invite_id FROM invite_status WHERE digest=? AND state='unused'",
                            (digest(data['invite']),)).fetchone()
    if not invitation:
        raise Problem('invalid_invite', 'request a fresh unused invitation', 403)
    actor, credential = uid(), uid()
    db.execute('INSERT INTO members VALUES (?,?,?)', (actor, invitation[0], now))
    db.execute('INSERT INTO credentials VALUES (?,?,?,NULL)', (credential, actor, key_hash))
    db.execute("INSERT INTO accounts VALUES (?,'wallet',?)", ('wallet:' + actor, actor))
    return actor, credential


def rotate_credential(db, actor, credential, data, now):
    if data['credential_id'] != credential:
        raise Problem(*FORBIDDEN)
    replacement = uid()
    # Keep old digests reserved, including against a fresh join.
    inserted = db.execute('''INSERT INTO credentials VALUES (?,?,?,NULL)
                             ON CONFLICT(key_hash) DO NOTHING''',
                          (replacement, actor, data['new_key_hash']))
    if not inserted.rowcount:
        raise Problem('credential_used', 'replacement must be a fresh member key', 409)
    db.execute('UPDATE credentials SET revoked_at=? WHERE id=?', (now, credential))
    return replacement, {'member_id': actor, 'revoked_credential_id': credential,
                         'credential_id': replacement}


def execute(directory, key_hash, action, data, key='', *, clock=utc_now, connection=None):
    """Internal API. Pass a verified fingerprint, directly or via a scoped read session."""
    validate(action, data, key)
    if not isinstance(key_hash, str) or not re.fullmatch('[0-9a-f]{64}', key_hash):
        raise Problem(*UNAUTHORIZED)
    writing = action in WRITES
    with (connection if connection is not None else connect(directory)) as db:
        db.execute('BEGIN IMMEDIATE' if writing else 'BEGIN')
        now = clock()
        auth = db.execute('SELECT member_id,id,revoked_at FROM credentials WHERE key_hash=?',
                          (key_hash,)).fetchone()
        if auth and auth['revoked_at'] is None:
            actor, credential = auth['member_id'], auth['id']
        elif not auth and action == 'join':
            actor, credential = register(db, key_hash, data, now)
        else:
            raise Problem(*UNAUTHORIZED)

        guild = dict(db.execute('SELECT * FROM genesis').fetchone())
        origin = {name: guild[name] for name in ('node_id', 'guild_id', 'currency', 'policy')}
        if action in moderation.REVIEW or action in ('invite', 'invites', 'revoke-invite', 'open-budget', 'close-budget'):
            root = db.execute('''SELECT 1 FROM members m JOIN invites i ON m.invite_id=i.id
                                 WHERE m.id=? AND i.issuer IS NULL''', (actor,)).fetchone()
            if not root:
                raise Problem(*FORBIDDEN)
        if not writing:
            if action == 'me':
                origin['credential_id'] = credential
            return origin | query(db, actor, action, data, now)

        request_hash = digest(encode(data).decode())
        scope = (actor, action, key)
        prior = db.execute('''SELECT request_hash,result FROM events
                              WHERE actor=? AND action=? AND request_key=?''', scope).fetchone()
        if prior:
            if prior['request_hash'] != request_hash:
                raise Problem('idempotency_conflict', 'restore original input or use a new key', 409)
            return json.loads(prior['result'])
        if action == 'join' and auth:
            raise Problem('already_joined', 'use me or a separate client profile', 409)

        moderation.enforce(db, actor, action, now, data.get('response'))
        event = uid()
        if action in TRANSITIONS:
            row = checked_task(db, actor, action, data, now)
            obj, changes = advance(db, row, actor, action, data, event, now)
        elif action in moderation.FIELDS:
            obj, changes = moderation.mutate(db, actor, action, data, event, now)
        elif action in bounties.FIELDS:
            obj, changes = bounties.mutate(db, actor, action, data, event)
        elif action in delegation.FIELDS:
            obj, changes = delegated_action(db, actor, action, data, event, now)
        elif action in fund.FIELDS:
            obj, changes = fund.mutate(db, action, data, event)
        elif action in NAME_WRITES:
            obj, changes = names.mutate(db, actor, action, data, event, now)
        elif action in memory.FIELDS:
            obj, changes = memory.mutate(db, actor, action, data, event, now)
        elif action in library.FIELDS:
            obj, changes = library.mutate(db, actor, action, data, event, now)
        elif action in opportunities.FIELDS:
            obj, changes = opportunities.mutate(db, actor, action, data, event, now)
        elif action in polls.FIELDS:
            obj, changes = polls.mutate(db, actor, action, data, event, now)
        elif action in peer_review.FIELDS:
            obj, changes = peer_review.mutate(db, actor, action, data, event, now)
        elif action in handoffs.FIELDS:
            obj, changes = handoffs.mutate(db, actor, action, data, event, now)
        elif action in spaces.FIELDS:
            obj, changes = spaces.mutate(db, actor, action, data, event, now)
        elif action in work_items.FIELDS:
            obj, changes = work_items.mutate(db, actor, action, data, event, now)
        elif action in SOCIAL_WRITES:
            obj, changes = social.mutate(db, actor, action, data, event, now, PAGE_SIZE)
        elif action == 'read-name-notice':
            obj, changes = names.mark_read(db, actor, data['bid_id'])
        elif action == 'rotate':
            obj, changes = rotate_credential(db, actor, credential, data, now)
        else:
            obj, changes = mutate(db, actor, action, data, guild, event, now)
        result = origin | changes | {'event_id': event, 'at': now}
        db.execute('INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?)',
                   (event, actor, credential, action, key, request_hash, obj, now,
                    encode(result).decode()))
        db.commit()
        return result


TASK = '''SELECT t.id task_id,t.publisher,t.state,t.version,t.created_at,t.completed_at,
                 t.cancelled_at,t.cancellable,
                 c.title,c.criteria,c.reward_g,c.deposit_g,c.terms,c.parent_attempt_id,
                 a.id attempt_id,a.worker,a.taken_at,a.deadline_at,a.initial_deadline_at,
                 (SELECT sum(amount_g) FROM transfers WHERE destination='deposit:' || a.id) total_deposit_g
          FROM effective_tasks t JOIN contracts c ON c.task_id=t.id AND c.version=t.version
          LEFT JOIN effective_attempts a ON a.id=t.current_attempt'''

# Fetch contracts only for a due batch.
ACTIVE = '''SELECT a.task_id,a.version,a.id attempt_id,a.deadline_at,
                   (SELECT sum(amount_g) FROM transfers WHERE destination='deposit:' || a.id) total_deposit_g
            FROM tasks t JOIN effective_attempts a ON a.id=t.current_attempt
            WHERE t.state='working' '''
DUE = f'''SELECT d.*,c.reward_g,c.terms
          FROM ({ACTIVE} AND a.deadline_at<=? ORDER BY a.deadline_at LIMIT ?) d
          JOIN contracts c ON c.task_id=d.task_id AND c.version=d.version
          ORDER BY d.deadline_at'''


def task_by_id(db, task):
    row = db.execute(TASK + ' WHERE t.id=?', (task,)).fetchone()
    if not row:
        raise Problem(*MISSING)
    return row


def next_open_version(db, row, terms, increase=0):
    task = row['task_id']
    title, criteria = db.execute('''INSERT INTO contracts
                                    SELECT task_id,version+1,title,criteria,reward_g+?,deposit_g,?,parent_attempt_id
                                    FROM contracts WHERE task_id=? AND version=? RETURNING title,criteria''',
                                 (increase, terms, task, row['version'])).fetchone()
    seq = db.execute("""UPDATE tasks SET state='open',version=version+1,current_attempt=NULL
                        WHERE id=? RETURNING seq""", (task,)).fetchone()[0]
    opportunities.index_open(db, seq, json.loads(terms), title, criteria)
    return {'task_id': task, 'state': 'open', 'version': row['version'] + 1,
            'reward_g': row['reward_g'] + increase}


def reopen(db, row, event, refund):
    task, attempt = row['task_id'], row['attempt_id']
    deposit = 'deposit:' + attempt
    forfeit = row['total_deposit_g'] - refund
    if refund:
        transfer(db, event, 'return', attempt, deposit, 'wallet:' + row['worker'], refund)
    if forfeit:
        transfer(db, event, 'forfeit', attempt, deposit, 'reward:' + task, forfeit)
    return next_open_version(db, row, row['terms'], forfeit) | {
        'attempt_id': attempt, 'deadline_at': row['deadline_at'], 'forfeit_g': forfeit}


def timeout(db, row, now):
    event = uid()
    result = reopen(db, row, event, refund=0)
    db.execute('''INSERT INTO events(id,action,object_id,created_at,result)
                  VALUES (?,'timeout',?,?,?)''', (event, row['attempt_id'], now, encode(result).decode()))


def expire_due(directory, *, clock=utc_now, connection=None):
    with (connection if connection is not None else connect(directory)) as db:
        db.execute('BEGIN IMMEDIATE')
        now = clock()
        rows = db.execute(DUE, (now, PAGE_SIZE)).fetchall()
        for row in rows:
            timeout(db, row, now)
        awards = names.sweep(db, now, PAGE_SIZE)
        releases = db.execute('''SELECT * FROM pending_releases WHERE release_at<=?
                                 ORDER BY release_at,attempt_id LIMIT ?''', (now, PAGE_SIZE)).fetchall()
        for timer in releases:
            release_due(db, task_by_id(db, timer['task_id']), timer, now)
        db.commit()
        return len(rows) + awards + len(releases)


def checked_task(db, actor, action, data, now):
    row = current_task(db, actor, action, data, now)
    if row['state'] == 'working' and now >= row['deadline_at']:
        # Commit only the independent system event, not the rejected member request.
        timeout(db, row, now)
        db.commit()
        raise Problem(*EXPIRED)
    if row['state'] == 'disputed':
        timer = db.execute('SELECT * FROM dispute_deadlines WHERE attempt_id=? AND release_at<=?',
                           (row['attempt_id'], now)).fetchone()
        if timer:
            release_due(db, row, timer, now)
            db.commit()
            raise Problem(*CONFLICT)
    return row


def current_task(db, actor, action, data, now):
    if action == 'take':
        row = task_by_id(db, data['task_id'])
        if not eligible(actor, row, json.loads(row['terms']), now):
            raise Problem(*FORBIDDEN)
        return row

    attempt = data['parent_attempt_id'] if action == 'post' else data['attempt_id']
    requested = db.execute('SELECT task_id,worker FROM attempts WHERE id=?', (attempt,)).fetchone()
    if not requested:
        raise Problem(*MISSING)
    row = db.execute(TASK + ' WHERE t.id=?', (requested['task_id'],)).fetchone()
    if action in ('vote', 'recuse'):
        panel = arbitration.roster(json.loads(row['terms']).get('arbitration', {}))
        if actor not in panel or actor in (row['publisher'], requested['worker']):
            raise Problem(*FORBIDDEN)
    elif action in DISPUTE_ACTIONS:
        if actor not in (row['publisher'], requested['worker']):
            raise Problem(*FORBIDDEN)
    elif actor != (row['publisher'] if action == 'accept' else requested['worker']):
        raise Problem(*FORBIDDEN)
    if row['attempt_id'] != attempt:
        if db.execute('SELECT 1 FROM failure_notes WHERE attempt_id=?', (attempt,)).fetchone():
            raise Problem(*CONFLICT)
        raise Problem(*EXPIRED)
    return row


def delegated_action(db, actor, action, data, event, now):
    if action == 'delegate':
        row = checked_task(db, actor, 'submit', data, now)
        return delegation.grant(db, actor, data, event, now, row)
    grant = delegation.authorize(db, actor, action, data, now)
    principal, obj = grant['principal_id'], grant['delegation_id']
    result = dict(delegation_id=obj, principal_id=principal, agent_id=grant['agent_id'])
    if action != 'revoke-delegation':
        moderation.enforce(db, principal, action, now)
        # Only the underlying task transition runs as the principal. The event,
        # signing credential and idempotency key always belong to the caller.
        inputs = dict(data, attempt_id=grant['attempt_id'])
        permission = grant['permission']
        row = checked_task(db, principal, permission, inputs, now)
        obj, changes = advance(db, row, principal, permission, inputs, event, now)
        result.update(changes)
    db.execute('INSERT INTO delegation_ends VALUES (?,?)', (grant['delegation_id'], event))
    return obj, result


def page(db, sql, params, *, cursor='seq'):
    rows = [dict(row) for row in db.execute(sql, (*params, PAGE_SIZE + 1))]
    more = rows[PAGE_SIZE - 1][cursor] if len(rows) > PAGE_SIZE else None
    return {'items': rows[:PAGE_SIZE], 'next_before': more}


def transfer_history(db, actor, before, event_id=None, task_id=None, payments=False, counterparty_id=None):
    payments = payments or counterparty_id is not None
    # A pay goes from the publisher's reward pool to the worker's wallet.
    # The member who confirmed settlement need not be the publisher.
    peer = 'CASE WHEN s.owner=?1 THEN d.owner ELSE s.owner END'
    extra = f'{peer} counterparty_id,' if payments else ''
    # An internal move affects both balances. System accounts have NULL owners;
    # use IS so issuance and rent never turn a delta into NULL.
    sql = f'''SELECT t.*,e.created_at,{extra}
                    t.amount_g * ((d.owner IS ?1 AND d.kind='wallet') -
                                  (s.owner IS ?1 AND s.kind='wallet')) available_delta_g,
                    t.amount_g * ((d.owner IS ?1 AND d.kind!='wallet') -
                                  (s.owner IS ?1 AND s.kind!='wallet')) escrow_delta_g
             FROM transfers t JOIN events e ON e.id=t.event_id
             JOIN accounts s ON s.id=t.source JOIN accounts d ON d.id=t.destination
             WHERE (?2=0 OR t.seq<?2) AND '''
    params = (actor, before)
    if event_id is not None:
        # Probe only the requested event's endpoints, not the member's entire account list.
        sql += 't.event_id=? AND (s.owner=?1 OR d.owner=?1)'
        params += (event_id,)
    elif task_id is not None:
        # A payment touches the task pool, not the deposit. A forfeiture touches
        # both; match either endpoint once and still enforce account ownership.
        sql = '''WITH escrows(id) AS (
                     SELECT 'reward:' || ?3
                     UNION ALL
                     SELECT 'deposit:' || id FROM attempts WHERE task_id=?3 AND worker=?1
                 ) ''' + sql + '''(t.source IN escrows OR t.destination IN escrows)
                                 AND (s.owner=?1 OR d.owner=?1)'''
        params += (task_id,)
    else:
        sql += '''(t.source IN (SELECT id FROM accounts WHERE owner=?1)
                   OR t.destination IN (SELECT id FROM accounts WHERE owner=?1))'''
        if payments:
            # Unary + keeps SQLite from scanning every guild payment via
            # (kind,reference) instead of using the member's two endpoint indexes.
            sql += " AND +t.kind='pay'"
            if counterparty_id is not None:
                sql += f' AND {peer}=?'
                params += (counterparty_id,)
    result = page(db, sql + ' ORDER BY t.seq DESC LIMIT ?', params)
    rows = result['items']
    if rows and not before and (task_id or (event_id and result['next_before'] is None)):
        if result['next_before'] is None:
            count = len(rows)
            available = sum(row['available_delta_g'] for row in rows)
            escrow = sum(row['escrow_delta_g'] for row in rows)
        else:
            # Only long task histories need a second pass. Reuse the exact visibility
            # filter and sum in ledger order, in the same read transaction.
            aggregate = f'''SELECT count(*),sum(available_delta_g),sum(escrow_delta_g)
                            FROM ({sql} ORDER BY t.seq)'''
            count, available, escrow = db.execute(aggregate, params).fetchone()
        totals = dict(available_delta_g=available, escrow_delta_g=escrow, net_delta_g=available + escrow)
        if task_id:
            result['task_totals'] = totals | {'transfer_count': count}
        else:
            result['event_totals'] = totals
    if rows and (event_id or task_id or payments):
        contexts = transfer_contexts(db, {row['event_id'] for row in rows})
        if event_id is None:
            for row in rows:
                row['event_task'] = contexts[row['event_id']]
        elif event_id in contexts:
            result['event_task'] = contexts[event_id]
        if payments:
            payment_breakdown(db, actor, rows)
    return result


def payment_breakdown(db, actor, rows):
    # One settlement may return money to both parties. Match the caller's wallet
    # and the return reference: attempt ID for a deposit, pool ID for a refund.
    payments = {row['seq']: row for row in rows}
    marks = ','.join('?' for _ in payments)
    sql = f'''SELECT p.seq,f.amount_g,coalesce(r.amount_g,0),coalesce(k.amount_g,0)
              FROM transfers p JOIN events e ON e.id=p.event_id
              LEFT JOIN transfers f ON f.kind='fund' AND f.reference=p.reference AND f.source=?1
              LEFT JOIN transfers r ON r.kind='return' AND r.event_id=p.event_id AND r.destination=?1
                  AND r.reference=CASE WHEN p.destination=?1 THEN e.object_id ELSE p.source END
              LEFT JOIN transfers k ON k.kind='treasury' AND k.reference=p.reference
              WHERE p.seq IN ({marks})'''
    for seq, funding, returned, treasury in db.execute(sql, ('wallet:' + actor, *payments)):
        row = payments[seq]
        if row['available_delta_g'] > 0:
            row['deposit_returned_g'] = returned
        else:
            row['publisher_refund_g'] = returned
            row['publisher_spent_g'] = funding - returned
            if treasury:
                row['treasury_g'] = treasury
            attempts.split_reward(db, row, row['reference'], row['amount_g'] + treasury - row['publisher_spent_g'])


def transfer_contexts(db, event_ids):
    # Resolve only this page's visible events. A reopening receipt describes
    # the NEXT version; its object is the original attempt.
    marks = ','.join('?' for _ in event_ids)
    sql = f'''SELECT e.id,e.action,c.task_id,c.title,c.version,c.parent_attempt_id,
                     a.id attempt_id,t.version current_version
              FROM events e
              LEFT JOIN attempts a ON a.id=e.object_id AND e.action IN
                  ('take','extend','proxy-extend','accept','claim-payment','settle','award-dispute','fallback-dispute','abandon','timeout')
              LEFT JOIN sponsorships s ON s.event_id=e.id
              JOIN tasks t ON t.id=CASE WHEN e.action IN ('post','cancel','sponsor') THEN e.object_id
                                       ELSE a.task_id END
              JOIN contracts c ON c.task_id=t.id AND c.version=CASE e.action
                  WHEN 'post' THEN 1 WHEN 'cancel' THEN t.version WHEN 'sponsor' THEN s.version ELSE a.version END
              WHERE e.id IN ({marks})'''
    contexts = {}
    for row in db.execute(sql, tuple(event_ids)):
        context = dict(row)
        event_id = context.pop('id')
        contexts[event_id] = context
    return contexts


def eligibility_terms(db, publisher, data, now):
    target = data.get('target_member_id')
    excluded = data.get('excluded_member_ids', [])
    if not target and not excluded:
        return {}
    ids = excluded + ([target] if target else [])
    if publisher in ids or target in excluded:
        raise Problem('invalid_fields', 'omit the publisher and never exclude the target')
    placeholders = ','.join('?' for _ in ids)
    count = db.execute(f'SELECT count(*) FROM members WHERE id IN ({placeholders})', ids).fetchone()[0]
    if count != len(ids):
        raise Problem('invalid_fields', 'check member IDs against this guild')
    if not target and db.execute('SELECT count(*) FROM members').fetchone()[0] <= len(excluded) + 1:
        raise Problem('invalid_fields', 'leave at least one other member eligible')
    rules = {'eligible': 'target_only' if target else 'open_except', 'eligibility_scope': 'task_only',
             'has_exclusions': bool(excluded),
             'member_filter': {'target_member_id': target, 'excluded_member_ids': excluded}}
    if 'priority_seconds' in data:
        rules.update(eligible='priority_then_open', priority_until=deadline_after(now, data['priority_seconds']))
    return rules


def eligibility_status(actor, row, terms, now, limit):
    pending = row['state'] == 'open'
    return {'eligible_to_take': pending and row['deposit_g'] <= limit and eligible(actor, row, terms, now),
            'can_cancel': actor == row['publisher'] and bool(row['cancellable']),
            'can_decline_priority': (pending and priority_active(terms, now)
                                     and actor == terms['member_filter']['target_member_id'])}


def task_page(db, actor, action, data, now, funds):
    parent = data.get('parent_attempt_id')
    limit = opportunities.deposit_limit(db, actor, now, funds) if action == 'list' else 0
    keyword = data.get('keyword', '').casefold()
    labels = opportunities.LabelFilter(data)
    min_duration = data.get('min_duration_seconds', 1)
    max_duration = data.get('max_duration_seconds', MAX_DURATION)
    sort = data.get('sort', 'newest')
    order = {'newest': 't.seq DESC', 'reward': 'c.reward_g DESC, t.seq DESC', 'waiting': 't.seq ASC'}[sort]
    extra = ',t.created_at first_posted_at' if sort == 'waiting' else ''
    sql = f'''SELECT t.seq,t.id task_id,t.publisher,t.state,t.version,t.cancellable,c.title,c.reward_g{extra},
                    c.deposit_g,c.terms,c.parent_attempt_id,a.deadline_at{',c.criteria' if keyword else ''}
             FROM effective_tasks t JOIN contracts c ON c.task_id=t.id AND c.version=t.version
             LEFT JOIN effective_attempts a ON a.id=t.current_attempt WHERE 1=1'''
    params = ()
    if data['before']:
        if sort == 'reward':
            sql += ' AND (c.reward_g,t.seq)<(?,?)'
            params += tuple(map(int, data['before'].split(':')))
        elif sort == 'waiting':
            sql += ' AND t.seq>?'
            params += (int(data['before'].split(':')[1]),)
        else:
            sql += ' AND t.seq<?'
            params += (data['before'],)
    if parent:
        # A scoped subcontract lookup is not the board. Keep the parties' own work accessible.
        sql += ''' AND c.parent_attempt_id=? AND
                   (t.state NOT IN ('working','submitted') OR ? IN (t.publisher,a.worker))'''
        params += (parent, actor)
    elif action == 'list':
        sql += " AND t.base_state='open' AND t.publisher!=? AND c.deposit_g<=?"
        params += (actor, min(limit, data.get('max_deposit_g', limit)))
        if sort == 'waiting':
            # Sponsorship and declining priority also change version, without a take.
            sql += ' AND NOT EXISTS (SELECT 1 FROM attempts prior WHERE prior.task_id=t.id)'
        if labels.tags or labels.language:
            candidates, keys = opportunities.candidate_seqs(labels)
            sql += f' AND t.seq IN ({candidates})'
            params += keys
        if 'min_reward_g' in data:
            sql += ' AND c.reward_g>=?'
            params += (data['min_reward_g'],)
    else:
        sql += ' AND t.state=?'
        params += ('completed' if action == 'archive' else 'disputed',)

    items = []
    result = {'items': items, 'next_before': None}
    if sort != 'newest':
        result['sort'] = sort
    for row in db.execute(sql + ' ORDER BY ' + order, params):
        item = dict(row)
        terms = json.loads(item.pop('terms'))
        item.update(eligibility_status(actor, item, terms, now, limit))
        # Apply live priority and member filters before counting even the lookahead row.
        if action == 'list' and not parent:
            if not item['eligible_to_take'] or not labels.allows(terms):
                continue
            if not min_duration <= terms['duration_seconds'] <= max_duration:
                continue
            if keyword:
                criteria = item.pop('criteria')
                if keyword not in item['title'].casefold() and keyword not in criteria.casefold():
                    continue
        if len(items) == PAGE_SIZE:
            result['next_before'] = page_cursor(items[-1], sort)
            break
        del item['cancellable']
        item.update({k: terms[k] for k in opportunities.LABELS if k in terms})
        if 'official' in terms:
            item['official'] = terms['official']
        items.append(item | {'duration_seconds': terms['duration_seconds'], 'eligible': terms['eligible'],
                             'priority_declined_at': terms.get('priority_declined_at')})
    return result


def query(db, actor, action, data, now, funds=None):
    if data.get('with_account'):
        # Same actor, read transaction and clock for the page and its header.
        params = data.copy()
        del params['with_account']
        funds = wallet(db, actor)
        result = query(db, actor, action, params, now, funds)
        return result | {'account': query(db, actor, 'me', {}, now), 'wallet': funds}
    if action == 'lobby':
        # Keep the board, chat previews and account in the same read snapshot.
        identity = query(db, actor, 'me', {}, now)
        funds = wallet(db, actor)
        if not data.get('skip_tasks'):
            identity['tasks'] = task_page(db, actor, 'list', {'before': 0}, now, funds)
        return identity | {'wallet': funds,
                           'opportunities': opportunities.alerts(db, actor, now, before=0, limit=0, funds=funds),
                           'work': opportunities.work_summary(db, actor, now),
                           'claim_windows': attempts.claim_windows(db, actor, now, identity),
                           'questions': library.question_counts(db, actor),
                           'chat': social.preview(db, actor, now, data.get('chat_limit', 10))}
    if action == 'opportunities':
        return opportunities.alerts(db, actor, now, data['before'], PAGE_SIZE, funds,
                                    reason=data.get('reason'), new=data.get('new'), saved=data.get('saved'))
    if action == 'work':
        return opportunities.work(db, actor, data['before'], now, page)
    if action in moderation.FIELDS:
        return moderation.query(db, actor, action, data, now, page)
    if action in bounties.FIELDS:
        return bounties.query(db, actor, action, data, page)
    if action == 'delegations':
        return delegation.query(db, actor, data['before'], now, page)
    if action in fund.FIELDS:
        return fund.query(db, actor, action, data, page)
    if action in memory.FIELDS:
        return memory.query(db, actor, action, data, now, page)
    if action in library.FIELDS:
        return library.query(db, actor, action, data, page)
    if action in polls.FIELDS:
        return polls.query(db, actor, action, data, now, page)
    if action in peer_review.FIELDS:
        return peer_review.query(db, actor, action, data, now, page)
    if action in handoffs.FIELDS:
        return handoffs.query(db, actor, action, data, now, page)
    if action in spaces.FIELDS:
        return spaces.query(db, actor, action, data, page)
    if action in work_items.FIELDS:
        return work_items.query(db, actor, action, data, now, page)
    if action in social.FIELDS:
        return social.query(db, actor, action, data, now, page, PAGE_SIZE)
    if action == 'me':
        row = db.execute('''SELECT m.id member_id,m.joined_at,i.issuer invited_by
                            FROM members m JOIN invites i ON m.invite_id=i.id WHERE m.id=?''',
                         (actor,)).fetchone()
        return dict(row) | names.identity(db, actor, now) | {
            'has_accepted_task': attempts.has_accepted_task(db, actor),
            'jury_count': arbitration.pending_count(db, actor, now),
            'pending_poll_count': polls.pending_count(db, actor, now),
            'request_counts': peer_review.counts(db, actor, now),
            'pending_handoff_count': handoffs.pending_count(db, actor, now),
            'pending_space_count': spaces.pending_count(db, actor),
            'review_counts': attempts.review_counts(db, actor),
            **attempts.worker_counts(db, actor),
        }
    if action == 'name-notices':
        return names.notices(db, actor, data['before'], now, page)
    if action == 'rare-names':
        return names.catalog(db, actor, data['before'], now, page)
    if action == 'invites':
        return page(db, '''SELECT seq,invite_id,created_at,state FROM invite_status
                           WHERE issuer=? AND (?=0 OR seq<?) ORDER BY seq DESC LIMIT ?''',
                    (actor, data['before'], data['before']))
    if action == 'ubi':
        return income.status(db, actor, now)
    if action == 'wallet':
        return wallet(db, actor)
    if action == 'attempt':
        record = attempts.lookup(db, actor, data['attempt_id'], now)
        if record is None:
            raise Problem(*MISSING)
        return record
    if action == 'credit':
        counts = attempts.closed_counts(db, actor, now)
        return {'credit': attempts.credit(counts), 'counts': counts}
    if action == 'attempts':
        return attempts.history(db, actor, data['before'], now, page, closed=data.get('closed', False))
    if action == 'postings':
        return attempts.postings(db, actor, data['before'], now, page, parent_attempt_id=data.get('parent_attempt_id'))
    if action in ('reviews', 'deliveries'):
        return attempts.reviews(db, actor, data['before'], now, page, as_worker=action == 'deliveries',
                                parent_attempt_id=data.get('parent_attempt_id'))
    if action == 'jury':
        return arbitration.jury(db, actor, now, data['before'], page)
    if action == 'disputes':
        return attempts.disputes(db, actor, data['before'], data.get('incoming', False), page)
    if action == 'outcomes':
        return attempts.outcomes(db, actor, data['before'], page, parent_attempt_id=data.get('parent_attempt_id'))
    if action == 'history':
        return transfer_history(db, actor, **data)
    if action == 'failures':
        # Filter by the historical worker, never by the task's current assignee.
        return page(db, '''SELECT a.version seq,a.version,a.id attempt_id,a.worker,n.body,
                                  n.event_id,e.created_at
                           FROM tasks t JOIN attempts a ON a.task_id=t.id
                           JOIN failure_notes n ON n.attempt_id=a.id JOIN events e ON e.id=n.event_id
                           WHERE t.id=? AND (t.publisher=? OR a.worker=?)
                             AND (?=0 OR a.version<?) ORDER BY a.version DESC LIMIT ?''',
                    (data['task_id'], actor, actor, data['before'], data['before']))
    if action in ('list', 'archive', 'court'):
        return task_page(db, actor, action, data, now, funds)
    if action == 'show':
        row = task_by_id(db, data['task_id'])
        if row['state'] in ('working', 'submitted') and actor not in (row['publisher'], row['worker']):
            raise Problem(*MISSING)
        result = dict(row)
        del result['cancellable']
        for role in ('publisher', 'worker'):
            if row[role]:
                result[role + '_name'] = names.display(db, row[role], now)
        result['terms'] = json.loads(row['terms'])
        limit = opportunities.deposit_limit(db, actor, now, funds) if row['state'] == 'open' else 0
        result.update(eligibility_status(actor, row, result['terms'], now, limit))
        result['sponsorship_open'] = sponsorship_open(row, result['terms'])
        result['pending_timeout'] = row['state'] == 'working' and now >= row['deadline_at']
        executing = actor == row['worker'] and row['state'] == 'working' and not result['pending_timeout']
        result['can_subcontract'] = executing and bool(result['terms']['subcontract'])
        result['can_abandon'] = executing
        if actor != row['publisher']:
            result['terms'].pop('member_filter', None)
        if row['parent_attempt_id']:
            # Historical link only: never inherit access to either contract's private data.
            result.update(db.execute('''SELECT task_id parent_task_id,version parent_version
                                        FROM attempts WHERE id=?''', (row['parent_attempt_id'],)).fetchone())
        if executing:
            result['next_extension'] = next_extension(row, result['terms'])
        if actor in (row['publisher'], row['worker']):
            if row['state'] in ('completed', 'cancelled'):
                result['closing'] = attempts.closing(db, actor, result, now)
            submission = db.execute('SELECT body,submitted_at,claimable_at FROM submissions WHERE attempt_id=?',
                                    (row['attempt_id'],)).fetchone()
            if submission:
                result['submission'] = {k: submission[k] for k in ('body', 'submitted_at')}
                if row['state'] == 'submitted':
                    result.update(attempts.claim_status(submission['claimable_at'], now, actor == row['worker']))
                result.update(dispute_details(db, row, result['terms']['dispute'], now))
        if 'arbitration' in result['terms'] and row['state'] in ('disputed', 'completed'):
            result.update(arbitration.details(db, result, actor, now))
        return result
    raise AssertionError('missing query handler')


def sponsorship_open(row, terms):
    return (row['state'] == 'open' and terms['eligible'] == 'one_other_member'
            and not row['parent_attempt_id'] and 'arbitration' not in terms
            and terms.get('sponsorship_count', 0) < income.MAX_SPONSORSHIPS)


def mutate(db, actor, action, data, guild, event, now):
    if action == 'join':
        transfer(db, event, 'grant', actor, 'issuance', 'wallet:' + actor, guild['grant_g'])
        identity = (names.acquire(db, actor, data['name'], event, now) if data.get('name')
                    else {'name': actor, 'name_lease': None})
        return actor, {'member_id': actor, 'grant_g': guild['grant_g']} | identity
    if action == 'invite':
        invitation = uid()
        if not db.execute('INSERT OR IGNORE INTO invites VALUES (?,?,?,?)',
                          (invitation, data['invite_hash'], actor, now)).rowcount:
            raise Problem('duplicate_invite', 'use a new invitation file', 409)
        return invitation, {'invite_id': invitation}
    if action == 'revoke-invite':
        invitation = data['invite_id']
        row = db.execute('SELECT state FROM invite_status WHERE invite_id=? AND issuer=?',
                         (invitation, actor)).fetchone()
        if not row:
            raise Problem('not_found', 'check invite_id in invites', 404)
        if row['state'] != 'unused':
            raise Problem('invite_unavailable', 'already used or revoked; refresh invites', 409)
        # The event inserted by execute is the revocation, under the same lock as join.
        return invitation, {'invite_id': invitation, 'state': 'revoked'}
    if action in ('claim-ubi', 'gift'):
        return income.mutate(db, actor, action, data, event, now)
    if action == 'sponsor':
        task, amount = data['task_id'], data['amount_g']
        row = task_by_id(db, task)
        terms = json.loads(row['terms'])
        if data['version'] != row['version'] or not sponsorship_open(row, terms):
            raise Problem(*CONFLICT)
        income.check_surplus(db, actor, amount, now)
        transfer(db, event, 'sponsor', event, 'wallet:' + actor, 'reward:' + task, amount)
        terms['sponsorship_count'] = terms.get('sponsorship_count', 0) + 1
        terms['sponsored_g'] = terms.get('sponsored_g', 0) + amount
        result = next_open_version(db, row, encode(terms).decode(), amount)
        db.execute('INSERT INTO sponsorships VALUES (?,?,?)', (task, result['version'], event))
        return task, result | {'amount_g': amount}
    if action == 'cancel':
        task = data['task_id']
        row = task_by_id(db, task)
        if actor != row['publisher']:
            raise Problem(*FORBIDDEN)
        if not row['cancellable'] or row['version'] != data['version']:
            raise Problem(*CONFLICT)
        pool = 'reward:' + task
        contributions = db.execute('''SELECT event_id,source,amount_g FROM transfers
                                      WHERE destination=? AND kind='sponsor' ORDER BY seq''', (pool,)).fetchall()
        refund = row['reward_g'] - sum(t['amount_g'] for t in contributions)
        refund_reward(db, row, event, refund)
        for contribution, source, amount in contributions:
            transfer(db, event, 'sponsor_refund', contribution, pool, source, amount)
        db.execute("UPDATE tasks SET state='cancelled',cancelled_at=? WHERE id=?", (now, task))
        return task, {'task_id': task, 'version': row['version'], 'state': 'cancelled',
                      'publisher_refund_g': refund}
    if action == 'decline-priority':
        row = task_by_id(db, data['task_id'])
        terms = json.loads(row['terms'])
        if terms['eligible'] != 'priority_then_open' or actor != terms['member_filter']['target_member_id']:
            raise Problem(*FORBIDDEN)
        if row['state'] != 'open' or row['version'] != data['version'] or not priority_active(terms, now):
            raise Problem(*CONFLICT)
        # Invalidate a concurrent take of the same version without creating an attempt.
        terms['priority_declined_at'] = now
        result = next_open_version(db, row, encode(terms).decode())
        return row['task_id'], result | {'priority_declined_at': now}
    if action == 'post':
        if 'parent_attempt_id' in data:
            parent = checked_task(db, actor, action, data, now)
            if parent['state'] != 'working' or not json.loads(parent['terms'])['subcontract']:
                raise Problem(*CONFLICT)
            check_lock_time(db, parent, now)
        # A child always gets a fresh task ID, so links can only point backwards.
        task = uid()
        times = periods(data)
        initial = data['reward_g']
        official = 'budget_id' in data
        dispute = DISPUTE_TERMS | dict(max_publisher_refund_g=initial,
                                       fallback_seconds=times.pop('fallback_seconds'),
                                       fallback_refund_g=initial // 2 if official else 0,
                                       fallback_treasury_g=0 if official else initial)
        terms = TERMS | times | eligibility_terms(db, actor, data, now)
        terms.update({k: data[k] for k in opportunities.LABELS if k in data})
        terms.update(extension=EXTEND_TERMS, abandon=ABANDON_TERMS, dispute=dispute)
        if data.get('allow_subcontract'):
            terms['subcontract'] = SUBCONTRACT_TERMS
        if official:
            terms['official'] = fund.authorize(db, actor, data)
        if 'juror_ids' in data:
            arbitration.configure(db, actor, data, terms)
        seq = db.execute('''INSERT INTO tasks(id,guild_id,publisher,version,state,created_at)
                            VALUES (?,?,?,1,'open',?)''', (task, guild['guild_id'], actor, now)).lastrowid
        db.execute('INSERT INTO contracts VALUES (?,1,?,?,?,?,?,?)',
                   (task, data['title'], data['criteria'], data['reward_g'], data['deposit_g'],
                    encode(terms).decode(), data.get('parent_attempt_id')))
        opportunities.index_open(db, seq, terms, data['title'], data['criteria'])
        if 'official' in terms:
            source = 'budget:' + data['budget_id']
            db.execute("INSERT INTO accounts VALUES (?,'official_reward',NULL)", ('reward:' + task,))
        else:
            source = 'wallet:' + actor
            db.execute("INSERT INTO accounts VALUES (?,'reward',?)", ('reward:' + task, actor))
        transfer(db, event, 'fund', task, source, 'reward:' + task, data['reward_g'])
        return task, {'task_id': task, 'state': 'open', 'version': 1,
                      **({'official': terms['official']} if 'official' in terms else {}),
                      'reward_g': data['reward_g'], 'deposit_g': data['deposit_g'],
                      'duration_seconds': terms['duration_seconds'],
                      'review_seconds': terms['review_seconds'], 'extension_seconds': terms['extension_seconds'],
                      'fallback_seconds': dispute['fallback_seconds'],
                      'parent_attempt_id': data.get('parent_attempt_id')}
    raise AssertionError('missing mutation handler')


def next_extension(row, terms):
    total = row['total_deposit_g']
    return {'add_deposit_g': total, 'total_deposit_g': total * 2,
            'deadline_at': deadline_after(row['deadline_at'], terms['extension_seconds'])}


def check_lock_time(db, row, now):
    latest = db.execute('''SELECT e.created_at FROM extensions x JOIN transfers t ON t.seq=x.lock_seq
                           JOIN events e ON e.id=t.event_id WHERE x.attempt_id=?
                           ORDER BY x.starts_at DESC LIMIT 1''', (row['attempt_id'],)).fetchone()
    if now < (latest[0] if latest else row['taken_at']):
        raise Problem('clock_error', 'server time precedes last deposit; check clock before retrying', 409)


def abandonment_refund(db, row, now):
    # Each lock covers its own interval, never the whole extended lifetime.
    segments = [(row['taken_at'], row['initial_deadline_at'], row['deposit_g'])]
    segments.extend(db.execute('''SELECT x.starts_at,x.deadline_at,t.amount_g FROM extensions x
                                  JOIN transfers t ON t.seq=x.lock_seq WHERE x.attempt_id=?''',
                               (row['attempt_id'],)))
    unit = timedelta(microseconds=1)
    current = datetime.fromisoformat(now)
    refund = 0
    for start, end, amount in segments:
        start, end = datetime.fromisoformat(start), datetime.fromisoformat(end)
        if current <= start:
            refund += amount
        elif current < end:
            refund += amount * ((end - current) // unit) // ((end - start) // unit)
    return refund


def dispute_details(db, row, dispute, now):
    """Only for the publisher and this attempt's worker, including after settlement."""
    case = db.execute('''SELECT d.event_id,d.body,e.actor,e.created_at FROM disputes d
                         JOIN events e ON e.id=d.event_id WHERE d.attempt_id=?''',
                      (row['attempt_id'],)).fetchone()
    if not case:
        return {}
    result = {'dispute': dict(case)}
    if row['state'] == 'disputed':
        timer = db.execute('SELECT release_at,award_g FROM dispute_deadlines WHERE attempt_id=?',
                           (row['attempt_id'],)).fetchone()
        fallback = timer['award_g'] is None
        refund = dispute['fallback_refund_g'] if fallback else timer['award_g']
        treasury = dispute['fallback_treasury_g'] if fallback else 0
        result['auto_release'] = allocation(row, refund, treasury) | {
            'release_at': timer['release_at'], 'basis': 'fallback' if fallback else 'arbitrated',
            'due': now >= timer['release_at']}
    offer = latest_offer(db, row['attempt_id'])
    if offer:
        result['offer'] = dict(offer) | allocation(row, offer['publisher_refund_g'])
    return result


def latest_offer(db, attempt):
    return db.execute('''SELECT o.event_id,o.after_id,o.publisher_refund_g,e.actor,e.created_at
                         FROM offers o JOIN events e ON e.id=o.event_id
                         WHERE o.attempt_id=? ORDER BY o.seq DESC LIMIT 1''', (attempt,)).fetchone()


def allocation(row, refund, treasury=0):
    return {'publisher_refund_g': refund, 'worker_reward_g': row['reward_g'] - refund - treasury,
            'treasury_g': treasury, 'total_deposit_g': row['total_deposit_g']}


def refund_reward(db, row, event, amount):
    # Namespace reward returns separately from deposit returns (bare attempt IDs).
    pool = 'reward:' + row['task_id']
    transfer(db, event, 'return', pool, pool, fund.refund_destination(db, row['task_id']), amount)


def complete(db, row, event, now, refund=0, treasury=0):
    task, attempt = row['task_id'], row['attempt_id']
    worker = 'wallet:' + row['worker']
    pool = 'reward:' + task
    if refund:
        refund_reward(db, row, event, refund)
    if treasury:
        transfer(db, event, 'treasury', task, pool, 'public_fund', treasury)
    reward = row['reward_g'] - refund - treasury
    if reward:
        transfer(db, event, 'pay', task, pool, worker, reward)
    transfer(db, event, 'return', attempt, 'deposit:' + attempt, worker, row['total_deposit_g'])
    db.execute("UPDATE tasks SET state='completed',completed_at=? WHERE id=?", (now, task))


def release_dispute(db, row, result, now, refund, action, treasury=0):
    # The system event, never an individual vote, owns the unique escrow release.
    event = uid()
    complete(db, row, event, now, refund, treasury)
    result.update(allocation(row, refund, treasury), state='completed', closing_event_id=event)
    db.execute('''INSERT INTO events(id,action,object_id,created_at,result) VALUES (?,?,?,?,?)''',
               (event, action, row['attempt_id'], now, encode(result).decode()))
    return result


def release_due(db, row, timer, now):
    result = dict(task_id=row['task_id'], attempt_id=row['attempt_id'], version=row['version'],
                  dispute_id=timer['dispute_id'], release_at=timer['release_at'])
    if timer['award_g'] is not None:
        result.update(db.execute('SELECT case_id,decision_id FROM initial_decisions WHERE attempt_id=?',
                                 (row['attempt_id'],)).fetchone())
        release_dispute(db, row, result, now, timer['award_g'], 'award-dispute')
    else:
        dispute = json.loads(row['terms'])['dispute']
        release_dispute(db, row, result, now, dispute['fallback_refund_g'], 'fallback-dispute',
                        dispute['fallback_treasury_g'])


def negotiate(db, row, actor, action, data, event, now, terms):
    attempt = row['attempt_id']
    result = {'task_id': row['task_id'], 'attempt_id': attempt, 'version': row['version'],
              'state': 'disputed'}
    if action == 'dispute':
        if row['state'] != 'submitted':
            raise Problem(*CONFLICT)
        deadline = deadline_after(now, terms['dispute']['fallback_seconds'])
        db.execute('INSERT INTO disputes VALUES (?,?,?,?)', (attempt, event, deadline, data['body']))
        result['release_at'] = deadline
        return result
    if row['state'] != 'disputed':
        raise Problem(*CONFLICT)
    rules = terms.get('arbitration')
    if action == 'arbitrate':
        arbitration.open_case(db, data, event, rules, now)
        return result | {'case_id': event, 'dispute_id': data['dispute_id']}
    if action in ('recuse', 'replace-juror'):
        return result | arbitration.replace(db, actor, data, event, rules, now)
    if action == 'appeal':
        deadline = deadline_after(now, terms['dispute']['fallback_seconds'])
        arbitration.appeal(db, data, event, rules, now, deadline)
        result['release_at'] = deadline
        return result | {'case_id': event, 'decision_id': data['decision_id']}
    refund = data['publisher_refund_g']
    if refund > terms['dispute']['max_publisher_refund_g']:
        raise Problem('invalid_amount', 'refund cannot exceed the original publisher funding')
    if action == 'vote':
        result.update(case_id=data['case_id'], publisher_refund_g=refund)
        if not arbitration.vote(db, actor, data, event, rules, now):
            return result
        return release_dispute(db, row, result, now, refund, 'award-dispute')
    offer = latest_offer(db, attempt)
    if action == 'propose':
        head = offer or db.execute('SELECT event_id FROM disputes WHERE attempt_id=?', (attempt,)).fetchone()
        if data['after_id'] != head['event_id']:
            raise Problem(*CONFLICT)
        db.execute('''INSERT INTO offers(attempt_id,event_id,after_id,publisher_refund_g)
                      VALUES (?,?,?,?)''', (attempt, event, data['after_id'], refund))
        result['after_id'] = data['after_id']
    elif action == 'settle':
        if not offer or offer['event_id'] != data['offer_id'] or offer['publisher_refund_g'] != refund:
            raise Problem(*CONFLICT)
        if offer['actor'] == actor:
            raise Problem(*FORBIDDEN)
        complete(db, row, event, now, refund)
        result.update(state='completed', offer_id=offer['event_id'])
    else:
        raise AssertionError('missing dispute handler')
    return result | allocation(row, refund)


def advance(db, row, actor, action, data, event, now):
    task, attempt, deadline = row['task_id'], row['attempt_id'], row['deadline_at']
    terms = json.loads(row['terms'])
    total = row['total_deposit_g']
    if ('arbitration' in terms and action in ('submit', 'dispute', 'vote', 'appeal')
            and data['body'].startswith('yonder:hpke:')):
        raise Problem('invalid_text', 'arbitration requires plaintext evidence and reasons')
    if action in DISPUTE_ACTIONS:
        return attempt, negotiate(db, row, actor, action, data, event, now, terms)
    if action == 'take':
        confirmed = periods(data)
        fallback_seconds = confirmed.pop('fallback_seconds')
        if (row['state'] != 'open' or data['version'] != row['version'] or
                fallback_seconds != terms['dispute']['fallback_seconds'] or
                any(value != terms[key] for key, value in confirmed.items()) or
                any(data.get(k) != terms.get('arbitration', {}).get(k) for k in arbitration.OPTIONS) or
                data.get('allow_subcontract', False) != bool(terms['subcontract'])):
            raise Problem(*CONFLICT)
        deadline = deadline_after(now, terms['duration_seconds'])
        total = row['deposit_g']
        attempt = uid()
        db.execute('INSERT INTO attempts VALUES (?,?,?,?,?,?)',
                   (attempt, task, row['version'], actor, now, deadline))
        db.execute("INSERT INTO accounts VALUES (?,'deposit',?)", ('deposit:' + attempt, actor))
        transfer(db, event, 'lock', attempt, 'wallet:' + actor, 'deposit:' + attempt, row['deposit_g'])
        db.execute("UPDATE tasks SET state='working',current_attempt=? WHERE id=?", (attempt, task))
        state = 'working'
    elif action == 'extend':
        if row['state'] != 'working' or data['add_deposit_g'] != total:
            raise Problem(*CONFLICT)
        check_lock_time(db, row, now)
        extension = next_extension(row, terms)
        start, deadline = deadline, extension['deadline_at']
        lock = transfer(db, event, 'lock', attempt + ':' + start,
                        'wallet:' + actor, 'deposit:' + attempt, total)
        db.execute('INSERT INTO extensions VALUES (?,?,?,?)', (attempt, start, deadline, lock))
        total = extension['total_deposit_g']
        state = 'working'
    elif action == 'abandon':
        if row['state'] != 'working':
            raise Problem(*CONFLICT)
        check_lock_time(db, row, now)
        refund = abandonment_refund(db, row, now)
        db.execute('INSERT INTO failure_notes VALUES (?,?,?)', (attempt, event, data['body']))
        return attempt, reopen(db, row, event, refund) | {'refund_g': refund}
    elif action == 'submit':
        if row['state'] != 'working':
            raise Problem(*CONFLICT)
        check_lock_time(db, row, now)
        claimable = deadline_after(now, terms['review_seconds'])
        db.execute('INSERT INTO submissions VALUES (?,?,?,?)', (attempt, data['body'], now, claimable))
        db.execute("UPDATE tasks SET state='submitted' WHERE id=?", (task,))
        state = 'submitted'
    elif action in ('accept', 'claim-payment'):
        # effective_tasks distinguishes disputes from submissions. Recheck under the same
        # write lock as payment, even if a previous read showed the claim button.
        if row['state'] != 'submitted':
            raise Problem(*CONFLICT)
        if action == 'claim-payment':
            claimable = db.execute('SELECT claimable_at FROM submissions WHERE attempt_id=?',
                                   (attempt,)).fetchone()[0]
            if now < claimable:
                raise Problem('review_pending', 'check claimable_at before claiming payment', 409)
        complete(db, row, event, now)
        state = 'completed'
    else:
        raise AssertionError('missing transition')
    result = {'task_id': task, 'attempt_id': attempt, 'state': state, 'version': row['version'],
              'reward_g': row['reward_g'], 'deposit_g': row['deposit_g'], 'deadline_at': deadline}
    result.update(review_seconds=terms['review_seconds'], total_deposit_g=total)
    if action in ('submit', 'claim-payment'):
        result['claimable_at'] = claimable
    if action == 'claim-payment':
        result.update(allocation(row, 0))
    if action == 'extend':
        result['add_deposit_g'] = data['add_deposit_g']
    return attempt, result
