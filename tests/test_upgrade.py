"""G2 rehearsal only: a new physical layout, NOT a reader for development snapshots."""

from contextlib import closing
import sqlite3
import subprocess
import sys
from unittest.mock import patch

from tests.contracts import ContractCase, OPTIONS, at
from tests.guild import NOW, key_hash
from yonder import snapshots, store
from yonder.server import inspect_guild

BASE = store.SCHEMA_VERSION
TRIAL = 0x47320001  # outside the sequence of server layouts
DAY = 86400


def rebuild(db):
    # Give the append order an explicit key. Audit reads these records in rowid
    # order, so copying just the two foreign keys in arbitrary order is unsafe.
    guards = db.execute("SELECT sql FROM sqlite_schema WHERE type='trigger' AND tbl_name='delegation_ends'").fetchall()
    db.execute('''CREATE TABLE new_ends (
        seq INTEGER PRIMARY KEY,
        delegation_id INTEGER NOT NULL UNIQUE REFERENCES delegations(delegation_id),
        event_id INTEGER NOT NULL UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED
    ) STRICT''')
    db.execute('INSERT INTO new_ends SELECT rowid,delegation_id,event_id FROM delegation_ends')
    db.execute('DROP TABLE delegation_ends')
    db.execute('ALTER TABLE new_ends RENAME TO delegation_ends')
    for sql, in guards:
        db.execute(sql)


def upgrade(directory, *, transform=rebuild):
    # One offline copy, no executescript (implicit commit), no in-place restore.
    uri = (directory / store.DB_NAME).resolve().as_uri() + '?mode=rw'
    with closing(sqlite3.connect(uri, uri=True, isolation_level=None)) as db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('PRAGMA synchronous=FULL')
        db.execute('BEGIN IMMEDIATE')
        version = db.execute('PRAGMA user_version').fetchone()[0]
        if version not in (BASE, TRIAL):
            raise ValueError('unsupported rehearsal input')
        issued = snapshots.check_snapshot(db)
        if version == BASE:
            transform(db)
            db.execute(f'PRAGMA user_version={TRIAL}')
        if not db.execute("SELECT 1 FROM pragma_table_info('delegation_ends') WHERE name='seq' AND pk=1").fetchone():
            raise ValueError('missing sequence')
        if snapshots.check_snapshot(db) != issued:
            raise ValueError('issuance changed')
        db.commit()


class Upgrade(ContractCase):
    policy = dict(public_fund_g=100000)

    def setUp(self):
        super().setUp()
        agent = self.call(self.c, 'join', self.invitation())['member_id']
        self.now = at(DAY + DAY // 4)
        self.claim_ubi = 'claim-ubi', dict(amount_g=10)
        self.claim_receipt = self.call(self.b, *self.claim_ubi)
        self.start_contract(OPTIONS)
        self.delegation = self.ref | dict(agent_id=agent, permission='submit', duration_seconds=30)
        for key in ('first', 'second'):
            grant = self.call(self.b, 'delegate', self.delegation, key)
            self.link = dict(delegation_id=grant['event_id'])
            self.call(self.b, 'revoke-delegation', self.link, key)
        self.worker = key_hash()
        old = self.call(self.b, 'me')['credential_id']
        self.call(self.b, 'rotate', dict(credential_id=old, new_key_hash=self.worker))
        self.original = self.path
        self.path = self.original.parent / 'offline'
        snapshots.backup(self.original, self.path)

    def snapshot(self):
        with store.connect(self.path, readonly=True) as db:
            db.execute('BEGIN')
            tables = ('genesis', 'members', 'credentials', 'invites', 'events', 'transfers', 'accounts',
                      'tasks', 'attempts', 'delegations')
            rows = {t: list(map(tuple, db.execute(f'SELECT rowid,* FROM {t} ORDER BY rowid'))) for t in tables}
            rows['contracts'] = list(map(tuple, db.execute('SELECT * FROM contracts ORDER BY task_id,version')))
            rows['ends'] = list(map(tuple, db.execute(
                'SELECT rowid,delegation_id,event_id FROM delegation_ends ORDER BY rowid')))
            rows['guards'] = list(db.execute("SELECT name,sql FROM sqlite_schema WHERE type='trigger' ORDER BY name"))
            return rows

    def check_history(self):
        self.assertEqual(self.call(self.worker, 'take', self.take), self.claim)
        self.assertEqual(self.call(self.worker, *self.claim_ubi), self.claim_receipt)
        self.reject('unauthorized', self.b, 'me')
        self.reject('state_changed', self.c, 'proxy-submit', self.link | dict(body='not authorized'))
        self.assert_assets(self.a, 500, frozen=500, escrow=500, pending=12, remainder=43_200_000)
        self.assert_assets(self.worker, 910, frozen=100, escrow=100, pending=2, remainder=43_200_000)
        self.assert_ledger(103010)

    def test_failure_crash_retry_and_finish_old_contract(self):
        before, contract = self.snapshot(), self.show()
        self.check_history()

        def lose_revocations(db):
            db.execute('DROP TRIGGER immutable_delegation_ends_DELETE')
            db.execute('DELETE FROM delegation_ends')
            rebuild(db)

        with self.assertRaisesRegex(ValueError, 'ledger audit failed'):
            upgrade(self.path, transform=lose_revocations)
        self.assertEqual(self.snapshot(), before)
        self.check_history()
        # Die after replacing the table, without unwinding Python or closing SQLite.
        script = '''import os, sys
from pathlib import Path
from tests.test_upgrade import upgrade, rebuild
def interrupt(db):
    rebuild(db)
    os._exit(27)
upgrade(Path(sys.argv[1]), transform=interrupt)'''
        self.assertEqual(subprocess.run([sys.executable, '-c', script, str(self.path)], timeout=20).returncode, 27)
        self.assertEqual(self.snapshot(), before)
        self.check_history()
        upgrade(self.path)
        with self.assertRaisesRegex(ValueError, 'unsupported schema'):
            inspect_guild(self.path)
        # Only the rehearsal reader supports the new layout; same service and policies.
        with patch.object(store, 'SCHEMA_VERSION', TRIAL):
            self.assertEqual(self.show(), contract)
            self.check_history()
            self.assertEqual(self.snapshot(), before)
            with store.connect(self.path) as db:
                with self.assertRaisesRegex(sqlite3.IntegrityError, 'immutable'):
                    db.execute('DELETE FROM delegation_ends')
                with self.assertRaisesRegex(sqlite3.IntegrityError, 'FOREIGN KEY'):
                    db.execute("INSERT INTO delegation_ends(delegation_id,event_id) VALUES (-1,-1)")
            grant = self.call(self.worker, 'delegate', self.delegation, 'fresh')
            self.call(self.c, 'proxy-submit', dict(delegation_id=grant['event_id'], body='delivery'))
            receipt = self.call(self.a, 'accept', self.ref)
            after = self.snapshot()
            upgrade(self.path)  # a retry must not restore the old copy over later writes
            self.assertEqual(self.call(self.a, 'accept', self.ref), receipt)
            self.assertEqual(self.snapshot(), after)
            self.assert_assets(self.worker, 1510, pending=2, remainder=43_200_000)
            self.assert_ledger(103010)
        self.path = self.original
        self.assertEqual(self.snapshot(), before)

    def test_baseline_and_issuance(self):
        report = inspect_guild(self.path, clock=lambda: self.now)
        self.assertEqual((report['schema_version'], report['contract_rules']), (BASE, 'settlement-v1'))
        self.assertEqual(report['economy'], dict(policy='income-test-v1', effective_at=NOW, public_fund_g=100000,
                                               grant_g=1000, daily_g=10, unclaimed_cap_g=300,
                                               asset_limit_g=3000, gift_threshold_g=5000))
        self.assertEqual(self.read(self.a, 'fund', before=0)['available_g'], 100000)
        self.now = at(31 * DAY)
        self.assert_assets(self.c, 1000, pending=300)
        self.assert_ledger(103010)
        for name in ('CONTRACT_RULES', 'INCOME_POLICY'):
            with self.subTest(name=name), patch.object(store, name, 2):
                with self.assertRaisesRegex(ValueError, 'unsupported guild rules'):
                    self.call(self.a, 'accept', self.ref)
