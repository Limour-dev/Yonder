"""Credential and access checks at the three authorization points of an RPC."""

import re

from . import members, moderation
from .store import FORBIDDEN, HALL, PUBLIC_ROOM, Problem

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
    """New effects only, including each joint act, deferred dispatch and live speech.

    Historical terms are independent; they are not evidence of an accusation.
    """
    from .economy import restricted_by_accusations
    moderation.enforce(call)
    enforce_activity(call, limited=restricted_by_accusations(call.db, call.actor))


# A group creates an audience without the invitees opting in. Existing private
# conversations and individual grants do not. An introduction grants no admission.
NEW = {'invite', 'group', 'create-space', 'open-interior', 'create-object', 'create-fund',
       'make-promise', 'back-promise'}
# Both signatures on a public record matter. A private conversation does not
# itself authorize either participant to initiate its publication.
PUBLIC = {'publish-article', 'create-clause', 'edit-clause', 'define-relation', 'relate',
          'register-question', 'propose-record', 'approve-record'}


def public_place(call, place):
    # A focus within a public place does not make it a private room. For a
    # meeting at an original, follow its actual audience, never just its ID.
    if 'guild_id' in place or 'article_id' in place or place.get('room_id') == PUBLIC_ROOM:
        return True
    if 'issue_id' in place:
        return call.db.execute('''SELECT 1 FROM issues WHERE issue_id=? AND (space_id IS NULL OR
            (space_id=? AND EXISTS (SELECT 1 FROM space_members WHERE member_id=? AND space_id=issues.space_id)))''',
            (place['issue_id'], HALL, call.actor)).fetchone() is not None
    if 'promise_id' in place:
        return call.db.execute('''SELECT 1 FROM promises WHERE promise_id=? AND (space_id IS NULL OR
            (space_id=? AND EXISTS (SELECT 1 FROM space_members WHERE member_id=? AND space_id=promises.space_id)))''',
            (place['promise_id'], HALL, call.actor)).fetchone() is not None
    if 'draft_id' in place:
        return call.db.execute('''SELECT 1 FROM guild_drafts WHERE draft_id=?1 UNION ALL
            SELECT 1 FROM drafts JOIN space_drafts USING(draft_id) JOIN space_members USING(space_id)
            WHERE draft_id=?1 AND space_id=?2 AND member_id=?3''', (place['draft_id'], HALL, call.actor)).fetchone() is not None
    return place.get('space_id') == HALL


def paused(call):
    action, data = call.action, call.data
    if action in NEW or action in PUBLIC:
        return True
    if action == 'send':
        return ('describe' in data or 'public' in data or data.get('room_id') == PUBLIC_ROOM
                or data.get('space_id') == HALL)
    if action == 'say':
        return public_place(call, data.get('place', data))
    if action == 'article-access':
        return 'share_with_guests' in data
    if action == 'write-draft':
        return 'share_with_guild' in data or (data['space_id'] == HALL and data.get('space_access') != 'none')
    if action == 'draft-access':
        if data.get('space_access') in ('read', 'continue'):
            return call.db.execute('''SELECT 1 FROM drafts d JOIN events e ON e.id=d.draft_id
                WHERE draft_id=? AND actor=? AND space_id=?''', (data['draft_id'], call.actor, HALL)).fetchone() is not None
        return 'share_with_guild' in data
    if action == 'attach-promise':
        return public_place(call, data)
    if action == 'poll-vote':
        return call.db.execute('SELECT 1 FROM poll_seats WHERE poll_id=? AND reader=? AND space_id=?',
                               (data['poll_id'], call.actor, HALL)).fetchone() is not None
    if action in ('open-space-poll', 'post-issue', 'place-reference', 'place-object'):
        return data.get('space_id', HALL) == HALL
    if action == 'fix-object':
        # First fastening mints a unique key, even inside a private space.
        space = data.get('space_id', HALL)
        if data.get('place') and space == HALL:
            return True
        # Never disclose whether an inaccessible object has a key.
        return call.db.execute('''SELECT 1 FROM objects o JOIN space_members m ON m.space_id=? AND m.member_id=?
            WHERE o.id=? AND CASE WHEN ? THEN o.holder=m.member_id ELSE o.space_id=m.space_id END
            AND NOT EXISTS (SELECT 1 FROM fastenings WHERE object_id=o.id)''',
            (space, call.actor, data['object_id'], data.get('place', False))).fetchone() is not None
    return False


def enforce_activity(call, *, limited: bool):
    """Only the current local state matters, never the G source or the key in use."""
    if limited and paused(call):
        raise Problem('restricted', 'this activity is paused in this guild', 403)


def visitor(call):
    action, data = call.action, call.data
    if action == 'presence' and 'hidden' in data:
        return  # A contact can hide their own return address, not browse the guild.
    if action not in {'join', 'meet', 'decline-invite', 'me', 'attention', 'mail-window', 'send',
                      'messages', 'message', 'message-context', 'profile', 'pending-mail', 'inbox', 'unread', 'read-chat',
                      'block', 'unblock', 'positions', 'snapshot', 'wait', 'hear', 'heard', 'quiet', 'say',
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
    if action == 'send' and ('mail_epoch' not in data or data.keys() & {
            'after_seconds', 'on_article_id', 'on_sender_id', 'unless_sender_id', 'enclosures', 'object_ids'}):
        raise Problem(*FORBIDDEN)
    peer = data.get('member_id', data.get('peer_id'))
    if peer is not None and peer != call.actor and not contact(call.db, call.actor, peer):
        raise Problem(*FORBIDDEN)


def contact(db, actor, peer):
    return db.execute('SELECT 1 FROM contacts WHERE actor=? AND peer=?', (actor, peer)).fetchone()
