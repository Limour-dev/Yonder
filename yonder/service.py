"""Authenticated operations. The caller supplies neither actor nor clock."""

import json
import re

from .common import REQUEST_KEY, WRITES, digest, encode, valid_secret
from .store import MAX_G, Problem, connect, transfer, uid, utc_now, wallet

# Lengths in Unicode code points. IDs and stored invite digests are hex strings.
FIELDS = {
    'join': {'invite': 71, 'name': 64}, 'invite': {'invite_hash': 64},
    'me': {}, 'wallet': {}, 'history': {'before': int}, 'list': {'before': int},
    'post': {'title': 120, 'criteria': 4096, 'reward_g': int, 'deposit_g': int},
    'show': {'task_id': 32}, 'take': {'task_id': 32, 'version': int},
    'submit': {'attempt_id': 32, 'body': 8192}, 'accept': {'attempt_id': 32},
}
TERMS = {
    'template': 'm1-test-v1', 'currency': 'G', 'delivery': 'text',
    'eligible': 'one_other_member', 'acceptance': 'manual_publisher',
    'release': 'pay_reward_and_return_deposit_on_accept',
    'deadline': None, 'cancellation': False, 'dispute': False, 'subcontract': False,
    'rights': 'nonexclusive_use', 'contract_visibility': 'members',
    'delivery_visibility': 'parties',
}
UNAUTHORIZED = ('unauthorized', 'check member.key and guild', 401)
FORBIDDEN = ('forbidden', 'check your role in this operation', 403)
CONFLICT = ('state_changed', 'refresh the task and check its version and attempt', 409)
MISSING = ('not_found', 'check the task or attempt ID', 404)
PAGE_SIZE = 20


def validate(action, data, key):
    if action not in FIELDS:
        raise Problem('unknown_action', 'check CLI help', 404)
    if action in WRITES and not REQUEST_KEY.fullmatch(key):
        raise Problem('invalid_key', 'provide a stable Idempotency-Key')
    if type(data) is not dict or data.keys() != FIELDS[action].keys():
        raise Problem('invalid_fields', 'check required fields and remove extra ones')
    for field, limit in FIELDS[action].items():
        value = data[field]
        if limit is int:
            lower = 0 if field == 'before' else 1
            if type(value) is not int or not lower <= value <= MAX_G:
                raise Problem('invalid_integer', f'{field}: expected integer {lower}..{MAX_G}')
        elif (type(value) is not str or not value.strip() or '\x00' in value or len(value) > limit
              or (field.endswith(('_id', '_hash')) and
                  (len(value) != limit or not re.fullmatch('[a-f0-9]+', value)))):
            raise Problem('invalid_text', f'check {field} format and length (max {limit})')
    if action == 'join' and not valid_secret(data['invite'], 'invite'):
        raise Problem('invalid_invite', 'check invitation file', 403)


def register(db, token_hash, data, now):
    invitation = db.execute('''SELECT i.id FROM invites i LEFT JOIN members m ON m.invite_id=i.id
                               WHERE i.digest=? AND m.id IS NULL''',
                            (digest(data['invite']),)).fetchone()
    if not invitation:
        raise Problem('invalid_invite', 'request a fresh unused invitation', 403)
    actor, credential = uid(), uid()
    db.execute('INSERT INTO members VALUES (?,?,?,?)', (actor, data['name'], invitation[0], now))
    db.execute('INSERT INTO credentials VALUES (?,?,?,NULL)', (credential, actor, token_hash))
    db.execute("INSERT INTO accounts VALUES (?,'wallet',?)", ('wallet:' + actor, actor))
    return actor, credential


def execute(directory, token, action, data, key='', *, clock=utc_now):
    validate(action, data, key)
    if not valid_secret(token, 'member'):
        raise Problem(*UNAUTHORIZED)
    token_hash = digest(token)
    writing = action in WRITES
    with connect(directory) as db:
        db.execute('BEGIN IMMEDIATE' if writing else 'BEGIN')
        now = clock()
        auth = db.execute('SELECT member_id,id,revoked_at FROM credentials WHERE digest=?',
                          (token_hash,)).fetchone()
        if auth and auth['revoked_at'] is None:
            actor, credential = auth['member_id'], auth['id']
        elif not auth and action == 'join':
            actor, credential = register(db, token_hash, data, now)
        else:
            raise Problem(*UNAUTHORIZED)

        guild = dict(db.execute('SELECT * FROM genesis').fetchone())
        origin = {name: guild[name] for name in ('node_id', 'guild_id', 'currency', 'policy')}
        if not writing:
            return origin | query(db, actor, action, data)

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

        event = uid()
        obj, changes = mutate(db, actor, action, data, guild, event, now)
        result = origin | changes | {'event_id': event, 'at': now}
        db.execute('INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?)',
                   (event, actor, credential, action, key, request_hash, obj, now,
                    encode(result).decode()))
        db.commit()
        return result


TASK = '''SELECT t.id task_id,t.publisher,t.state,t.version,t.created_at,t.completed_at,
                 c.title,c.criteria,c.reward_g,c.deposit_g,c.terms,
                 a.id attempt_id,a.worker,a.taken_at
          FROM tasks t JOIN contracts c ON c.task_id=t.id AND c.version=t.version
          LEFT JOIN attempts a ON a.id=t.current_attempt'''


def page(db, sql, params):
    rows = [dict(row) for row in db.execute(sql, (*params, PAGE_SIZE + 1))]
    more = rows[PAGE_SIZE - 1]['seq'] if len(rows) > PAGE_SIZE else None
    return {'items': rows[:PAGE_SIZE], 'next_before': more}


def query(db, actor, action, data):
    if action == 'me':
        return dict(db.execute('''SELECT m.id member_id,m.name,m.joined_at,i.issuer invited_by
                                  FROM members m JOIN invites i ON m.invite_id=i.id WHERE m.id=?''',
                               (actor,)).fetchone())
    if action == 'wallet':
        return wallet(db, actor)
    if action == 'history':
        return page(db, '''SELECT t.*,e.created_at FROM transfers t JOIN events e ON e.id=t.event_id
                           WHERE (t.source IN (SELECT id FROM accounts WHERE owner=?)
                               OR t.destination IN (SELECT id FROM accounts WHERE owner=?))
                             AND (?=0 OR t.seq<?) ORDER BY t.seq DESC LIMIT ?''',
                    (actor, actor, data['before'], data['before']))
    if action == 'list':
        return page(db, '''SELECT t.seq,t.id task_id,t.state,t.version,c.title,c.reward_g,c.deposit_g
                           FROM tasks t JOIN contracts c ON c.task_id=t.id AND c.version=t.version
                           WHERE (?=0 OR t.seq<?) ORDER BY t.seq DESC LIMIT ?''',
                    (data['before'], data['before']))
    if action == 'show':
        row = db.execute(TASK + ' WHERE t.id=?', (data['task_id'],)).fetchone()
        if not row:
            raise Problem(*MISSING)
        result = dict(row)
        result['terms'] = json.loads(row['terms'])
        if actor in (row['publisher'], row['worker']):
            submission = db.execute('SELECT body,submitted_at FROM submissions WHERE attempt_id=?',
                                    (row['attempt_id'],)).fetchone()
            if submission:
                result['submission'] = dict(submission)
        return result
    raise AssertionError('missing query handler')


def mutate(db, actor, action, data, guild, event, now):
    if action == 'join':
        transfer(db, event, 'grant', actor, 'issuance', 'wallet:' + actor, guild['grant_g'])
        return actor, {'member_id': actor, 'grant_g': guild['grant_g']}
    if action == 'invite':
        root = db.execute('''SELECT 1 FROM members m JOIN invites i ON m.invite_id=i.id
                             WHERE m.id=? AND i.issuer IS NULL''', (actor,)).fetchone()
        if not root:
            raise Problem(*FORBIDDEN)
        invitation = uid()
        if not db.execute('INSERT OR IGNORE INTO invites VALUES (?,?,?,?)',
                          (invitation, data['invite_hash'], actor, now)).rowcount:
            raise Problem('duplicate_invite', 'use a new invitation file', 409)
        return invitation, {'invite_id': invitation}
    if action == 'post':
        task = uid()
        db.execute('''INSERT INTO tasks(id,guild_id,publisher,version,state,created_at)
                      VALUES (?,?,?,1,'open',?)''', (task, guild['guild_id'], actor, now))
        db.execute('INSERT INTO contracts VALUES (?,1,?,?,?,?,?)',
                   (task, data['title'], data['criteria'], data['reward_g'], data['deposit_g'],
                    encode(TERMS).decode()))
        db.execute("INSERT INTO accounts VALUES (?,'reward',?)", ('reward:' + task, actor))
        transfer(db, event, 'fund', task, 'wallet:' + actor, 'reward:' + task, data['reward_g'])
        return task, {'task_id': task, 'state': 'open', 'version': 1,
                      'reward_g': data['reward_g'], 'deposit_g': data['deposit_g']}

    if action == 'take':
        row = db.execute(TASK + ' WHERE t.id=?', (data['task_id'],)).fetchone()
        if not row:
            raise Problem(*MISSING)
        if row['publisher'] == actor:
            raise Problem(*FORBIDDEN)
        if row['state'] != 'open' or data['version'] != row['version']:
            raise Problem(*CONFLICT)
        task, attempt = row['task_id'], uid()
        db.execute('INSERT INTO attempts VALUES (?,?,?,?,?)',
                   (attempt, task, row['version'], actor, now))
        db.execute("INSERT INTO accounts VALUES (?,'deposit',?)", ('deposit:' + attempt, actor))
        transfer(db, event, 'lock', attempt, 'wallet:' + actor, 'deposit:' + attempt, row['deposit_g'])
        db.execute("UPDATE tasks SET state='working',current_attempt=? WHERE id=?", (attempt, task))
        state = 'working'
    else:
        attempt = data['attempt_id']
        row = db.execute(TASK + ' WHERE t.current_attempt=?', (attempt,)).fetchone()
        if not row:
            raise Problem(*MISSING)
        task = row['task_id']
        if action == 'submit':
            if actor != row['worker']:
                raise Problem(*FORBIDDEN)
            if row['state'] != 'working':
                raise Problem(*CONFLICT)
            db.execute('INSERT INTO submissions VALUES (?,?,?)', (attempt, data['body'], now))
            db.execute("UPDATE tasks SET state='submitted' WHERE id=?", (task,))
            state = 'submitted'
        elif action == 'accept':
            if actor != row['publisher']:
                raise Problem(*FORBIDDEN)
            if row['state'] != 'submitted':
                raise Problem(*CONFLICT)
            worker = 'wallet:' + row['worker']
            transfer(db, event, 'pay', task, 'reward:' + task, worker, row['reward_g'])
            transfer(db, event, 'return', attempt, 'deposit:' + attempt, worker, row['deposit_g'])
            db.execute("UPDATE tasks SET state='completed',completed_at=? WHERE id=?", (now, task))
            state = 'completed'
        else:
            raise AssertionError('missing mutation handler')
    return attempt, {'task_id': task, 'attempt_id': attempt, 'state': state, 'version': row['version'],
                     'reward_g': row['reward_g'], 'deposit_g': row['deposit_g']}
