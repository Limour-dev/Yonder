"""Replay moderation decisions before checking new trades, not existing obligations."""

from collections import defaultdict
from heapq import heappop, heappush

from .audit_checks import Records, require
from .codes import SCOPE
from .common import deadline_after
from . import originals
from .parameters import MAX_TERM_SECONDS


DECISIONS = ('report', 'restrict', 'dismiss-report', 'appeal-restriction', 'lift-restriction')
TRADES = {'create-object', 'create-fund', 'give-object', 'offer-key', 'place-object', 'open-interior', 'fix-object', 'invite', 'back-promise'}


class Restrictions(Records):
    def __init__(self, db, members):
        self.db = db
        self.members = members  # Shared with the replay; only preceding joins count.
        self.has_rulings = False
        super().__init__(db, {'reports': 'report_id,reporter_id,member_id,body_bytes',
                              'rulings': 'report_id,ruling_id,scope,expires_at,body_bytes'})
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
            request = dict(member_id=target, body=row['body_bytes'])
        elif action in ('restrict', 'dismiss-report'):
            require(obj in self.pending, 'pending report')
            target, reported, reporter = self.pending.pop(obj)
            self.has_rulings = True
            require(actor not in (target, reporter), 'restriction authority')
            scope, end = data['scope'], data['expires_at']
            row = next(self.rows['rulings'], None)
            require(reported <= at and obj == data['report_id'] and event == data['ruling_id'] and
                    target == data['member_id'] and row is not None and row[:4] == (obj, event, SCOPE.index(scope), end),
                    'ruling record')
            request = dict(report_id=obj, body=row['body_bytes'])
            if action == 'dismiss-report':
                require(scope == 'dismissed' and end is None, 'report dismissal')
            else:
                require(scope in ('trade', 'social'), 'restriction scope')
                duration = (end - at) // 1000
                require(0 < duration <= MAX_TERM_SECONDS and deadline_after(at, duration) == end, 'restriction duration')
                request.update(scope=scope, duration_seconds=duration)
                self.unlifted[event] = target, at, end, reporter, actor
                if scope == 'trade':
                    # Latest expiry first; don't rescan every expired ruling on every trade.
                    heappush(self.trade[target], (-end, event))
        else:
            require(obj == data['ruling_id'] and obj in self.unlifted, 'restriction window')
            target, start, end, reporter, original = self.unlifted[obj]
            require(start <= at < end, 'restriction window')
            if action == 'appeal-restriction':
                require(actor == target and obj not in self.appealed, 'restriction authority')
                self.appealed.add(obj)
            else:
                require(actor not in (target, reporter, original), 'restriction authority')
                del self.unlifted[obj]
            request = dict(ruling_id=obj, body=data['body_bytes'])
        # Check private inputs locally. Neither retain nor include them in diagnostics.
        require(originals.stored_digest(self.db, event, request, 'body') == fingerprint, 'moderation request')

    def check_exhausted(self):
        super().check_exhausted()
        # Reconcile all evidence and effects, but never certify authority from the
        # existence of a ruling. This ledger has no grant that could justify one.
        require(not self.has_rulings, 'unproven ruling authority')

    def check_trade(self, member, at):
        queue = self.trade.get(member)
        while queue and queue[0][1] not in self.unlifted:
            heappop(queue)
        if queue:
            _, _, end, _, _ = self.unlifted[queue[0][1]]
            require(at >= end, 'trade restriction')
