"""Bounded read sessions, owned by one GuildServer event loop."""

import re
import secrets
from time import monotonic

from .common import digest

TOKEN_PATTERN = r'[A-Za-z0-9_-]{43}'
TTL = 15 * 60
MAX_SESSIONS = 4096
PER_KEY = 8


class ReadSessions:
    def __init__(self, notify=None):
        self.notify = notify
        self.entries = {}

    def issue(self, handle):
        now = monotonic()
        # Fixed lifetime: insertion order is also expiry order.
        while self.entries:
            first = next(iter(self.entries))
            if self.entries[first][1] > now:
                break
            del self.entries[first]
        owned = [key for key, (owner, _) in self.entries.items() if owner == handle]
        if len(owned) >= PER_KEY:
            del self.entries[owned[0]]
            if self.notify:
                self.notify({('session', owned[0])})
        if len(self.entries) >= MAX_SESSIONS:
            return {}  # Still serve the signed read; never evict another member.
        token = secrets.token_urlsafe(32)
        self.entries[digest(token)] = (handle, now + TTL)
        return {'access_token': token, 'expires_in': TTL}

    def resolve(self, token, *, discard=False):
        if not re.fullmatch(TOKEN_PATTERN, token):
            return None
        key = digest(token)
        entry = self.entries.get(key)
        if entry is None:
            return None
        handle, expires = entry
        if expires <= monotonic():
            del self.entries[key]
            return None
        if discard:
            del self.entries[key]
            if self.notify:
                self.notify({('session', key)})
        return handle

    def remaining(self, token):
        return max(0, self.entries.get(digest(token), (None, 0))[1] - monotonic())
