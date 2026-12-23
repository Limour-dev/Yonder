"""Isolated service fixtures, with a per-test clock and SQLite directory."""

import concurrent.futures
from pathlib import Path
import secrets
import tempfile
import threading
import unittest

from yonder.common import digest
from yonder.contract import adapter
from yonder.responses import RESULTS
from yonder.secret_files import invite_code
from yonder.service import execute
from yonder import audit
from yonder.genesis import initialize
from yonder.store import Problem, connect
from yonder.transitions import expire_due

NOW = '2030-01-02T03:04:05.000+00:00'
POST = dict(title='test', criteria='text', reward_g=500, deposit_g=100)


def key_hash():
    """Synthetic signing key fingerprint for direct service calls."""
    return secrets.token_hex(32)


class GuildTest(unittest.TestCase):
    now = NOW
    grant_g = 1000
    policy = {}

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'guild'
        initialize(self.path, self.grant_g, clock=lambda: NOW, **self.policy)
        self.a, self.b, self.c = key_hash(), key_hash(), key_hash()
        self.root = (self.path / 'root.invite').read_text(encoding='ascii').strip()
        self.call(self.a, 'join', dict(invite=self.root, name='same'))
        self.call(self.b, 'join', self.invitation())

    def call(self, actor, op, data=None, key='test'):
        if op == 'scan':
            return expire_due(self.path, clock=lambda: self.now)
        result = execute(self.path, actor, op, data or {}, key, clock=lambda: self.now)
        self.assertEqual(adapter(RESULTS[op]).validate_python(result), result)
        return result

    def read(self, actor, action, **data):
        result = execute(self.path, actor, action, data, clock=lambda: self.now,
                         connection=connect(self.path, readonly=True))
        self.assertEqual(adapter(RESULTS[action]).validate_python(result), result)
        return result

    def invitation(self):
        code = invite_code()
        self.call(self.a, 'invite', {'invite_hash': digest(code)}, key=secrets.token_hex(8))
        return dict(invite=code)

    def appoint_appeals(self):
        self.appeals = key_hash()
        member = self.call(self.appeals, 'join', self.invitation())['member_id']
        self.call(self.a, 'set-duty', dict(duty='appeals', member_id=member), 'appeals')

    def add_jury(self, count=3):
        jurors = {}
        for _ in range(count):
            key = key_hash()
            jurors[self.call(key, 'join', self.invitation())['member_id']] = key
            self.call(key, 'volunteer-jury')
        return jurors

    def reject(self, code, *args):
        with self.assertRaises(Problem) as failure:
            self.call(*args)
        self.assertEqual(failure.exception.code, code)

    def race(self, *operations):
        barrier = threading.Barrier(len(operations), timeout=5)

        def compete(args):
            barrier.wait()
            try:
                return self.call(*args)
            except Problem as error:
                return error.code

        with concurrent.futures.ThreadPoolExecutor(max_workers=len(operations)) as pool:
            return list(pool.map(compete, operations))

    def assert_assets(self, actor, available, *, frozen=0, escrow=0, reserved=0, pending=0, remainder=0, giftable=0):
        """Frozen includes own reservations; associated escrow can belong to someone else."""
        wallet = self.read(actor, 'wallet')
        self.assertEqual((wallet['available_g'], wallet['escrow_g']), (available, escrow))
        owned = available + frozen
        expected = dict(available_g=available, owned_g=owned, reserved_sponsorship_g=reserved,
                        pending_g=pending, pending_remainder=remainder, total_whole_g=owned + pending,
                        giftable_g=giftable)
        info = self.read(actor, 'ubi')
        self.assertEqual({k: info[k] for k in expected}, expected)

    def assert_ledger(self, supply):
        with connect(self.path, readonly=True) as db:
            db.execute('BEGIN')
            self.assertIsNone(db.execute('PRAGMA foreign_key_check').fetchone())
            self.assertEqual(audit.verify(db), supply)
