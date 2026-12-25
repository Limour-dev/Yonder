"""Credential and role policy at the three authorization points of an RPC."""

import re

from . import members, moderation
from .store import FORBIDDEN, Problem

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
        actor, credential = members.register(db, key_hash, data, now)
        return actor, credential, True
    raise Problem(*UNAUTHORIZED)


def authorize(call):
    """These checks precede reads and even a matching receipt."""
    if call.action == 'progress' and call.data.get('progress') is not None:
        moderation.enforce(call.db, call.actor, 'send', call.now)
    if 'context_room_id' in call.data and (call.data['context_member_id'] != call.actor or
                                           call.data['context_guild_id'] != call.guild['guild_id']):
        raise Problem('context_owner_mismatch', 'verify guild, member and room before opting in', 403)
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
    if ((call.action == 'article-access' and call.data.get('guild_only')) or
            (call.action == 'draft-access' and ('space_only' in call.data or 'revoke_member_id' in call.data
                                                or call.data.get('space_access') == 'none'))):
        return  # Even a restricted author can stop sharing.
    moderation.enforce(call.db, call.actor, call.action, call.now, call.data.get('response'))
