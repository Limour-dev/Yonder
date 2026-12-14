from datetime import datetime, timedelta
import sqlite3
import subprocess
import sys

from tests.test_cli import ClientCase
from tests.test_service import GuildTest, NOW, POST
from yonder.server import inspect_guild
from yonder.service import expire_due
from yonder.store import backup, balance, connect, initialize


def day(n, micros=0):
    stamp = datetime.fromisoformat(NOW) + timedelta(days=n, microseconds=micros)
    return stamp.isoformat(timespec='microseconds')


class Names(GuildTest):
    rare_names = ('远方', 'Café')

    def call(self, actor, op, *args, **kwargs):
        if op == 'scan':
            return expire_due(self.path, clock=lambda: self.now)
        return super().call(actor, op, *args, **kwargs)

    def lot(self, actor):
        return self.call(actor, 'rare-names', {'before': 0})['items'][0]

    def test_join_rejected_name_does_not_consume_invite_or_issue_grant(self):
        invite = self.invitation()
        self.reject('name_taken', self.c, 'join', invite | {'name': ' ＳaＭＥ '})
        self.reject('rare_name', self.c, 'join', invite | {'name': 'Cafe\u0301'})
        self.reject('unauthorized', self.c, 'me')
        self.assert_ledger(2000)
        joined = self.call(self.c, 'join', invite | {'name': ''})
        self.assertEqual(joined['name'], joined['member_id'])
        self.assertIsNone(self.call(self.c, 'me')['name_lease'])
        for name in (joined['member_id'].upper(), 'sa\u200bme', '远\ufe0f方', 'x\ny'):
            self.reject('invalid_name', self.c, 'lease-name', {'name': name})
        self.reject('rare_name', self.c, 'lease-name', {'name': '远方'})
        self.assert_ledger(3000)
        with self.assertRaisesRegex(ValueError, 'duplicate'):
            initialize(self.path.parent / 'bad', 100, rare_names=['ABC', 'ａｂｃ'])

    def test_priority_only_owner_one_extension_no_lost_days(self):
        lease = self.call(self.a, 'me')['name_lease']
        self.assertEqual(lease['expires_at'], day(30))
        self.assertEqual(lease['renew_from'], day(23))
        data = dict(lease_id=lease['lease_id'], price_g=0)
        self.now = day(23, -1)
        self.reject('too_early', self.a, 'renew-name', data)
        self.now = day(23)
        self.assertTrue(self.call(self.a, 'me')['name_lease']['can_renew'])
        self.reject('lease_changed', self.b, 'renew-name', data)
        self.reject('name_taken', self.b, 'lease-name', {'name': 'Same'})
        results = self.race(*[(self.a, 'renew-name', data, str(i)) for i in range(3)])
        self.assertEqual(results.count('lease_changed'), 2)
        i = next(i for i, r in enumerate(results) if isinstance(r, dict))
        self.now = day(30)
        self.assertEqual(results[i], self.call(self.a, 'renew-name', data, str(i)))
        self.assertEqual(self.call(self.a, 'me')['name_lease']['expires_at'], day(60))
        self.assertEqual(self.call(self.a, 'wallet')['available_g'], 1000)

    def test_expiry_without_scan_unique_reassignment_does_not_move_contract(self):
        me = self.call(self.a, 'me')
        self.call(self.c, 'join', self.invitation())
        task = self.call(self.a, 'post', POST)['task_id']
        self.now = day(30, -1)
        self.reject('name_taken', self.b, 'lease-name', {'name': 'same'})
        self.now = day(30)
        self.assertEqual(self.call(self.a, 'me')['name'], me['member_id'])
        self.reject('lease_changed', self.a, 'renew-name',
                    dict(lease_id=me['name_lease']['lease_id'], price_g=0))
        b, c = self.race((self.b, 'lease-name', {'name': 'same'}), (self.c, 'lease-name', {'name': 'SAME'}))
        self.assertEqual([b, c].count('name_taken'), 1)
        winner = self.c if b == 'name_taken' else self.b
        ref = dict(task_id=task)
        taken = self.call(winner, 'take', ref | {'version': 1})
        result = self.call(winner, 'show', ref)
        self.assertEqual(result['publisher_name'], me['member_id'])
        self.assertEqual(result['worker_name'].lower(), 'same')
        attempt = {'attempt_id': taken['attempt_id']}
        self.call(winner, 'submit', attempt | {'body': 'ok'})
        self.reject('forbidden', winner, 'accept', attempt)
        self.call(self.a, 'accept', attempt)
        self.assert_ledger(3000)

    def test_release_bound_to_current_lease(self):
        ref = {'lease_id': self.call(self.a, 'me')['name_lease']['lease_id']}
        self.reject('lease_changed', self.b, 'release-name', ref)
        self.reject('lease_changed', self.a, 'lease-name', {'name': 'Other'})
        release = self.call(self.a, 'release-name', ref)
        self.call(self.a, 'lease-name', {'name': 'New  Name'})
        self.assertEqual(self.call(self.a, 'release-name', ref), release)
        self.reject('lease_changed', self.a, 'release-name', ref, 'again')
        self.reject('name_taken', self.b, 'lease-name', {'name': 'new name'})
        self.assertEqual(self.call(self.a, 'me')['name'], 'New Name')

    def test_bids_refunds_snapshot_award_paid_renewal_and_reauction(self):
        lot = self.lot(self.b)
        ref = {'auction_id': lot['auction_id']}
        first = ref | {'amount_g': 40}
        bid = self.call(self.b, 'bid-name', first)
        self.assertEqual(bid['closes_at'], day(1))
        self.assertEqual(self.call(self.b, 'wallet')['escrow_g'], 40)
        self.reject('leading_bid', self.b, 'lease-name', {'name': 'occupied'})
        self.reject('leading_bid', self.b, 'bid-name', first, 'again')
        self.reject('lease_changed', self.a, 'bid-name', first)
        lease = self.call(self.a, 'me')['name_lease']['lease_id']
        replace = ref | {'replace_lease_id': lease}
        self.reject('bid_too_low', self.a, 'bid-name', replace | {'amount_g': 40})
        self.reject('insufficient_funds', self.a, 'bid-name', replace | {'amount_g': 1001})
        self.assertTrue(self.lot(self.b)['leading'])
        self.now = day(1, -1)
        top = replace | {'amount_g': 70}
        receipt = self.call(self.a, 'bid-name', top)
        self.assertEqual(receipt['closes_at'], day(1))
        self.assertEqual(self.call(self.b, 'bid-name', first), bid)
        self.assertEqual(self.call(self.b, 'wallet')['available_g'], 1000)
        self.assertEqual(self.call(self.a, 'me')['name'], 'same')
        self.reject('leading_bid', self.a, 'release-name', {'lease_id': lease})
        snapshot = self.path.parent / 'restored'
        backup(self.path, snapshot)
        self.path = snapshot
        self.now = day(1)
        self.reject('auction_closed', self.b, 'bid-name', ref | {'amount_g': 80}, 'late')
        self.assertTrue(self.lot(self.b)['pending_award'])
        exposure = inspect_guild(self.path, clock=lambda: self.now)['auctions']
        self.assertEqual(exposure, dict(active_count=1, due_count=1, earliest_close_at=day(1), escrow_g=70))
        self.assertEqual(self.call(self.a, 'wallet')['escrow_g'], 70)
        self.assertEqual(sum(self.race((None, 'scan'), (None, 'scan'))), 1)
        self.assertEqual(self.call(self.a, 'bid-name', top), receipt)
        self.assertIsNone(self.lot(self.b)['auction_id'])
        self.assertEqual(self.call(self.a, 'wallet')['escrow_g'], 0)
        self.assertEqual(self.call(self.a, 'me')['name'], 'Café')
        won = self.call(self.a, 'me')['name_lease']
        self.assertEqual(won['price_g'], 70)
        self.now = day(24)
        renew = dict(lease_id=won['lease_id'], price_g=70)
        self.reject('lease_changed', self.a, 'renew-name', renew | {'price_g': 0})
        paid = self.call(self.a, 'renew-name', renew)
        self.assertEqual(self.call(self.a, 'renew-name', renew), paid)
        self.assertEqual(self.call(self.a, 'wallet')['available_g'], 860)
        self.assertEqual(self.lot(self.b)['expires_at'], day(61))
        with connect(self.path) as db:
            self.assertEqual(balance(db, 'name_fees'), 140)
        self.now = day(61)
        self.assertIsNone(self.call(self.a, 'me')['name_lease'])
        self.reject('auction_closed', self.b, 'bid-name', first, 'stale')
        new_id = self.lot(self.b)['auction_id']
        self.assertNotEqual(new_id, ref['auction_id'])
        self.call(self.b, 'bid-name', dict(auction_id=new_id, amount_g=1), 'new')
        self.assert_ledger(2000)

    def test_racing_bids_and_interrupted_award(self):
        self.call(self.c, 'join', self.invitation())
        ref = dict(auction_id=self.lot(self.b)['auction_id'], amount_g=800)
        for bad in (0, -1, True, 1.5):
            self.reject('invalid_integer', self.b, 'bid-name', ref | {'amount_g': bad})
        results = self.race((self.b, 'bid-name', ref), (self.c, 'bid-name', ref))
        self.assertEqual(results.count('bid_too_low'), 1)
        winner = self.b if results[1] == 'bid_too_low' else self.c
        self.now = day(1)
        with connect(self.path) as db:
            db.execute('''CREATE TRIGGER interrupt BEFORE INSERT ON events WHEN NEW.action='award-name'
                          BEGIN SELECT RAISE(ABORT,'failure after rent'); END''')
            with self.assertRaises(sqlite3.IntegrityError):
                self.call(None, 'scan')
            db.execute('DROP TRIGGER interrupt')
            self.assertEqual(balance(db, 'name_fees'), 0)
        self.assertEqual(self.call(winner, 'wallet')['escrow_g'], 800)
        self.assertIsNone(self.call(winner, 'me')['name_lease'])
        self.call(None, 'scan')
        self.now = day(24)
        won = self.call(winner, 'me')['name_lease']
        self.reject('insufficient_funds', winner, 'renew-name', dict(lease_id=won['lease_id'], price_g=800))
        self.assertEqual(self.call(winner, 'me')['name_lease'], won)
        self.assert_ledger(3000)


class NameCLI(ClientCase):
    def boot(self):
        self.server_command('init', self.guild, '--grant', '1000', '--rare-name', '星')
        self.start(self.guild)

    def test_id_only_join_and_bid_restart_guard(self):
        joined = self.cli('A', 'join', body=(self.guild / 'root.invite').read_bytes())
        self.assertEqual(joined['name'], joined['member_id'])
        leased = self.cli('A', 'lease-name', '小星', '--key', 'get')['name_lease']
        self.cli('A', 'renew-name', leased['lease_id'], '--price', '0', '--key', 'next', error='too_early')
        self.cli('A', 'release-name', leased['lease_id'], '--key', 'drop')
        lot = self.cli('A', 'rare-names')['items'][0]
        args = ['bid-name', lot['auction_id'], '--amount', '10', '--key', 'bid']
        bid = self.cli('A', *args)
        self.stop()
        refused = subprocess.run([sys.executable, '-m', 'yonder.server', 'serve', self.guild, '--port', '0'],
                                 capture_output=True, timeout=10)
        self.assertIn(b'--resume-timers', refused.stderr)
        self.start(self.guild, '--resume-timers')
        self.assertEqual(self.cli('A', *args), bid)
        self.assertEqual(self.cli('A', 'me')['leading_bid']['amount_g'], 10)
