"""Voluntary, volatile availability. All access serialized by the single writer."""
from collections import OrderedDict
from dataclasses import dataclass, field
import hashlib
import secrets

from . import moderation, social
from .common import LIVE_OPS, encode
from .parameters import check_fields
from .store import Problem

FIELDS = {'presence': {'room_id': 16}, 'context': {'room_id': 16}, 'live': {'room_id': 16, 'operation': 7}}


def validate(action, data, key):
    fields = FIELDS[action].copy()
    if action == 'context':
        if 'after_id' in data:
            fields['after_id'] = 16
    elif 'public' in data:
        del fields['room_id']
        fields['public'] = bool
    if action == 'live' and data.get('operation') == 'show':
        if 'room_id' in data and 'share_read' in data:
            fields['share_read'] = bool
        if 'duration_seconds' in data:
            fields['duration_seconds'] = int
    if action == 'live' and data.get('operation') == 'end' and 'room_id' in data and 'if_no_unread' in data:
        fields['if_no_unread'] = bool
    check_fields(data, fields)


def transient(call, presence):
    if presence is None:
        raise Problem('unavailable', 'use a running node', 503)
    return presence.handle(call.db, call.actor, call.action, call.data, call.key, call.now)


MAX_ROOMS = 4096
MAX_RECEIPTS = 8192
MINUTE = 60_000
STALE = ('state_changed', 'refresh presence and check the current invitation before acting', 409)


@dataclass
class Channel:
    credentials: tuple
    leases: dict = field(default_factory=dict)
    keys: dict = field(default_factory=dict)
    meeting: dict | None = None

    def finish(self):
        if self.meeting['state'] == 'accepted':
            self.leases.clear()
        self.meeting = None
        self.keys.clear()

    def expire(self, now):
        for member, (_, until) in list(self.keys.items()):
            if until <= now:
                del self.keys[member]
        for member, lease in list(self.leases.items()):
            if lease['expires_at'] <= now:
                del self.leases[member]
        if self.meeting and self.meeting['expires_at'] <= now:
            self.finish()
        return not (self.keys or self.leases or self.meeting)

    def visible(self, actor, peer, now):
        result = {}
        if self.meeting:
            result['meeting'] = self.meeting | {'incoming': self.meeting['invited_by'] == peer}
        other = self.leases.get(peer)
        if other and other['visible']:
            result['peer_visible_until'] = other['expires_at']
        own = self.leases.get(actor)
        if own and own['visible']:
            result['visible_until'] = own['expires_at']
        dates = [v for k, v in result.items() if k.endswith('_until')]
        if self.meeting and self.meeting['state'] in ('accepted', 'pending'):
            dates.append(self.meeting['expires_at'])
        if dates and min(dates) <= now + 30_000:
            result['expiring'] = True
        return result

    def snapshot(self, actor, peer, now):
        if actor not in self.keys:
            self.keys[actor] = (secrets.token_hex(16), now + 5 * MINUTE)
        key, until = self.keys[actor]
        return self.visible(actor, peer, now) | dict(as_of=now, change_key=key, change_until=until,
                                                    availability=self.leases.get(actor))

    def change(self, actor, operation, now, seconds, share_read):
        meeting = self.meeting
        state = meeting and meeting['state']
        if operation == 'end' and state in ('pending', 'accepted'):
            self.leases.pop(actor, None)
            operation = 'leave' if state == 'accepted' or meeting['invited_by'] == actor else 'decline'
        if operation in ('show', 'hide', 'end'):
            if operation == 'show':
                until = meeting['expires_at'] if state == 'accepted' else now + seconds * 1000
                self.leases[actor] = dict(visible=True, expires_at=until)
                if share_read:
                    self.leases[actor]['share_read'] = True
            elif operation == 'hide':
                if actor not in self.leases:
                    raise Problem(*STALE)
                self.leases[actor]['visible'] = False
            else:
                self.leases.pop(actor, None)
            del self.keys[actor]  # Never invalidate the peer's key for a hidden change.
            return
        if operation == 'invite' and state not in ('pending', 'accepted'):
            self.meeting = dict(invited_by=actor, state='pending', expires_at=now + 2 * MINUTE,
                                invitation=secrets.token_hex(16))
        elif operation in ('accept', 'decline') and state == 'pending' and meeting['invited_by'] != actor:
            accepted = operation == 'accept'
            self.meeting = meeting | dict(state='accepted' if accepted else 'declined',
                                          expires_at=now + (10 if accepted else 2) * MINUTE)
            if accepted:
                for lease in self.leases.values():
                    if lease['visible']:
                        lease['expires_at'] = self.meeting['expires_at']
        elif operation == 'leave' and (state == 'accepted' or (state == 'pending' and meeting['invited_by'] == actor)):
            self.finish()
            self.meeting = meeting | dict(state='ended', expires_at=now + 2 * MINUTE)
        else:
            raise Problem(*STALE)
        self.keys.clear()  # Never apply an old accept/leave to a replacement invitation.


class Presence:
    def __init__(self):
        self.rooms = {}
        self.receipts = OrderedDict()
        self.next_cleanup = 0

    def cleanup(self, now):
        if now >= self.next_cleanup:
            self.next_cleanup = now + MINUTE
            for room, channel in list(self.rooms.items()):
                if channel.expire(now):
                    del self.rooms[room]
        while self.receipts:
            first = next(iter(self.receipts))
            if self.receipts[first]['at'] + 5 * MINUTE > now:
                break
            del self.receipts[first]

    def channel(self, db, actor, room, now):
        if room is None:
            members = dict(db.execute('''SELECT member_id,id FROM credentials WHERE member_id=?
                                      AND purpose=0 AND revoked_at IS NULL''', (actor,)))
            slot, peer = ('public', actor), None
        else:
            members = dict(db.execute('''SELECT p.member_id,c.id FROM rooms r JOIN participants p ON p.room_id=r.id
                JOIN credentials c ON c.member_id=p.member_id AND c.purpose=0 AND c.revoked_at IS NULL
                WHERE r.id=? AND r.kind=1 ORDER BY p.member_id''', (room,)))
            if len(members) != 2 or actor not in members:
                raise Problem('not_found', '请用 inbox 中的私聊会话码；尚未建立私聊请先 dm MEMBER_ID --retry KEY（正文从标准输入）', 404)
            peer, = members.keys() - {actor}
            slot = room
        self.cleanup(now)
        credentials = tuple(members.values())
        channel = self.rooms.get(slot)
        if channel and channel.credentials != credentials:
            del self.rooms[slot]
            channel = None
        if channel:
            channel.expire(now)
        return slot, channel or Channel(credentials), peer, members[actor]

    def decorate(self, db, profiles, now):
        for profile in profiles:
            member = profile['member_id']
            if ('public', member) in self.rooms:
                _, channel, _, _ = self.channel(db, member, None, now)
                if lease := channel.leases.get(member):
                    profile['online_until'] = lease['expires_at']

    def notice(self, db, actor, room, now, previous):
        # No key issuance or persistent subscriptions. A hidden lease never affects
        # the peer's fingerprint; observe only what the member may currently see.
        _, channel, peer, _ = self.channel(db, actor, room, now)
        view = channel.visible(actor, peer, now)
        token = hashlib.sha256(encode(view)).hexdigest() if view else 'none'
        if previous != token:
            return dict(kind='presence', room_id=room, signal=token, as_of=now, **view)

    def context(self, db, actor, room, now, *, after=None, event=None):
        slot, channel, peer, _ = self.channel(db, actor, room, now)
        mail = social.dm_context(db, actor, room, now, after=after, event=event)
        return mail | self.snapshot(slot, channel, actor, peer, now) | dict(peer_id=peer, member_id=actor)

    def snapshot(self, slot, channel, actor, peer, now):
        if slot not in self.rooms:
            if len(self.rooms) >= MAX_ROOMS:
                raise Problem('busy', 'retry after temporary signals expire', 503)
            self.rooms[slot] = channel
        return channel.snapshot(actor, peer, now)

    def handle(self, db, actor, action, data, key, now):
        room = data.get('room_id')
        target = {'room_id': room} if room else {'public': True}
        if action == 'context':
            return dict(context=self.context(db, actor, room, now, after=data.get('after_id')))
        slot, channel, peer, credential = self.channel(db, actor, room, now)
        if action == 'presence':
            result = self.snapshot(slot, channel, actor, peer, now) | target
            if room:
                result.update(peer_id=peer, unread=social.membership(db, actor, room, count_unread=True)['unread'])
                if (channel.meeting and channel.meeting['state'] == 'accepted' and
                        all(channel.leases.get(who, {}).get('share_read') and channel.leases[who]['visible']
                            for who in (actor, peer))):
                    result['peer_read_seq'] = social.membership(db, peer, room)['read_seq']
                result.update(social.dm_progress(db, actor, room))
                result.setdefault('meeting', None)
            return result

        operation = data['operation']
        seconds = data.get('duration_seconds', 300)
        if operation not in (LIVE_OPS if room else ('show', 'end')) or seconds > 900:
            raise Problem('invalid_fields', 'choose a supported action; show for at most 900 seconds')
        scope = (credential, key)
        prior = self.receipts.get(scope)
        guarded = data.get('if_no_unread')
        if prior:
            if prior != dict(data, at=prior['at']):
                raise Problem('idempotency_conflict', 'refresh presence before a new action', 409)
            return prior | {'ended': True} if guarded else prior
        current = actor in channel.keys and channel.keys[actor][0] == key
        if guarded:
            # Never refresh a stale key and apply it to a replacement invitation. No
            # body in receipts; retire a refused key so retries can't end later.
            if not current or social.membership(db, actor, room, count_unread=True)['unread']:
                if current:
                    del channel.keys[actor]
                return dict(ended=False, reason='unread' if current else 'state_changed',
                            context=self.context(db, actor, room, now))
        elif not current:
            raise Problem(*STALE)
        if operation in ('show', 'invite', 'accept'):
            moderation.enforce(db, actor, 'dm', now)
        channel.change(actor, operation, now, seconds, data.get('share_read'))
        if len(self.receipts) >= MAX_RECEIPTS:
            self.receipts.popitem(last=False)
        receipt = self.receipts[scope] = dict(data, at=now)
        return receipt | {'ended': True} if guarded else receipt
