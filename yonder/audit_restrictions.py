"""Replay moderation decisions before checking new trades, not existing obligations."""

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from heapq import heappop, heappush

from .audit_checks import Records, require
from .common import deadline_after, digest, encode
from .validation import MAX_DURATION


DECISIONS = ('report', 'restrict', 'dismiss-report', 'appeal-restriction', 'lift-restriction')
TRADES = {'post', 'take', 'sponsor', 'gift', 'bid-name', 'post-bounty', 'enter-bounty',
          'delegate', 'proxy-submit', 'proxy-extend'}


class Restrictions(Records):
    def __init__(self, db, members, duties):
        self.members = members  # Shared with the replay; only preceding joins count.
        self.duties = duties
        super().__init__(db, {'reports': 'report_id,reporter_id,member_id,body',
                              'rulings': 'report_id,ruling_id,scope,expires_at,reason'})
        self.pending = {}
        self.unlifted = {}
        self.appealed = set()
        self.trade = defaultdict(list)

    def review(self, event, action, actor, obj, at, data, fingerprint):
        require(actor in self.members, 'moderation member')
        if action == 'report':
            target = data['member_id']
            row = next(self.rows['reports'], None)
            require(obj == event == data['report_id'] and target in self.members and target != actor and
                    row is not None and row[:3] == (event, actor, target), 'report record')
            self.pending[event] = target, at, actor
            request = dict(member_id=target, body=row['body'])
        elif action in ('restrict', 'dismiss-report'):
            require(obj in self.pending, 'pending report')
            target, reported, reporter = self.pending.pop(obj)
            require(actor == self.duties['moderate'] and actor not in (target, reporter), 'restriction authority')
            scope, end = data['scope'], data['expires_at']
            row = next(self.rows['rulings'], None)
            require(reported <= at and obj == data['report_id'] and event == data['ruling_id'] and
                    target == data['member_id'] and row is not None and row[:4] == (obj, event, scope, end),
                    'ruling record')
            request = dict(report_id=obj, body=row['reason'])
            if action == 'dismiss-report':
                require(scope == 'dismissed' and end is None, 'report dismissal')
            else:
                require(self.duties['appeals'] not in (None, target, reporter, actor) and
                        scope in ('trade', 'social'), 'restriction authority')
                expiry = datetime.fromisoformat(end)
                duration = (expiry - datetime.fromisoformat(at)) // timedelta(seconds=1)
                require(0 < duration <= MAX_DURATION and deadline_after(at, duration) == end, 'restriction duration')
                request.update(scope=scope, duration_seconds=duration)
                self.unlifted[event] = target, at, end, reporter, actor
                if scope == 'trade':
                    # Latest expiry first; don't rescan every expired ruling on every trade.
                    rank = datetime.max.replace(tzinfo=timezone.utc) - expiry
                    heappush(self.trade[target], (rank, event))
        else:
            require(obj == data['ruling_id'] and obj in self.unlifted, 'restriction window')
            target, start, end, reporter, original = self.unlifted[obj]
            require(start <= at < end, 'restriction window')
            if action == 'appeal-restriction':
                require(actor == target and obj not in self.appealed, 'restriction authority')
                self.appealed.add(obj)
            else:
                require(actor == self.duties['appeals'] and actor not in (target, reporter, original), 'restriction authority')
                del self.unlifted[obj]
            request = dict(ruling_id=obj, body=data['body'])
        # Check private inputs locally. Neither retain nor include them in diagnostics.
        require(digest(encode(request).decode()) == fingerprint, 'moderation request')

    def check_trade(self, member, at):
        queue = self.trade.get(member)
        while queue and queue[0][1] not in self.unlifted:
            heappop(queue)
        if queue:
            _, _, end, _, _ = self.unlifted[queue[0][1]]
            require(at >= end, 'trade restriction')
