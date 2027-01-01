"""Recover a temporary guild after the reused writer exits without closing SQLite."""

import asyncio
from functools import partial
import json
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

from .guild import GuildTest, NOW
from yonder import server, service, store, transitions
from yonder.contract import adapter
from yonder.commons_api import Backed




def receipt(data):
    return data if 'refund_g' in data else adapter(Backed).validate_python(data)


BEFORE, AFTER = 70, 71
DUE = '2030-01-02T03:05:05.000+00:00'
DURATION = {'duration_seconds': 60}


def crash_writer():
    directory, first, second, committed = json.load(sys.stdin)
    directory = Path(directory)
    wal = directory / (store.DB_NAME + '-wal')
    app = server.GuildServer(directory)

    class CrashWriter(store.Connection):
        def commit(db):
            if not hasattr(db, 'first_size'):
                # Keep the first receipt exclusively in the WAL. Force dirty pages
                # of the next transaction to spill before it reaches commit().
                db.execute('PRAGMA wal_autocheckpoint=0')
                super().commit()
                db.first_size = wal.stat().st_size
                db.execute('PRAGMA cache_size=1')
                db.execute('PRAGMA cache_spill=ON')
                return

            if not db.in_transaction:
                raise AssertionError('expected an uncommitted transaction')
            event, result = db.execute('''SELECT id,result FROM events WHERE action=100
                                         UNION ALL SELECT id,result FROM receipts WHERE action=114 AND request_key='retry' ''').fetchone()
            print(json.dumps([db.first_size, event, json.loads(result)]), flush=True)
            if not committed:
                os._exit(BEFORE)
            super().commit()
            os._exit(AFTER)

    async def exercise():
        receipt = await app.outcome(service.Intent(*first))
        print(json.dumps(adapter(Backed).validate_python(receipt)), flush=True)
        if second is None:
            await app.scan()
        else:
            await app.outcome(service.Intent(*second))
        raise AssertionError('writer returned instead of exiting at commit')

    with (patch.object(store, 'Connection', CrashWriter),
          patch.object(server, 'execute', partial(service.execute, clock=lambda: NOW)),
          patch.object(server, 'expire_due', partial(transitions.expire_due, clock=lambda: DUE))):
        asyncio.run(exercise())


class WalRecovery(GuildTest):
    funded = True
    reuse_connections = False  # Recovery must be the first open after the writer crashes.

    def backing(self):
        work = self.call(self.b, 'make-promise', dict(statement='research'))['promise_id']
        return dict(eternity_g=2, work_id=work, recipient_id=self.read(self.b, 'me')['member_id'], statement='funding',
                    reviewer_ids=[self.read(self.a, 'me')['member_id']], amount_g=100, duration_seconds=60)
    def recover(self, committed, first, second=None):
        main = self.path / store.DB_NAME
        original = main.read_bytes()
        child = subprocess.run(
            [sys.executable, '-c', 'from tests.api.test_wal_recovery import crash_writer; crash_writer()'],
            input=json.dumps([str(self.path), first, second, committed]),
            text=True, capture_output=True, timeout=10)
        self.assertEqual(child.returncode, AFTER if committed else BEFORE, child.stderr)
        previous, (size, event, attempted) = map(json.loads, child.stdout.splitlines())
        attempted = receipt(attempted)
        self.assertGreater(size, 32)
        self.assertGreater((self.path / (store.DB_NAME + '-wal')).stat().st_size, size)
        self.assertEqual(main.read_bytes(), original)

        # The first open is the same read-only integrity and timer check as `inspect`.
        report = server.inspect_guild(self.path, clock=lambda: DUE)
        for field in ('node_id', 'guild_id'):
            self.assertEqual(report[field], previous[field])
        with store.connect(self.path, readonly=True) as db:
            for ident, expected in [(int(previous['event_id'], 16), previous), (event, attempted if committed else None)]:
                row = db.execute('SELECT coalesce(r.result,e.result) FROM events e LEFT JOIN receipts r ON r.id=e.receipt_id WHERE e.id=?', (ident,)).fetchone()
                self.assertEqual(receipt(json.loads(row[0])) if row else None, expected)
        self.assert_ledger(12000)
        self.assertEqual(self.call(*first), previous)
        return report['timers'], previous, event, attempted

    def assert_funded_posts(self, *receipts):
        """Only A has posted, in receipt order; no subsequent contract changes."""
        with store.connect(self.path, readonly=True) as db:
            store.check_database(db)
            for table in ('commitments', 'transfers WHERE kind=17', 'events WHERE action=114'):
                self.assertEqual(db.execute(f'SELECT count(*) FROM {table}').fetchone()[0], len(receipts), table)
            funds = db.execute("SELECT event_id,reference,amount_g FROM transfers WHERE kind=17 ORDER BY seq")
            self.assertEqual(list(map(tuple, funds)), [
                (int(r['event_id'], 16), int(r['promise_id'], 16), 100) for r in receipts])
        wallet = self.call(self.a, 'wallet')
        escrow = len(receipts) * 100
        self.assertEqual((wallet['available_g'], wallet['escrow_g']), (999 - len(receipts) - escrow, escrow))

    def check_posts(self, committed):
        terms = self.backing()
        retry = (self.a, 'back-promise', dict(terms, eternity_g=1), 'retry')
        _, first, event, attempted = self.recover(committed, (self.a, 'back-promise', terms, 'first'), retry)
        self.assertEqual(event, int(attempted['event_id'], 16))
        if committed:
            self.assert_funded_posts(first, attempted)
        else:
            self.assert_funded_posts(first)
        receipt = self.call(*retry)
        if committed:
            self.assertEqual(receipt, attempted)
        self.assertEqual(self.call(*retry), receipt)
        self.assert_funded_posts(first, receipt)
        self.assert_ledger(12000)

    def check_expiry(self, committed):
        timers, claim, event, attempted = self.recover(committed, (self.a, 'back-promise', self.backing(), 'fund'))
        self.assertEqual(attempted, dict(refund_g=100))
        self.assertEqual((timers['due_count'], timers['escrow_g']), (0, 0) if committed else (1, 100))
        self.now = DUE
        self.assertEqual(self.call(None, 'scan'), 0 if committed else 1)
        self.assertEqual(self.call(None, 'scan'), 0)
        result = self.read(self.a, 'promise', promise_id=claim['promise_id'])
        self.assertEqual(result['outcome'], 'refunded')
        if committed:
            self.assertEqual(int(result['completion_id'], 16), event)
        self.assert_assets(self.a, 998, remainder=6_000_000)
        self.assert_ledger(12000)

    def test_exit_before_post_commit(self):
        self.check_posts(False)

    def test_exit_after_post_commit(self):
        self.check_posts(True)

    def test_exit_before_expiry_commit(self):
        self.check_expiry(False)

    def test_exit_after_expiry_commit(self):
        self.check_expiry(True)
