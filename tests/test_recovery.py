"""Move a single online backup to an empty directory and reconcile both startup sweeps."""

from functools import partial
import shutil
import subprocess
import sys

from tests.client import ClientCase
from yonder import names, server, store
from yonder.store import DB_NAME, initialize


def source_time():
    return '2020-01-01T00:00:00.000000+00:00'


def serve_source():
    # Only the original test process runs in the past. The backup, inspection
    # and replacement service use the normal CLI and the real UTC clock.
    names.BIDDING_OPEN = True  # source fixture predates D23
    server.Guard = lambda floor: source_time
    server.execute = partial(server.execute, clock=source_time)
    server.expire_due = partial(server.expire_due, clock=source_time)
    server.main()


class RecoveryCase(ClientCase):
    def boot(self):
        initialize(self.guild, 1000, clock=source_time, rare_names=['星'])
        self.port = '0'  # allow offline key checks before starting a service

    def start_source(self, *options):
        self.start_process('-c', 'from tests.test_recovery import serve_source; serve_source()',
                           'serve', self.guild, *options)

    def restore(self, backup):
        restored = self.root / 'replacement'
        restored.mkdir(mode=0o700)
        shutil.copy2(backup / DB_NAME, restored / DB_NAME)
        return restored


class NodeRecovery(RecoveryCase):
    def test_wrong_bid_reference_blocks_inspect_backup_and_startup_sweep(self):
        self.start_source()
        self.cli('A', 'join', '', self.guild / 'root.invite')
        auction = self.cli('A', 'rare-names')['items'][0]['auction_id']
        bid = self.cli('A', 'bid-name', auction, '--amount', '40', '--key', 'bid')['event_id']
        good = self.root / 'good'
        self.server_command('backup', self.guild, good)
        self.stop()
        restored = self.restore(good)
        self.assertEqual(self.inspect(restored)['auctions']['due_count'], 1)
        with store.connect(restored) as db:
            guard = db.execute("SELECT sql FROM sqlite_master WHERE name='immutable_transfers_UPDATE'").fetchone()[0]
            db.execute('DROP TRIGGER immutable_transfers_UPDATE')
            db.execute("UPDATE transfers SET reference='private-marker' WHERE kind='name_bid'")
            db.execute(guard)
            store.check_database(db)
        before = (restored / DB_NAME).read_bytes()
        target = self.root / 'rejected'
        for args in [('inspect', restored, '--bid-id', bid), ('backup', restored, target),
                     ('serve', restored, '--port', '0'), ('serve', restored, '--port', '0', '--resume-timers')]:
            with self.subTest(command=args[0]):
                result = subprocess.run([sys.executable, '-m', 'yonder.server', *args], capture_output=True, timeout=10)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stdout, b'')
                self.assertEqual(result.stderr, b'error: ledger audit failed: receipt mismatch at transfer 2\n')
                self.assertFalse(target.exists())
                self.assertEqual((restored / DB_NAME).read_bytes(), before)
        with store.connect(restored, readonly=True) as db:
            self.assertEqual(db.execute('SELECT bid_id FROM name_bids').fetchone()[0], bid)
            self.assertEqual(store.balance(db, 'bid:' + bid), 40)
        # Retry from a new copy of the last good backup, never by editing the failed one.
        restored.rename(self.root / 'quarantine')
        retry = self.restore(good)
        self.assert_resume_required(retry)
        self.start(retry, '--resume-timers')
        self.stop()
        self.assertEqual(self.inspect(retry, '--bid-id', bid)['bid_states'], {bid: 'won'})
        self.assertEqual(self.inspect(good, '--bid-id', bid)['bid_states'], {bid: 'pending_award'})

    def test_select_snapshot_resume_and_replay(self):
        self.start_source()
        a = self.cli('A', 'join', '', self.guild / 'root.invite')
        invitation = self.root / 'b.invite'
        self.cli('A', 'invite', invitation)
        b = self.cli('B', 'join', '', invitation)
        lost = self.root / 'lost.invite'
        invite = self.cli('A', 'invite', lost)['invite_id']
        old = self.cli('A', 'me')['credential_id']
        shutil.copytree(self.root / 'A', self.root / 'old')

        # Retain successful receipts outside the node, with their exact retry arguments.
        receipts = {}

        def save(who, *args):
            receipt = self.cli(who, *args)
            receipts[who, args] = receipt
            return receipt

        auction = self.cli('A', 'rare-names')['items'][0]['auction_id']
        low = save('A', 'bid-name', auction, '--amount', '40', '--key', 'first')['event_id']
        terms = ('--duration-seconds', '60', '--extension-seconds', '30')
        task = save('A', 'post', 'job', '--criteria', 'text', '--reward', '500', '--deposit', '100',
                    *terms, '--key', 'post')['task_id']
        take = save('B', 'take', task, '--version', '1', *terms, '--key', 'take')
        attempt = take['attempt_id']
        stale = self.root / 'earlier'
        self.server_command('backup', self.guild, stale)
        earlier_events = {receipt['event_id'] for receipt in receipts.values()}

        new = save('A', 'rotate', '--credential-id', old)['credential_id']
        save('A', 'revoke-invite', invite)
        top = save('B', 'bid-name', auction, '--amount', '70', '--key', 'top')
        high = top['event_id']
        extension = save('B', 'extend', attempt, '--add-deposit', '100', '--key', 'extend')
        latest = self.root / 'latest'
        self.server_command('backup', self.guild, latest)
        self.stop()

        # Both copies pass database checks, have the right identity and show
        # one overdue attempt and one overdue auction. Only one matches the receipts.
        events = [receipt['event_id'] for receipt in receipts.values()]
        options = ['--credential-id', old, '--credential-id', new, '--invite-id', invite,
                   '--bid-id', low, '--bid-id', high, '--task-id', task, '--attempt-id', attempt]
        for event in events:
            options.extend(['--event-id', event])
        earlier = self.inspect(stale, *options)
        current = self.inspect(latest, *options)
        expected = {e: 'present' if e in earlier_events else 'missing' for e in events}
        self.assertEqual(earlier['event_states'], expected)
        self.assertEqual(earlier['credential_states'], {old: 'active', new: 'missing'})
        self.assertEqual(earlier['invite_states'], {invite: 'unused'})
        self.assertEqual(earlier['bid_states'], {low: 'pending_award', high: 'missing'})
        self.assertEqual(current['event_states'], dict.fromkeys(events, 'present'))
        self.assertEqual(current['credential_states'], {old: 'revoked', new: 'active'})
        self.assertEqual(current['invite_states'], {invite: 'revoked'})
        self.assertEqual(current['bid_states'], {low: 'outbid', high: 'pending_award'})
        for report, receipt, bid, deposit in [(earlier, take, 40, 100), (current, extension, 70, 200)]:
            self.assertEqual(report['issued_g'], 2000)
            self.assertEqual((report['node_id'], report['guild_id']), (a['node_id'], a['guild_id']))
            self.assertEqual(report['auctions'], dict(active_count=1, due_count=1, escrow_g=bid,
                                                      earliest_close_at=top['closes_at']))
            self.assertEqual(report['timers'], dict(active_count=1, due_count=1, active_deposit_g=deposit,
                                                    due_deposit_g=deposit,
                                                    earliest_deadline_at=receipt['deadline_at']))
            work = report['attempt_states'][attempt]
            self.assertEqual((work['state'], work['deadline_at'], work['total_deposit_g']),
                             ('pending_timeout', receipt['deadline_at'], deposit))
            job = report['task_states'][task]
            self.assertEqual((job['state'], job['version'], job['attempt_id']), ('pending_timeout', 1, attempt))

        # Transfer only the published database, never the source WAL, invites or client files.
        restored = self.restore(latest)

        def check_unsettled(directory):
            before = self.inspect(directory, *options)
            self.assertEqual(before, current | {'as_of': before['as_of']})

        check_unsettled(restored)
        self.assert_resume_required(restored)
        check_unsettled(restored)
        self.start(restored, '--resume-timers')
        self.cli('old', 'me', error='unauthorized')
        self.cli('C', 'join', '', lost, error='invalid_invite')
        self.assertEqual(self.cli('A', 'me')['credential_id'], new)
        self.check_results(a, b, task, attempt, low, high)

        # Only replay after reconciling the recovered state. A second normal
        # startup must not change either resolution event or any ledger entry.
        records = self.records()
        for (who, args), receipt in receipts.items():
            self.assertEqual(self.cli(who, *args), receipt)
        self.stop()
        after = self.inspect(restored, *options)
        self.assertEqual((after['timers']['active_count'], after['auctions']['active_count']), (0, 0))
        self.assertEqual(after['bid_states'], {low: 'outbid', high: 'won'})
        self.assertEqual(after['attempt_states'][attempt]['state'], 'timed_out')
        self.assertEqual(after['task_states'][task]['version'], 1)
        self.assertEqual(after['task_states'][task]['state'], 'cancelled')
        self.start(restored)
        self.assertEqual(self.records(), records)
        check_unsettled(latest)  # the archived copy was never served

    def check_results(self, a, b, task, attempt, low, high):
        for who, member, available, escrow, owned in [('A', a, 1000, 0, 1000), ('B', b, 930, 0, 930)]:
            me = self.cli(who, 'me')
            for key in ('node_id', 'guild_id', 'member_id'):
                self.assertEqual(me[key], member[key])
            wallet = self.cli(who, 'wallet')
            self.assertEqual((wallet['available_g'], wallet['escrow_g']), (available, escrow))
            self.assertEqual(self.cli(who, 'ubi')['owned_g'], owned)
        job, = self.cli('A', 'outcomes')['items']
        self.assertEqual((job['task_id'], job['version'], job['state'], job['publisher_refund_g']),
                         (task, 1, 'cancelled', 500))
        work, = self.cli('B', 'attempts')['items']
        self.assertEqual((work['attempt_id'], work['state'], work['forfeit_g']), (attempt, 'timed_out', 0))
        timeout = work['closing_event_id']
        refund, = self.cli('A', 'name-notices')['items']
        notices = self.cli('B', 'name-notices')
        won, = notices['items']
        self.assertEqual((refund['bid_id'], refund['kind'], refund['resolution_event_id']), (low, 'outbid', high))
        award = won['resolution_event_id']
        self.assertEqual((won['bid_id'], won['kind'], won['amount_g']), (high, 'won', 70))
        self.assertEqual((notices['name'], notices['name_lease']['lease_id']), ('星', award))

        def transfers(who, event):
            rows = self.cli(who, 'history', '--event-id', event)['items']
            return [(r['kind'], r['amount_g'], r['reference']) for r in rows]

        self.assertEqual(transfers('A', timeout), [('return', 500, 'reward:' + task)])
        self.assertEqual(transfers('B', timeout), [('return', 200, attempt)])
        self.assertEqual(transfers('A', high), [('name_refund', 40, low)])
        self.assertEqual(transfers('B', high), [('name_bid', 70, high)])
        self.assertEqual(transfers('A', award), [])
        self.assertEqual(transfers('B', award), [('name_rent', 70, award)])


class EncryptedRecovery(RecoveryCase):
    def test_fingerprint_never_selects_plaintext(self):
        self.assert_serve_refused(self.guild, b'--rpc-fingerprint requires --rpc-home',
                                  '--rpc-fingerprint', '0' * 64, code=2)

    def remote(self, *args, **kwargs):
        return self.cli('A', '--url', f'http://127.0.0.1:{self.port}', *args, **kwargs)

    def test_restore_node_key_before_auction_settlement(self):
        pin = self.root / 'A' / 'node.pub'
        pin.parent.mkdir(mode=0o700)
        fp = self.cli('node', 'node-keygen', pin)['fingerprint']
        verify = ('verify-key', pin, '--fingerprint', fp)
        self.cli('A', *verify)
        node = self.root / 'node'
        vault = self.root / 'key-backup'
        vault.mkdir(mode=0o700)
        shutil.copy2(node / 'mlkem768.key', vault)
        self.start_source('--rpc-home', node, '--rpc-fingerprint', fp)
        member = self.remote('join', '', self.guild / 'root.invite')
        auction = self.remote('rare-names')['items'][0]['auction_id']
        args = ('bid-name', auction, '--amount', '70', '--key', 'bid')
        receipt = self.remote(*args)
        bid = receipt['event_id']
        snapshot = self.root / 'snapshot'
        self.server_command('backup', self.guild, snapshot)
        self.stop()
        self.assertEqual(list(snapshot.iterdir()), [snapshot / DB_NAME])
        restored = self.restore(snapshot)
        before = self.inspect(restored, '--bid-id', bid)
        self.assertEqual(before['bid_states'], {bid: 'pending_award'})
        self.assertEqual(before['auctions']['escrow_g'], 70)
        for key in ('node_id', 'guild_id'):
            self.assertEqual(before[key], member[key])

        # A valid key from another directory must not trigger a sweep, even with consent to resume.
        self.cli('wrong', 'node-keygen', self.root / 'wrong.pub')
        self.cli('wrong', *verify, '--private', error='crypto_error')
        self.assert_serve_refused(restored, b'fingerprint mismatch', '--resume-timers',
                                  '--rpc-home', self.root / 'wrong', '--rpc-fingerprint', fp)
        home = self.root / 'restored-node'
        home.mkdir(mode=0o700)
        shutil.copy2(vault / 'mlkem768.key', home)
        self.assertTrue(self.cli(home.name, *verify, '--private')['private_checked'])
        options = ('--rpc-home', home, '--rpc-fingerprint', fp)
        self.assert_serve_refused(restored, b'fingerprint mismatch', '--resume-timers',
                                  '--rpc-home', home, '--rpc-fingerprint', '')
        self.assert_resume_required(restored, *options)
        after = self.inspect(restored, '--bid-id', bid)
        self.assertEqual(after, before | {'as_of': after['as_of']})

        self.start(restored, *options, '--resume-timers')
        self.cli('A', 'me', error='client_error')
        me = self.remote('me')
        for key in ('node_id', 'guild_id', 'member_id'):
            self.assertEqual(me[key], member[key])
        self.assertEqual(me['name'], '星')
        history = self.remote('history')
        rent, = [t for t in history['items'] if t['kind'] == 'name_rent']
        self.assertEqual((rent['amount_g'], rent['reference']), (70, me['name_lease']['lease_id']))
        self.assertEqual(self.remote(*args), receipt)
        self.remote(*args[:-1], 'new', error='bidding_closed')
        self.assertEqual(self.remote('history'), history)
        wallet = self.remote('wallet')
        self.assertEqual((wallet['available_g'], wallet['escrow_g']), (930, 0))
