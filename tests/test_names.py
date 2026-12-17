from datetime import datetime, timedelta
import sqlite3
from unittest.mock import patch

from tests.client import ClientCase
from tests.guild import GuildTest, NOW, POST
from yonder.server import inspect_guild
from yonder.store import backup, balance, connect, initialize


def day(n, micros=0):
    stamp = datetime.fromisoformat(NOW) + timedelta(days=n, microseconds=micros)
    return stamp.isoformat(timespec='microseconds')


class Names(GuildTest):
    rare_names = ('远方', 'Café')
    policy = dict(asset_limit_g=950, gift_threshold_g=970)

    def lot(self, actor):
        return self.call(actor, 'rare-names', {'before': 0})['items'][0]

    def notices(self, actor, before=0):
        return self.call(actor, 'name-notices', {'before': before})

    def test_closed_to_new_bids_but_preserves_escrow_receipts_and_renewal(self):
        lot = self.lot(self.b)
        self.assertFalse(lot['can_bid'])
        self.assertIsNone(lot['auction_id'])
        with connect(self.path, readonly=True) as db:
            auction = db.execute('SELECT auction_id FROM rare_names WHERE name=?', (lot['name'],)).fetchone()[0]
        first = self.b, 'bid-name', dict(auction_id=auction, amount_g=40)
        self.reject('bidding_closed', *first)
        self.assert_assets(self.b, 1000, giftable=30)
        with patch('yonder.names.BIDDING_OPEN', True):  # fixture: one pre-closure commitment
            receipt = self.call(*first)
        self.assertEqual(self.call(*first), receipt)
        self.assertFalse(self.lot(self.a)['can_bid'])
        lease = self.read(self.a, 'me')['name_lease']['lease_id']
        self.reject('bidding_closed', self.a, 'bid-name', dict(auction_id=auction, amount_g=50, replace_lease_id=lease))
        self.assert_assets(self.b, 960, escrow=40, frozen=40, giftable=30)
        self.now = day(1)
        self.assertEqual(self.call(None, 'scan'), 1)
        self.now = day(24)
        won = self.read(self.b, 'me')['name_lease']
        self.call(self.b, 'renew-name', dict(lease_id=won['lease_id'], price_g=40))
        self.assert_assets(self.b, 920)
        self.assert_ledger(2000)

    @patch('yonder.names.BIDDING_OPEN', True)
    def test_renewal_reminder_tracks_current_lease_and_leading_bid(self):
        def reminder():
            lease = self.notices(self.a)['name_lease']
            return lease['reminder'], lease['can_renew']

        self.now = day(23, -1)
        self.assertEqual(reminder(), (None, False))
        self.now = day(23)
        self.assertEqual(reminder(), ('renewal_open', True))
        self.now = day(29, -1)
        self.assertEqual(reminder(), ('renewal_open', True))
        self.now = day(29)
        self.assertEqual(reminder(), ('expires_soon', True))
        lease = self.call(self.a, 'me')['name_lease']['lease_id']
        auction = self.lot(self.a)['auction_id']
        self.call(self.a, 'bid-name', dict(auction_id=auction, amount_g=1, replace_lease_id=lease))
        self.assertEqual(reminder(), ('expires_soon', False))
        self.assertEqual(self.notices(self.a)['unread_name_notices'], 0)
        self.now = day(30, -1)
        self.call(self.b, 'bid-name', dict(auction_id=auction, amount_g=2))
        self.assertEqual(reminder(), ('expires_soon', True))
        self.call(self.a, 'renew-name', dict(lease_id=lease, price_g=0))
        self.assertEqual(reminder(), (None, False))
        self.now = day(60)
        self.assertIsNone(self.notices(self.a)['name_lease'])
        self.assertEqual(self.call(self.a, 'me')['unread_name_notices'], 1)
        self.assert_ledger(2000)

    @patch('yonder.names.BIDDING_OPEN', True)
    def test_private_outcomes_retries_and_snapshot(self):
        auction = self.lot(self.b)['auction_id']
        bid = self.call(self.b, 'bid-name', dict(auction_id=auction, amount_g=12))['event_id']
        read = ('read-name-notice', {'bid_id': bid}, bid)
        self.reject('not_found', self.b, *read)
        self.reject('unauthorized', self.c, 'name-notices', {'before': 0})
        me = self.call(self.a, 'me')
        self.reject('invalid_fields', self.b, 'name-notices', {'before': 0, 'member_id': me['member_id']})
        self.now = day(1, -1)
        top = self.call(self.a, 'bid-name', dict(auction_id=auction, amount_g=40,
                                                  replace_lease_id=me['name_lease']['lease_id']))
        self.reject('not_found', self.a, *read)
        self.reject('invalid_key', self.b, *read[:2], 'different')
        results = self.notices(self.b)
        self.assertEqual(results, self.notices(self.b))
        self.assertEqual(results['unread_name_notices'], 1)
        item, = results['items']
        self.assertEqual(item, dict(seq=item['seq'], amount_g=12, kind='outbid', name='Café', bid_id=bid,
                                    auction_id=auction, resolution_event_id=top['event_id'],
                                    created_at=self.now, read_at=None))
        self.now = day(1)
        self.assertEqual(self.notices(self.a)['items'], [])  # Closed, not awarded by a read.
        self.assertEqual(self.call(self.a, 'wallet')['escrow_g'], 40)
        self.call(None, 'scan')
        won, = self.notices(self.a)['items']
        self.assertEqual((won['kind'], won['bid_id'], won['amount_g']), ('won', top['event_id'], 40))
        self.assertEqual(won['created_at'], self.now)
        self.now = day(24)
        lease = self.call(self.a, 'me')['name_lease']
        self.call(self.a, 'renew-name', dict(lease_id=lease['lease_id'], price_g=40))
        self.assertEqual(self.notices(self.a)['items'], [won])
        history = self.call(self.b, 'history', {'before': 0})
        for actor, expected in [(self.b, [('name_refund', 12, -12), ('name_bid', -12, 12)]),
                                (self.a, [('name_rent', -40, 0), ('name_rent', 0, -40), ('name_bid', -40, 40)])]:
            rows = self.call(actor, 'history', {'before': 0})['items']
            self.assertEqual([(r['kind'], r['available_delta_g'], r['escrow_delta_g']) for r in rows
                              if r['kind'] != 'grant'], expected)
        first, second = self.race((self.b, *read), (self.b, *read))
        self.assertEqual(first, second)
        snapshot = self.path.parent / 'snapshot'
        backup(self.path, snapshot)
        self.path = snapshot
        self.now = day(61)
        self.call(None, 'scan')
        self.assertEqual(first, self.call(self.b, *read))
        self.assertEqual(self.notices(self.b)['items'], [item | {'read_at': day(24)}])
        self.assertEqual(self.call(self.b, 'me')['unread_name_notices'], 0)
        self.assertEqual(self.call(self.b, 'history', {'before': 0}), history)
        self.assertEqual(self.notices(self.a)['items'], [won])
        self.assert_ledger(2000)

    @patch('yonder.names.BIDDING_OPEN', True)
    def test_notices_page_and_read_individual_bids_while_leading(self):
        auction = self.lot(self.b)['auction_id']
        lease = self.call(self.a, 'me')['name_lease']['lease_id']
        for i in range(43):
            data = dict(auction_id=auction, amount_g=i + 1)
            if i % 2:
                self.call(self.a, 'bid-name', data | {'replace_lease_id': lease}, str(i))
            else:
                self.call(self.b, 'bid-name', data, str(i))
        first = self.notices(self.b)
        self.assertEqual(len(first['items']), 20)
        self.assertEqual(first['unread_name_notices'], 21)
        bid = first['items'][3]['bid_id']
        self.call(self.b, 'read-name-notice', {'bid_id': bid}, bid)
        self.call(self.a, 'bid-name', dict(auction_id=auction, amount_g=44, replace_lease_id=lease), 'last')
        tail = self.notices(self.b, first['next_before'])
        self.assertIsNone(tail['next_before'])
        self.assertEqual([r['amount_g'] for r in first['items'] + tail['items']], list(range(41, 0, -2)))
        fresh = self.notices(self.b)
        self.assertEqual(fresh['unread_name_notices'], 21)
        self.assertEqual([r['bid_id'] for r in fresh['items'] if r['read_at']], [bid])
        self.assertEqual(self.notices(self.a)['unread_name_notices'], 21)
        self.assert_ledger(2000)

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
        self.now = day(29)  # The open commission spans the nickname change.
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

    @patch('yonder.names.BIDDING_OPEN', True)
    def test_bids_refunds_snapshot_award_paid_renewal_and_reauction(self):
        lot = self.lot(self.b)
        ref = {'auction_id': lot['auction_id']}
        first = ref | {'amount_g': 40}
        bid = self.call(self.b, 'bid-name', first)
        self.assertEqual(bid['closes_at'], day(1))
        self.assert_assets(self.b, 960, frozen=40, escrow=40, giftable=30)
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
        self.assert_assets(self.b, 1000, giftable=30)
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
        self.assert_assets(self.a, 930, frozen=70, escrow=70, giftable=30)
        self.assertEqual(sum(self.race((None, 'scan'), (None, 'scan'))), 1)
        self.assertEqual(self.call(self.a, 'bid-name', top), receipt)
        self.assertIsNone(self.lot(self.b)['auction_id'])
        self.assert_assets(self.a, 930)
        self.reject('gift_limit', self.a, 'gift', dict(member_id=self.read(self.b, 'me')['member_id'], amount_g=1))
        self.assertEqual(self.call(self.a, 'me')['name'], 'Café')
        won = self.call(self.a, 'me')['name_lease']
        self.assertEqual(won['price_g'], 70)
        self.now = day(24)
        self.assert_assets(self.a, 930, pending=20)
        renew = dict(lease_id=won['lease_id'], price_g=70)
        self.reject('lease_changed', self.a, 'renew-name', renew | {'price_g': 0})
        paid = self.call(self.a, 'renew-name', renew)
        self.assertEqual(self.call(self.a, 'renew-name', renew), paid)
        self.assert_assets(self.a, 860, pending=20)
        self.assertEqual(self.lot(self.b)['expires_at'], day(61))
        with connect(self.path) as db:
            self.assertEqual(balance(db, 'name_fees'), 140)
        self.now = day(61)
        self.assert_assets(self.a, 860, pending=90)
        self.assert_assets(self.b, 1000, giftable=30)
        self.assertIsNone(self.call(self.a, 'me')['name_lease'])
        self.reject('auction_closed', self.b, 'bid-name', first, 'stale')
        new_id = self.lot(self.b)['auction_id']
        self.assertNotEqual(new_id, ref['auction_id'])
        again = self.call(self.b, 'bid-name', dict(auction_id=new_id, amount_g=1), 'new')
        # The same name has changed lease and auction IDs, but old bid outcomes stay put.
        bids = [bid['event_id'], receipt['event_id'], again['event_id']]
        states = inspect_guild(self.path, clock=lambda: self.now, bid_ids=bids)['bid_states']
        self.assert_assets(self.b, 999, frozen=1, escrow=1, giftable=30)
        self.assertEqual(states, {bids[0]: 'outbid', bids[1]: 'won', bids[2]: 'leading'})
        self.assert_ledger(2000)

    @patch('yonder.names.BIDDING_OPEN', True)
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
        self.assert_assets(winner, 200, frozen=800, escrow=800, giftable=30)
        self.assertIsNone(self.call(winner, 'me')['name_lease'])
        self.assertEqual(self.notices(winner)['items'], [])
        # A failed sweep cannot start the winner's income clock at the auction cutoff.
        self.now = day(2)
        self.assert_assets(winner, 200, frozen=800, escrow=800, giftable=30)
        self.assertEqual(self.call(None, 'scan'), 1)
        self.assert_assets(winner, 200)
        self.now = day(25)
        won = self.call(winner, 'me')['name_lease']
        self.reject('insufficient_funds', winner, 'renew-name', dict(lease_id=won['lease_id'], price_g=800))
        self.assertEqual(self.call(winner, 'me')['name_lease'], won)
        self.assert_assets(winner, 200, pending=230)
        self.assert_ledger(3000)


class NameCLI(ClientCase):
    def boot(self):
        self.server_command('init', self.guild, '--grant', '1000', '--rare-name', '星')
        # Produce historical receipts in the source process only. Restarts use stock policy.
        self.start_process('-c', 'from yonder import names, server; names.BIDDING_OPEN=True; server.main()',
                           'serve', self.guild)

    def test_read_refund_in_another_session(self):
        self.cli('A', 'join', body=(self.guild / 'root.invite').read_bytes())
        invite = self.root / 'b.invite'
        self.cli('A', 'invite', invite)
        self.cli('B', 'join', '', invite)
        auction = self.cli('B', 'rare-names')['items'][0]['auction_id']
        bid = self.cli('B', 'bid-name', auction, '--amount', '4', '--key', 'b')['event_id']
        top = self.cli('A', 'bid-name', auction, '--amount', '6', '--key', 'a')['event_id']
        self.assertEqual(self.cli('B', 'me')['unread_name_notices'], 1)
        notice, = self.cli('B', 'name-notices')['items']
        self.assertEqual((notice['bid_id'], notice['resolution_event_id']), (bid, top))
        page = self.cli('B', 'history', '--event-id', notice['resolution_event_id'])
        self.assertNotIn('event_task', page)
        self.assertEqual(page['event_totals'], dict(available_delta_g=4, escrow_delta_g=-4, net_delta_g=0))
        refund, = page['items']
        self.assertEqual((refund['seq'], refund['kind'], refund['reference']), (notice['seq'], 'name_refund', bid))
        self.cli('A', 'read-name-notice', bid, error='not_found')
        receipt = self.cli('B', 'read-name-notice', bid)
        self.stop()
        self.start(self.guild, '--resume-timers')
        self.assertEqual(self.cli('B', 'read-name-notice', bid), receipt)
        self.assertEqual(self.cli('B', 'name-notices')['unread_name_notices'], 0)
        self.check_funds(994, 1000, 6)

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
        self.assert_resume_required(self.guild)
        self.start(self.guild, '--resume-timers')
        self.assertEqual(self.cli('A', *args), bid)
        self.cli('A', *args[:-1], 'new', error='bidding_closed')
        self.assertEqual(self.cli('A', 'me')['leading_bid']['amount_g'], 10)
