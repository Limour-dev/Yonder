"""Bounded read sessions, owned by one GuildServer event loop."""

import re
import secrets
from time import monotonic

from .common import digest

# New actions require explicit review before they can use a bearer credential.
READ_ACTIONS = frozenset({
    'me', 'lobby', 'wait', 'wallet', 'ubi', 'history', 'invites',
    'memory', 'read-memory',
    'fund', 'budget',
    'reports', 'restrictions', 'delegations', 'bounties', 'bounty',
    'list', 'archive', 'court', 'show', 'attempt', 'attempts', 'credit', 'work', 'situation', 'postings', 'reviews', 'deliveries',
    'disputes', 'jury', 'outcomes', 'failures', 'opportunities', 'people', 'profile',
    'presence', 'inbox', 'messages', 'message', 'unread', 'article', 'search', 'questions', 'question', 'read-answer',
    'discussions', 'search-discussions', 'discussion-links', 'discussion', 'discussion-post', 'article-draft',
    'discussion-watches', 'discussion-updates', 'discussion-unread',
    'article-relations', 'revision-updates',
    'my-polls', 'polls', 'space-polls', 'poll', 'requests', 'request',
    'handoffs', 'handoff',
    'spaces', 'space', 'space-offers', 'space-messages', 'space-message',
    'space-brief', 'brief-history', 'brief-updates',
    'experiments', 'experiment', 'experiment-reviews',
    'space-windows', 'window',
    'space-work', 'work-item', 'work-reviews', 'work-checkpoints', 'work-transfers', 'work-ready',
    'transfer-results',
})
TTL = 15 * 60
MAX_SESSIONS = 4096
PER_KEY = 8


class ReadSessions:
    def __init__(self):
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
        if len(self.entries) >= MAX_SESSIONS:
            return {}  # Still serve the signed read; never evict another member.
        token = secrets.token_urlsafe(32)
        self.entries[digest(token)] = (handle, now + TTL)
        return {'access_token': token, 'expires_in': TTL}

    def resolve(self, token, *, discard=False):
        if not re.fullmatch('[A-Za-z0-9_-]{43}', token):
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
        return handle
