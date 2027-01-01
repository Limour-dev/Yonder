"""Reproduce the epoch and exercise the same physical laws after opening."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from yonder import audit, store
from yonder.common import DAY_MS, digest, epoch_ms
from yonder.genesis import initialize
from .guild import GuildTest, NOW


class Epoch(unittest.TestCase):
    def test_capped_claims_and_paid_births(self):
        path = Path(self.enterContext(TemporaryDirectory())) / 'first'
        initialize(path, clock=lambda: NOW, unclaimed_cap_g=30, history_days=10)
        with self.assertRaises(FileExistsError):
            initialize(path, clock=lambda: NOW)
        with store.connect(path) as db:
            db.execute('BEGIN IMMEDIATE')
            host, epoch = db.execute('SELECT host_u,created_at FROM world').fetchone()
            self.assertEqual(epoch, epoch_ms(NOW) - 10 * DAY_MS)
            rows = db.execute('''SELECT e.created_at,t.amount_g FROM transfers t
                JOIN events e ON e.id=t.event_id JOIN receipts r ON r.id=e.receipt_id
                WHERE source_kind='TIME' AND actor_u=? AND destination=? AND e.action=41 ORDER BY seq''', (host, host))
            self.assertEqual([((at-epoch)//DAY_MS, n) for at, n in rows], [(3, 30), (6, 30), (9, 30), (10, 10)])
            self.assertEqual(store.balance(db, host), 55)
            self.assertEqual(audit.verify(db), 100)
            db.execute('DELETE FROM balances')
            db.execute('DELETE FROM accrual')
            with self.assertRaises(audit.AuditError):
                audit.verify(db)
            audit.rebuild_projections(db)
            self.assertEqual(store.balance(db, host), 55)
            self.assertEqual(audit.verify(db), 100)

    def test_insufficient_days_do_not_leave_an_open_world(self):
        path = Path(self.enterContext(TemporaryDirectory())) / 'short'
        with self.assertRaisesRegex(store.Problem, 'insufficient_funds'):
            initialize(path, history_days=3)
        self.assertFalse((path / 'root.invite').exists())


class Resources(GuildTest):
    def test_paid_creation_cannot_be_delegated(self):
        held = dict(object_id=self.seed)
        source = dict(source_id=self.seed)
        invitation = dict(invite_hash=digest('synthetic'), **source)
        for op, data in [('create-object', {}), ('open-interior', held), ('fix-object', held | dict(place=True))]:
            self.reject('invalid_fields', self.a, op, data | source)
            self.reject('insufficient_funds', self.a, op, data)
        self.reject('insufficient_funds', self.a, 'invite', invitation)
        self.reject('unknown_action', self.a, 'transfer', dict(**source, destination=self.alice, amount_g=1))
        self.reject('invalid_fields', self.a, 'deposit-g', held | source | dict(amount_g=1))
        self.assertIn('held', self.read(self.a, 'object', **held))
        self.assert_ledger(1000)

    def test_atomic_creation_and_transfer_from_another_object(self):
        self.now = epoch_ms(self.now) + DAY_MS
        self.call(self.a, 'claim-ubi', dict(amount_g=1))
        first = dict(action='create-object')
        load = dict(action='deposit-g', source_id=self.seed, object_step=1, amount_g=500)
        before = self.read(self.a, 'objects')
        self.reject('insufficient_funds', self.a, 'together', dict(steps=[first, load]))
        self.assertEqual(before, self.read(self.a, 'objects'))
        self.assertEqual(self.read(self.a, 'wallet')['available_g'], 1)
        plan = dict(steps=[first, load | dict(amount_g=50)])
        receipt, replay = self.race(*[(self.a, 'together', plan)] * 2)
        self.assertEqual(receipt, replay)
        ship = receipt['event_ids'][0]
        self.assertEqual(self.read(self.a, 'object', object_id=ship)['held']['available_g'], 50)
        self.assertEqual(self.read(self.a, 'wallet')['available_g'], 0)
        self.assert_ledger(1001)
