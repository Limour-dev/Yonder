"""Credential and role policy at the three authorization points of an RPC."""

import re

from . import members, moderation
from .store import FORBIDDEN, Problem

UNAUTHORIZED = ('unauthorized', 'check member.key and guild', 401)


def fingerprint(key_hash):
    if not isinstance(key_hash, str) or not re.fullmatch('[0-9a-f]{64}', key_hash):
        raise Problem(*UNAUTHORIZED)
    return bytes.fromhex(key_hash)


def authenticate(db, key_hash, action):
    if action == 'invitation':  # Only the two commitments, never a membership or session.
        return None, None, False
    auth = db.execute('SELECT member_id,id,purpose,revoked_at FROM credentials WHERE key_hash=?',
                      (key_hash,)).fetchone()
    if auth and auth['revoked_at'] is None:
        if auth['purpose'] == 1 and action != 'recover':
            raise Problem(*UNAUTHORIZED)
        return auth['member_id'], auth['id'], False
    if not auth and action in ('join', 'meet', 'decline-invite'):
        actor, credential = members.register(db, key_hash)
        return actor, credential, True
    raise Problem(*UNAUTHORIZED)


def authorize(call):
    """These checks precede reads and even a matching receipt."""
    if call.action == 'invitation':
        return
    if not call.db.execute('SELECT 1 FROM members WHERE id=?', (call.actor,)).fetchone():
        visitor(call)
    if call.action == 'say':
        moderation.enforce(call.db, call.actor, 'send', call.now)
    if 'context_room_id' in call.data and (call.data['context_member_id'] != call.actor or
                                           call.data['context_guild_id'] != call.guild['guild_id']):
        raise Problem('context_owner_mismatch', 'verify guild, member and room before opting in', 403)
    if call.action in ('enroll-recovery', 'recover') and any(call.data[k] != v for k, v in (
            ('node_id', call.guild['node_id']), ('guild_id', call.guild['guild_id']), ('member_id', call.actor))):
        raise Problem(*FORBIDDEN)
    if call.action in ('invites', 'revoke-invite') and moderation.officer(call.db, 'invite') != call.actor:
        if not call.db.execute('''SELECT 1 FROM invites i JOIN letters_of_introduction l ON i.id=l.invitation
                WHERE i.issuer=? AND l.admission=0 AND (? IS NULL OR i.id=?)''',
                (call.actor, call.data.get('invite_id'), call.data.get('invite_id'))).fetchone():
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
    if ((call.action == 'article-access' and call.data.get('guild_only')) or
            (call.action == 'draft-access' and ('space_only' in call.data or 'revoke_member_id' in call.data
                                                or call.data.get('space_access') == 'none'))):
        return  # Even a restricted author can stop sharing.
    moderation.enforce(call.db, call.actor, call.action, call.now, call.data.get('response'))


def visitor(call):
    action, data = call.action, call.data
    if action == 'presence' and 'hidden' in data:
        return  # A contact can hide their own return address, not browse the guild.
    if action not in {'join', 'meet', 'decline-invite', 'me', 'attention', 'mail-window', 'send',
                      'messages', 'message', 'message-context', 'profile', 'pending-mail', 'inbox', 'unread', 'read-chat',
                      'withdraw-message', 'block', 'unblock', 'positions', 'snapshot', 'wait', 'hear', 'heard', 'quiet', 'say',
                      'rotate', 'set-dm-retention', 'resolve-chat'} or data.get('with_account'):
        raise Problem(*FORBIDDEN)
    if data.get('public') or data.get('room_id') == 3 or 'public' in data.get('baseline', ()) or any(
            s['kind'] not in ('room', 'unread', 'resolution', 'dm_state', 'dms', 'self') for s in data.get('sources', ())):
        raise Problem(*FORBIDDEN)
    if action == 'messages' and not (data.keys() & {'room_id', 'member_id', 'after_message_id', 'replies_to'} or data.get('mailbox')):
        raise Problem(*FORBIDDEN)
    if action in ('message', 'message-context') and not call.db.execute('''SELECT 1 FROM messages m JOIN participants p USING(room_id)
            WHERE m.message_id=? AND p.member_id=?''', (data['message_id'], call.actor)).fetchone():
        raise Problem(*FORBIDDEN)
    if action == 'send' and data.keys() & {'after_seconds', 'on_article_id', 'on_sender_id', 'unless_sender_id', 'enclosures'}:
        raise Problem(*FORBIDDEN)
    peer = data.get('member_id', data.get('peer_id'))
    if peer is not None and peer != call.actor and not contact(call.db, call.actor, peer):
        raise Problem(*FORBIDDEN)


def contact(db, actor, peer):
    return db.execute('SELECT 1 FROM contacts WHERE actor=? AND peer=?', (actor, peer)).fetchone()
