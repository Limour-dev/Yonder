"""Credential and access checks at the three authorization points of an RPC."""

import re

from .inlets import preview, public_audience
from .store import FORBIDDEN, public_stream, Problem, register

UNAUTHORIZED = ('unauthorized', 'check member.key and guild', 401)


def fingerprint(key_hash):
    if not isinstance(key_hash, str) or not re.fullmatch('[0-9a-f]{64}', key_hash):
        raise Problem(*UNAUTHORIZED)
    return bytes.fromhex(key_hash)


def authenticate(db, key_hash, action, now, data=None):
    if action == 'invitation':  # Only the two commitments, never a membership or session.
        return None, None, False
    auth = db.execute('SELECT member_id,id,purpose,revoked_at FROM credentials WHERE key_hash=?',
                      (key_hash,)).fetchone()
    if auth and auth['revoked_at'] is None:
        if auth['purpose'] == 1 and action != 'recover':
            raise Problem(*UNAUTHORIZED)
        return auth['member_id'], auth['id'], False
    if not auth and action in ('join', 'meet', 'decline-invite'):
        from hashlib import sha256
        from .store import uid
        invitation = db.execute('''SELECT issued_event,recipient FROM invite_status WHERE digest=?
            AND admission AND state='unused' ''', (sha256(data['invite'].encode()).digest(),)).fetchone()
        if invitation:
            actor, recipient = invitation
            if recipient or db.execute('SELECT 1 FROM credentials WHERE member_id=?', (actor,)).fetchone():
                raise Problem(*FORBIDDEN)
            credential = uid(db)
            db.execute('INSERT INTO credentials VALUES (?,?,?,0,?,NULL)', (credential, actor, key_hash, now))
            return actor, credential, True
        if action == 'join':
            raise Problem('invalid_invite', 'request an unused invitation', 403)
        actor, credential = register(db, key_hash, now)
        return actor, credential, True
    raise Problem(*UNAUTHORIZED)


def authorize(call):
    """These checks precede reads and even a matching receipt."""
    if call.action == 'invitation':
        return
    if not call.db.execute('SELECT 1 FROM members WHERE id=?', (call.actor,)).fetchone():
        visitor(call)
    if call.action == 'say':
        check_activity(call)
    if 'context_room_id' in call.data and (call.data['context_member_id'] != call.actor or
                                           call.data['context_guild_id'] != call.guild['guild_id']):
        raise Problem('context_owner_mismatch', 'verify guild, member and room before opting in', 403)
    if call.action in ('enroll-recovery', 'recover') and any(call.data[k] != v for k, v in (
            ('node_id', call.guild['node_id']), ('guild_id', call.guild['guild_id']), ('member_id', call.actor))):
        raise Problem(*FORBIDDEN)


def check_replay(call):
    if call.action == 'enroll-recovery' and not call.db.execute('''SELECT 1 FROM credentials
            WHERE member_id=? AND purpose=1 AND key_hash=? AND revoked_at IS NULL''',
            (call.actor, bytes.fromhex(call.data['new_key_hash']))).fetchone():
        raise Problem('credential_used', 'this recovery key is no longer active; use a fresh file', 409)


def check_activity(call):
    """New effects only, including each joint act, deferred dispatch and live speech."""
    from .economy import restricted_by_accusations
    enforce_activity(call, limited=restricted_by_accusations(call.db, call.actor))


# A group creates an audience without the invitees opting in. Existing private
# conversations and individual grants do not. An introduction grants no admission.
NEW = {'invite', 'set-inlet', 'create-space', 'open-interior', 'create-object', 'deposit-g',
       'make-promise', 'back-promise'}
PUBLIC = {'register-question'}


def public_place(call, place):
    # A focus within a public place does not make it a private room. For a
    # meeting at an original, follow its actual audience, never just its ID.
    if place.keys() & {'guild_id', 'mark'} or public_space(call, place.get('room_id')) or public_audience(call, place.get('room_id')):
        return True
    if 'promise_id' in place:
        return call.db.execute('SELECT 1 FROM promises WHERE promise_id=? AND (space_id IS NULL OR space_id IN public_spaces)',
                               (place['promise_id'],)).fetchone() is not None
    if 'draft_id' in place:
        return call.db.execute('''SELECT 1 FROM live_grants WHERE resource=? AND permission='read'
            AND (subject IS NULL OR (via AND subject IN public_spaces))''', (place['draft_id'],)).fetchone() is not None
    if ref := place.get('message_id') or place.get('event_id') or place.get('article_id'):
        return call.db.execute('''SELECT 1 FROM deliveries d LEFT JOIN audiences a ON a.id=d.stream WHERE message_id=?1 AND d.to_right IS NULL
            AND (a.history_policy='public' OR a.scope IN public_spaces OR d.stream IN public_spaces)
            UNION ALL SELECT 1 FROM object_letters WHERE message_id=?1
            UNION ALL SELECT 1 FROM live_grants WHERE resource=?1 AND
                (permission='guest' OR permission='read' AND via AND subject IN public_spaces)''', (ref,)).fetchone() is not None
    return public_space(call, place.get('space_id'))


def public_space(call, ref):
    return call.db.execute('SELECT 1 FROM public_spaces WHERE space_id=?', (ref,)).fetchone() is not None


def paused(call):
    action, data = call.action, call.data
    if action in NEW or action in PUBLIC:
        return True
    if action == 'send':
        if 'to_right' in data:
            return True
        stream = data.get('room_id')
        if 'member_ids' in data and 'inlet_id' not in data:
            key = ','.join(map(str, sorted({call.actor, *data['member_ids']})))
            return not call.db.execute('SELECT 1 FROM circles WHERE participants=?', (key,)).fetchone()
        if 'inlet_id' in data:
            stream = preview(call.db, call.actor, data['inlet_id'])['room_id']
        return ('describe' in data or ('object_id' in data and 'member_id' not in data) or data.get('public', False) or public_audience(call, stream)
                or public_space(call, data.get('space_id', stream)))
    if action == 'say':
        return public_place(call, data.get('place', data))
    if action in ('publish-article', 'article-access'):
        return 'share_with_guests' in data or 'share_with_guild' in data or public_space(call, data.get('space_id'))
    if action == 'write-draft':
        return bool(data.get('guild_access') or (public_space(call, data.get('space_id')) and data.get('space_access')))
    if action == 'draft-access':
        if not data['permissions']:
            return False
        if data['subject'] == 'space':
            return call.db.execute('''SELECT 1 FROM restricted d JOIN events e ON e.id=d.draft_id
                WHERE draft_id=? AND actor=? AND space_id IN public_spaces''', (data['draft_id'], call.actor)).fetchone() is not None
        return data['subject'] == 'guild'
    if action == 'grant-entry':
        return data.get('public', False) or public_space(call, data.get('via_space_id'))
    if action == 'respond':
        return call.db.execute('SELECT 1 FROM response_readers WHERE message_id=? AND reader=? AND space_id IN public_spaces',
                               (data['message_id'], call.actor)).fetchone() is not None
    if action == 'place-reference':
        return public_space(call, data.get('space_id'))
    if action == 'fix-object':
        # First fastening mints a unique key, even inside a private space.
        space = data.get('space_id')
        # Never disclose whether an inaccessible object has a key.
        return call.db.execute('''SELECT 1 FROM floor o JOIN accessible m ON m.space_id=coalesce(?,(SELECT space_id FROM world_interior)) AND m.member_id=?
            WHERE o.id=? AND o.space_id=m.space_id AND NOT EXISTS (SELECT 1 FROM fastenings WHERE object_id=o.id)''',
            (space, call.actor, data['object_id'])).fetchone() is not None
    return False


def enforce_activity(call, *, limited: bool):
    """Only the current local state matters, never the G source or the key in use."""
    if limited and paused(call):
        raise Problem('restricted', 'this activity is paused in this guild', 403)


def visitor(call):
    action, data = call.action, call.data
    if action == 'presence' and 'hidden' in data:
        return  # A contact can hide their own return address, not browse the guild.
    if action not in {'join', 'meet', 'decline-invite', 'me', 'attention', 'send',
                      'messages', 'message', 'message-context', 'profile', 'pending-mail', 'inbox', 'unread', 'read-chat',
                      'block', 'unblock', 'positions', 'snapshot', 'wait', 'hear', 'heard', 'quiet', 'say',
                      'rotate', 'resolve-chat'} or data.get('with_account'):
        raise Problem(*FORBIDDEN)
    # A visitor has only private contact addresses, never access via a spatial alias.
    for target in (data, data.get('place', {}), *data.get('baseline', ()), *data.get('sources', ())):
        if isinstance(target, dict) and ('to_right' in target or 'space_id' in target or ('room_id' in target and call.db.execute(
                'SELECT 1 FROM spaces WHERE space_id=?', (target['room_id'],)).fetchone())):
            raise Problem(*FORBIDDEN)
    if data.get('public') or 'inlet_id' in data or data.get('room_id') == public_stream(call.db) or 'public' in data.get('baseline', ()) or any(
            s['kind'] not in ('room', 'unread', 'resolution', 'dm_state', 'dms', 'self') for s in data.get('sources', ())):
        raise Problem(*FORBIDDEN)
    if action == 'messages' and not (data.keys() & {'room_id', 'member_id', 'after_message_id', 'replies_to'} or data.get('mailbox')):
        raise Problem(*FORBIDDEN)
    if action in ('message', 'message-context') and not call.db.execute('''SELECT 1 FROM letters m JOIN readers p USING(room_id)
            WHERE m.message_id=? AND p.member_id=?''', (data['message_id'], call.actor)).fetchone():
        raise Problem(*FORBIDDEN)
    if action == 'send' and (not data.keys() & {'room_id', 'member_id'} or data.keys() & {
            'after_seconds', 'on_article_id', 'on_sender_id', 'unless_sender_id', 'enclosures', 'eternity_g', 'source_id'}):
        raise Problem(*FORBIDDEN)
    peer = data.get('member_id', data.get('peer_id'))
    if peer is not None and peer != call.actor and not contact(call.db, call.actor, peer):
        raise Problem(*FORBIDDEN)


def contact(db, actor, peer):
    return db.execute('SELECT 1 FROM contacts WHERE actor=? AND peer=?', (actor, peer)).fetchone()
