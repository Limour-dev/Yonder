"""Isolated service fixtures, with a per-test clock and SQLite directory."""

import concurrent.futures
from pathlib import Path
import secrets
import tempfile
import threading
import unittest

from yonder.common import digest, encode, epoch_ms
from yonder.secret_files import invite_code
from yonder.service import invoke
from yonder import audit, codes, originals, store
from yonder.transaction import Transaction
from yonder.genesis import initialize
from yonder.store import Problem, connect
from yonder.transitions import expire_due

NOW = '2030-01-02T03:04:05.000+00:00'


def key_hash():
    """Synthetic signing key fingerprint for direct service calls."""
    return secrets.token_hex(32)


class GuildTest(unittest.TestCase):
    now = NOW
    funded = False
    policy = dict(public_fund_g=1000)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'guild'
        policy = self.policy.copy()
        if self.funded:
            self.now = '2029-12-23T03:04:05.000+00:00'
            policy.update(daily_g=100, unclaimed_cap_g=1000)
        initialize(self.path, clock=lambda: self.now, **policy)
        self.a, self.b, self.c = key_hash(), key_hash(), key_hash()
        self.root = (self.path / 'root.invite').read_text(encoding='ascii').strip()
        self.call(self.a, 'join', dict(invite=self.root, name='same'))
        self.seed = self.read(self.a, 'objects', hall=True)['items'][0]['object_id']
        self.call(self.a, 'take-object', dict(object_id=self.seed), 'seed')
        self.call(self.b, 'join', self.invitation())
        if self.funded:
            self.now = NOW
            for actor in (self.a, self.b):
                self.call(actor, 'claim-ubi', dict(amount_g=1000), 'initial-claim')

    def call(self, actor, op, data=None, key='test'):
        if op == 'scan':
            return expire_due(self.path, clock=lambda: self.now).processed
        if op == 'send' and data.keys() & {'room_id', 'member_id'}:
            data = dict(data, mail_epoch=self.read(actor, 'mail-window')['mail_epoch'])
        result = invoke(self.path, actor, op, data or {}, key, clock=lambda: self.now)
        return result

    def read(self, actor, action, **data):
        result = invoke(self.path, actor, action, data, clock=lambda: self.now,
                         connection=connect(self.path, readonly=True))
        return result

    def invitation(self):
        code = invite_code()
        self.call(self.a, 'invite', {'invite_hash': digest(code), 'seal_id': self.seed}, key=secrets.token_hex(8))
        return dict(invite=code)

    def historical_ruling(self, report, scope, *, seconds=60):
        """An existing row for enforcement tests, not authority to issue a new ruling."""
        ref = int(report['report_id'], 16)
        request = dict(report_id=ref, body='reason')
        expiry = None
        action = 'dismiss-report'
        if scope != 'dismissed':
            action = 'restrict'
            request.update(scope=scope, duration_seconds=seconds)
            expiry = epoch_ms(self.now) + seconds * 1000
        with connect(self.path) as db:
            tx = Transaction(db, None)
            event = store.uid(tx)
            size = originals.save(tx, event, request['body'])
            tx.execute('INSERT INTO rulings VALUES (?,?,?,?,?)', (ref, event, codes.SCOPE.index(scope), size, expiry))
            result = dict(report_id=ref, ruling_id=event, member_id=int(report['member_id'], 16), scope=scope, expires_at=expiry)
            self.history_event(tx, event, self.a, action, ref, request, result)
            tx.commit()
        return f'{event:016x}'

    def history_event(self, tx, event, actor, action, ref, request, result):
        member, credential = tx.execute('SELECT member_id,id FROM credentials WHERE key_hash=?',
                                        (bytes.fromhex(actor),)).fetchone()
        at = epoch_ms(self.now)
        receipt = encode(dict(result, event_id=event, at=at)).decode()
        tx.execute('INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?)',
                   (event, member, credential, codes.ACTION[action], str(event), store.request_digest(request), ref, at, receipt))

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

    def assert_assets(self, actor, available, *, frozen=0, escrow=0, reserved=0, pending=0, remainder=0):
        """Frozen includes own reservations; associated escrow can belong to someone else."""
        wallet = self.read(actor, 'wallet')
        self.assertEqual((wallet['available_g'], wallet['escrow_g']), (available, escrow))
        owned = available + frozen
        expected = dict(available_g=available, owned_g=owned, reserved_sponsorship_g=reserved,
                        pending_g=pending, pending_remainder=remainder, total_whole_g=owned + pending)
        info = self.read(actor, 'ubi')
        self.assertEqual({k: info[k] for k in expected}, expected)

    def assert_ledger(self, supply):
        with connect(self.path, readonly=True) as db:
            db.execute('BEGIN')
            self.assertIsNone(db.execute('PRAGMA foreign_key_check').fetchone())
            self.assertEqual(audit.verify(db), supply)
