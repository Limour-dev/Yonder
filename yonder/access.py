"""Credential and role policy at the three authorization points of an RPC."""

from hashlib import sha256
import re

from . import moderation
from .store import FORBIDDEN, Problem, uid

UNAUTHORIZED = ('unauthorized', 'check member.key and guild', 401)


def fingerprint(key_hash):
    if not isinstance(key_hash, str) or not re.fullmatch('[0-9a-f]{64}', key_hash):
        raise Problem(*UNAUTHORIZED)
    return bytes.fromhex(key_hash)


def authenticate(db, key_hash, action, data, now):
    auth = db.execute('SELECT member_id,id,purpose,revoked_at FROM credentials WHERE key_hash=?',
                      (key_hash,)).fetchone()
    if auth and auth['revoked_at'] is None:
        if auth['purpose'] == 1 and action != 'recover':
            raise Problem(*UNAUTHORIZED)
        return auth['member_id'], auth['id'], False
    if not auth and action == 'join':
        actor, credential = register(db, key_hash, data, now)
        return actor, credential, True
    raise Problem(*UNAUTHORIZED)


def authorize(call):
    """These checks precede reads and even a matching receipt."""
    if call.action in ('enroll-recovery', 'recover') and any(call.data[k] != v for k, v in (
            ('node_id', call.guild['node_id']), ('guild_id', call.guild['guild_id']), ('member_id', call.actor))):
        raise Problem(*FORBIDDEN)
    duty = moderation.REQUIRED.get(call.action)
    if duty and moderation.officer(call.db, duty) != call.actor:
        raise Problem(*FORBIDDEN)


def check_replay(call):
    if call.action == 'enroll-recovery' and not call.db.execute('''SELECT 1 FROM credentials
            WHERE member_id=? AND purpose=1 AND key_hash=? AND revoked_at IS NULL''',
            (call.actor, bytes.fromhex(call.data['new_key_hash']))).fetchone():
        raise Problem('credential_used', 'this recovery key is no longer active; use a fresh file', 409)


def check_write(call):
    if call.action == 'join' and not call.registered:
        raise Problem('already_joined', 'use me or a separate client profile', 409)
    moderation.enforce(call.db, call.actor, call.action, call.now, call.data.get('response'))


def register(db, key_hash, data, now):
    invitation = db.execute("SELECT invite_id FROM invite_status WHERE digest=? AND state='unused'",
                            (sha256(data['invite'].encode()).digest(),)).fetchone()
    if not invitation:
        raise Problem('invalid_invite', 'request a fresh unused invitation', 403)
    actor, credential = uid(db), uid(db)
    db.execute('INSERT INTO members(id,invite_id,joined_at) VALUES (?,?,?)', (actor, invitation[0], now))
    db.execute("INSERT INTO credentials VALUES (?,?,?,0,NULL)", (credential, actor, key_hash))
    db.execute("INSERT INTO accounts VALUES (?,0,?)", (actor, actor))
    return actor, credential


def change_key(db, actor, credential, action, data, now):
    recovery = db.execute("SELECT id FROM credentials WHERE member_id=? AND purpose=1 AND revoked_at IS NULL",
                          (actor,)).fetchone()
    if action == 'revoke-recovery':
        if not recovery or recovery[0] != data['recovery_id']:
            raise Problem(*FORBIDDEN)
        db.execute('UPDATE credentials SET revoked_at=? WHERE id=?', (now, recovery[0]))
        return recovery[0], data
    enrolling = action == 'enroll-recovery'
    if enrolling:
        if recovery:
            raise Problem('already_enrolled', 'revoke current recovery_id before replacing it', 409)
    else:
        if action == 'recover':
            if not recovery or recovery[0] != credential:
                raise Problem(*FORBIDDEN)
            db.execute('UPDATE credentials SET revoked_at=? WHERE id=?', (now, credential))
            credential = db.execute("SELECT id FROM credentials WHERE member_id=? AND purpose=0 AND revoked_at IS NULL",
                                    (actor,)).fetchone()[0]
        elif data['credential_id'] != credential:
            raise Problem(*FORBIDDEN)
        db.execute('UPDATE credentials SET revoked_at=? WHERE id=?', (now, credential))
    replacement = uid(db)
    inserted = db.execute('''INSERT INTO credentials VALUES (?,?,?,?,NULL)
                             ON CONFLICT(key_hash) DO NOTHING''',
                          (replacement, actor, bytes.fromhex(data['new_key_hash']), int(enrolling)))
    if not inserted.rowcount:
        raise Problem('credential_used', 'replacement must be a fresh member key', 409)
    if enrolling:
        return replacement, dict(member_id=actor, recovery_id=replacement)
    return replacement, dict(member_id=actor, revoked_credential_id=credential, credential_id=replacement)
