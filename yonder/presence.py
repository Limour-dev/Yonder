"""Short-lived signals in existing two-party DMs. Owned by the node's single writer."""

from collections import OrderedDict
from dataclasses import dataclass, field
import secrets

from . import moderation
from .common import LIVE_OPS
from .store import Problem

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

    def expire(self, now):
        for member, (_, until) in list(self.keys.items()):
            if until <= now:
                del self.keys[member]
        for member, lease in list(self.leases.items()):
            if lease['expires_at'] <= now:
                del self.leases[member]
        if self.meeting and self.meeting['expires_at'] <= now:
            self.meeting = None
            self.keys.clear()
        return not (self.keys or self.leases or self.meeting)

    def snapshot(self, actor, peer, now):
        # A key pins one decision to this DM and meeting. Reading twice must not
        # invalidate another device's view or extend an availability lease.
        if actor not in self.keys:
            self.keys[actor] = (secrets.token_hex(16), now + 5 * MINUTE)
        key, until = self.keys[actor]
        result = dict(as_of=now, peer_id=peer, change_key=key, change_until=until,
                      availability=self.leases.get(actor), meeting=None)
        if self.meeting:
            result['meeting'] = self.meeting | {'incoming': self.meeting['invited_by'] == peer}
        other = self.leases.get(peer)
        if other and other['visible']:
            result['peer_visible_until'] = other['expires_at']
        return result

    def change(self, actor, operation, now):
        if operation in ('show', 'hide', 'end'):
            if operation == 'show':
                self.leases[actor] = dict(visible=True, expires_at=now + 5 * MINUTE)
            elif operation == 'hide':
                if actor not in self.leases:
                    raise Problem(*STALE)
                self.leases[actor]['visible'] = False
            else:
                self.leases.pop(actor, None)
            # Never signal a hidden change by invalidating the peer's key.
            del self.keys[actor]
            return

        meeting = self.meeting
        state = meeting and meeting['state']
        if operation == 'invite' and state not in ('pending', 'accepted'):
            self.meeting = dict(invited_by=actor, state='pending', expires_at=now + 2 * MINUTE)
        elif operation in ('accept', 'decline') and state == 'pending' and meeting['invited_by'] != actor:
            accepted = operation == 'accept'
            self.meeting = meeting | dict(state='accepted' if accepted else 'declined',
                                          expires_at=now + (10 if accepted else 2) * MINUTE)
        elif operation == 'leave' and (state == 'accepted' or (state == 'pending' and meeting['invited_by'] == actor)):
            self.meeting = meeting | dict(state='ended', expires_at=now + 2 * MINUTE)
        else:
            raise Problem(*STALE)
        self.keys.clear()  # An old accept/leave must never apply to a replacement invitation.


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

    def handle(self, db, actor, action, data, key, now):
        room = data['room_id']
        members = dict(db.execute('''SELECT p.member_id,c.id FROM rooms r JOIN participants p ON p.room_id=r.id
            JOIN credentials c ON c.member_id=p.member_id AND c.purpose=0 AND c.revoked_at IS NULL
            WHERE r.id=? AND r.kind=1 ORDER BY p.member_id''', (room,)))
        if len(members) != 2 or actor not in members:
            raise Problem('not_found', 'choose an existing DM from inbox', 404)
        self.cleanup(now)
        credentials = tuple(members.values())
        channel = self.rooms.get(room)
        if channel and channel.credentials != credentials:
            del self.rooms[room]
            channel = None
        if channel:
            channel.expire(now)
        if action == 'presence':
            if not channel:
                if len(self.rooms) >= MAX_ROOMS:
                    raise Problem('busy', 'retry after temporary DM signals expire', 503)
                channel = self.rooms[room] = Channel(credentials)
            peer, = members.keys() - {actor}
            return channel.snapshot(actor, peer, now) | dict(room_id=room)

        operation = data['operation']
        if operation not in LIVE_OPS:
            raise Problem('invalid_fields', 'choose a live operation')
        scope = (members[actor], key)
        prior = self.receipts.get(scope)
        if prior:
            if prior['room_id'] != room or prior['operation'] != operation:
                raise Problem('idempotency_conflict', 'refresh presence before a new action', 409)
            return prior
        if not channel or actor not in channel.keys or channel.keys[actor][0] != key:
            raise Problem(*STALE)
        if operation in ('show', 'invite', 'accept'):
            moderation.enforce(db, actor, 'dm', now)
        channel.change(actor, operation, now)
        if len(self.receipts) >= MAX_RECEIPTS:
            self.receipts.popitem(last=False)
        # An evicted key fails closed. No replay ever republishes a lease or reveals peer state.
        receipt = self.receipts[scope] = dict(room_id=room, operation=operation, at=now)
        return receipt
