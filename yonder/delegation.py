"""Single-use grants. The caller never acquires the principal's identity or read scope."""

import json

from . import jury_pool, moderation
from .codes import PERMISSION
from .common import deadline_after
from .outages import tick
from . import originals
from .parameters import check_fields
from .store import Problem
from .task_state import CONFLICT, check_execution_time, execution_clock_ok, next_extension
from .transitions import advance, checked_task

FIELDS = {
    'delegations': {'before': int},
    'delegate': {'attempt_id': 16, 'agent_id': 16, 'permission': 6, 'duration_seconds': int},
    'revoke-delegation': {'delegation_id': 16},
    'proxy-submit': {'delegation_id': 16, 'body': originals.validate},
    'proxy-extend': {'delegation_id': 16, 'add_deposit_g': int},
}
GRANTS = '''SELECT g.*,a.task_id,a.taken_at,i.created_at issued_at,c.title,a.deadline_at,e.id closing_event_id,
                   CASE WHEN e.action=30 THEN 'revoked'
                        WHEN e.id IS NOT NULL THEN 'used'
                        WHEN g.expires_at<=?1 THEN 'expired'
                        WHEN t.current_attempt IS NOT g.attempt_id OR t.state!=1 OR a.deadline_at<=?2
                             OR (g.permission=1 AND g.amount_g!=(SELECT sum(amount_g) FROM transfers
                                  WHERE destination=g.attempt_id)) THEN 'stale'
                        ELSE 'active' END state
            FROM delegations g JOIN effective_attempts a ON a.id=g.attempt_id
            JOIN events i ON i.id=g.delegation_id
            JOIN tasks t ON t.id=a.task_id JOIN contracts c ON c.task_id=a.task_id AND c.version=a.version
            LEFT JOIN delegation_ends x USING(delegation_id) LEFT JOIN events e ON e.id=x.event_id'''


def validate(action, data, key):
    fields = FIELDS[action].copy()
    if action == 'delegate' and data.get('permission') == 'extend':
        fields['add_deposit_g'] = int
    if action == 'delegations' and 'with_account' in data:
        fields['with_account'] = bool
    check_fields(data, fields)


def first_pending(db, actor, now):
    # Use the same price and attempt checks as delegations; grants expire in UTC.
    row = db.execute(f'''SELECT delegation_id,attempt_id,principal_id,taken_at,expires_at,deadline_at
                         FROM ({GRANTS} WHERE g.agent_id=?3 AND g.expires_at>?1)
                         WHERE state='active' ORDER BY expires_at,seq LIMIT 1''',
                     (now, tick(db, now), actor)).fetchone()
    if row:
        item = dict(row)
        attempt = dict(attempt_id=item['attempt_id'], worker=item.pop('principal_id'), taken_at=item.pop('taken_at'))
        item['state'] = 'active' if execution_clock_ok(db, attempt, now) else 'clock_error'
        return item


def query(db, actor, action, data, now, page):
    before = data['before']
    result = page(db, GRANTS + ''' WHERE (g.principal_id=?3 OR g.agent_id=?3) AND (?4=0 OR g.seq<?4)
                                   ORDER BY g.seq DESC LIMIT ?''', (now, tick(db, now), actor, before))
    for grant in result['items']:
        grant['permission'] = PERMISSION[grant['permission']]
        grant['can_revoke'] = (actor == grant['principal_id'] and grant['closing_event_id'] is None
                               and now >= grant['issued_at'])
        attempt = dict(attempt_id=grant['attempt_id'], worker=grant['principal_id'], taken_at=grant.pop('taken_at'))
        if grant['state'] == 'active' and not execution_clock_ok(db, attempt, now):
            grant['state'] = 'clock_error'
    return result


def mutate(db, actor, action, data, event, now):
    if action == 'delegate':
        row = checked_task(db, actor, 'submit', data, now)
        if row['state'] == 'working':
            check_execution_time(db, row, now)
            if data['permission'] == 'extend' and not next_extension(db, row, json.loads(row['terms'])):
                raise Problem(*CONFLICT)
        return issue(db, actor, data, event, now, row)
    grant = authorize(db, actor, action, data, now)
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
    db.execute('INSERT INTO delegation_ends(delegation_id,event_id) VALUES (?,?)', (grant['delegation_id'], event))
    return obj, result


def issue(db, actor, data, event, now, row):
    agent, permission = data['agent_id'], data['permission']
    terms = json.loads(row['terms'])
    if row['state'] != 'working':
        raise Problem('state_changed', 'select a working attempt', 409)
    if (agent in (actor, row['publisher']) or 'member_filter' in terms or 'official' in terms
            or jury_pool.judging_tree(db, row['task_id'], agent)
            or not db.execute('SELECT 1 FROM members WHERE id=?', (agent,)).fetchone()):
        raise Problem('forbidden', 'choose an independent agent on an unrestricted, non-official task', 403)
    amount = data.get('add_deposit_g', 0)
    if permission == 'extend':
        if amount != row['total_deposit_g']:
            raise Problem('state_changed', 'check the next extension amount', 409)
    elif permission != 'submit' or amount:
        raise Problem('invalid_fields', 'authorize submit without spending or one exact extension')
    expiry = deadline_after(now, data['duration_seconds'])
    db.execute('''INSERT INTO delegations(delegation_id,principal_id,agent_id,attempt_id,permission,amount_g,expires_at)
                  VALUES (?,?,?,?,?,?,?)''', (event, actor, agent, row['attempt_id'], PERMISSION.index(permission), amount, expiry))
    return event, dict(data, delegation_id=event, principal_id=actor, expires_at=expiry)


def authorize(db, actor, action, data, now):
    grant = db.execute(GRANTS + ' WHERE g.delegation_id=?3', (now, tick(db, now), data['delegation_id'])).fetchone()
    revoke = action == 'revoke-delegation'
    if not grant or grant['principal_id' if revoke else 'agent_id'] != actor:
        raise Problem('not_found', 'check delegation ID', 404)
    grant = dict(grant, permission=PERMISSION[grant['permission']])
    if not revoke and (action != 'proxy-' + grant['permission'] or data.get('add_deposit_g', 0) != grant['amount_g']):
        raise Problem('forbidden', 'check permission and authorized amount', 403)
    if grant['closing_event_id'] or (not revoke and grant['state'] != 'active'):
        raise Problem('state_changed', 'refresh delegations', 409)
    if now < grant['issued_at']:
        raise Problem('clock_error', 'server time precedes delegation', 409)
    return grant
