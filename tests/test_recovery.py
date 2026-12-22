"""Move a single online backup to an empty directory and reconcile both startup sweeps."""

from functools import partial
import shutil
import subprocess
import sys

from tests.client import SerialClientCase
from yonder import server, store
from yonder.genesis import initialize
from yonder.store import DB_NAME


def source_time():
    return '2020-01-01T00:00:00.000+00:00'


def serve_source():
    # Only the original test process runs in the past. The backup, inspection
    # and replacement service use the normal CLI and the real UTC clock.
    server.Guard = lambda floor: source_time
    server.execute = partial(server.execute, clock=source_time)
    server.expire_due = partial(server.expire_due, clock=source_time)
    server.main()


class RecoveryCase(SerialClientCase):
    def boot(self):
        initialize(self.guild, 1000, clock=source_time)
        self.port = '0'  # allow offline key checks before starting a service

    def start_source(self, *options):
        if sys.platform == 'linux':
            return self.fork_server(serve_source, self.guild, *options)
        self.start_process('-c', 'from tests.test_recovery import serve_source; serve_source()',
                           'serve', self.guild, *options)

    def restore(self, backup):
        restored = self.root / 'replacement'
        restored.mkdir(mode=0o700)
        shutil.copy2(backup / DB_NAME, restored / DB_NAME)
        return restored


class NodeRecovery(RecoveryCase):
    def test_wrong_bounty_reference_blocks_inspect_backup_and_startup_sweep(self):
        self.start_source()
        self.cli('A', 'join', '', self.guild / 'root.invite')
        post = self.cli('A', 'post-bounty', 'job', '--criteria', 'text', '--reward', '40', '--key', 'post')
        good = self.root / 'good'
        self.server_command('backup', self.guild, good)
        self.stop()
        restored = self.restore(good)
        self.assertEqual(self.inspect(restored)['bounty_timers']['due_count'], 1)
        with store.connect(restored) as db:
            guard = db.execute("SELECT sql FROM sqlite_master WHERE name='immutable_transfers_UPDATE'").fetchone()[0]
            db.execute('DROP TRIGGER immutable_transfers_UPDATE')
            db.execute("UPDATE transfers SET reference=999999 WHERE kind=12")
            db.execute(guard)
            store.check_database(db)
        before = (restored / DB_NAME).read_bytes()
        target = self.root / 'rejected'
        for args in [('inspect', restored), ('backup', restored, target),
                     ('serve', restored, '--port', '0'), ('serve', restored, '--port', '0', '--resume-timers')]:
            with self.subTest(command=args[0]):
                result = subprocess.run([sys.executable, '-m', 'yonder.server', *args], capture_output=True, timeout=10)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stdout, b'')
                self.assertEqual(result.stderr, b'error: ledger audit failed: receipt mismatch at transfer 2\n')
                self.assertFalse(target.exists())
                self.assertEqual((restored / DB_NAME).read_bytes(), before)
        with store.connect(restored, readonly=True) as db:
            self.assertEqual(store.balance(db, int(post['bounty_id'], 16)), 40)
        # Retry from a new copy of the last good backup, never by editing the failed one.
        restored.rename(self.root / 'quarantine')
        retry = self.restore(good)
        self.server_command('handover', self.guild, retry)
        self.assert_resume_required(retry)
        self.start(retry, '--resume-timers')
        self.stop()
        self.assertEqual(self.inspect(retry)['bounty_timers']['active_count'], 0)
        self.assertEqual(self.inspect(good)['bounty_timers']['due_refund_g'], 40)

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
        extension = save('B', 'extend', attempt, '--add-deposit', '100', '--key', 'extend')
        latest = self.root / 'latest'
        self.server_command('backup', self.guild, latest)
        self.stop()

        # Both copies pass database checks, have the right identity and show
        # one overdue attempt. Only one matches the receipts.
        events = [receipt['event_id'] for receipt in receipts.values()]
        options = ['--credential-id', old, '--credential-id', new, '--invite-id', invite,
                   '--task-id', task, '--attempt-id', attempt]
        for event in events:
            options.extend(['--event-id', event])
        earlier = self.inspect(stale, *options)
        current = self.inspect(latest, *options)
        expected = {e: 'present' if e in earlier_events else 'missing' for e in events}
        self.assertEqual(earlier['event_states'], expected)
        self.assertEqual(earlier['credential_states'], {old: 'active', new: 'missing'})
        self.assertEqual(earlier['invite_states'], {invite: 'unused'})
        self.assertEqual(current['event_states'], dict.fromkeys(events, 'present'))
        self.assertEqual(current['credential_states'], {old: 'revoked', new: 'active'})
        self.assertEqual(current['invite_states'], {invite: 'revoked'})
        for report, receipt, deposit in [(earlier, take, 100), (current, extension, 200)]:
            self.assertEqual(report['issued_g'], 2000)
            self.assertEqual((report['node_id'], report['guild_id']), (a['node_id'], a['guild_id']))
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
        # Even explicit timer consent cannot release overdue escrow from an unverified copy.
        self.assert_serve_refused(stale, b'no active writer authority', '--resume-timers',
                                  '--outage-start', '2020-07-01T00:00:00.000+00:00')
        self.assertEqual(self.inspect(stale)['timers']['due_deposit_g'], 100)
        self.server_command('handover', self.guild, restored)
        self.assert_resume_required(restored)
        check_unsettled(restored)
        self.start(restored, '--resume-timers')
        self.cli('old', 'me', error='unauthorized')
        self.cli('C', 'join', '', lost, error='invalid_invite')
        self.assertEqual(self.cli('A', 'me')['credential_id'], new)
        self.check_results(a, b, task, attempt)

        # Only replay after reconciling the recovered state. A second normal
        # startup must not change the resolution event or any ledger entry.
        records = self.records()
        for (who, args), receipt in receipts.items():
            self.assertEqual(self.cli(who, *args), receipt)
        self.stop()
        after = self.inspect(restored, *options)
        self.assertEqual(after['timers']['active_count'], 0)
        self.assertEqual(after['attempt_states'][attempt]['state'], 'timed_out')
        self.assertEqual(after['task_states'][task]['version'], 1)
        self.assertEqual(after['task_states'][task]['state'], 'cancelled')
        self.start(restored)
        self.assertEqual(self.records(), records)
        check_unsettled(latest)  # the archived copy was never served

    def check_results(self, a, b, task, attempt):
        for who, member in [('A', a), ('B', b)]:
            me = self.cli(who, 'me')
            for key in ('node_id', 'guild_id', 'member_id'):
                self.assertEqual(me[key], member[key])
            wallet = self.cli(who, 'wallet')
            self.assertEqual((wallet['available_g'], wallet['escrow_g']), (1000, 0))
            self.assertEqual(self.cli(who, 'ubi')['owned_g'], 1000)
        job, = self.cli('A', 'outcomes')['items']
        self.assertEqual((job['task_id'], job['version'], job['state'], job['publisher_refund_g']),
                         (task, 1, 'cancelled', 500))
        work, = self.cli('B', 'attempts')['items']
        self.assertEqual((work['attempt_id'], work['state'], work['forfeit_g']), (attempt, 'timed_out', 0))
        timeout = work['closing_event_id']

        def transfers(who, event):
            rows = self.cli(who, 'history', '--event-id', event)['items']
            return [(r['kind'], r['amount_g'], r['reference']) for r in rows]

        self.assertEqual(transfers('A', timeout), [('return', 500, task)])
        self.assertEqual(transfers('B', timeout), [('return', 200, attempt)])


class EncryptedRecovery(RecoveryCase):
    def test_fingerprint_never_selects_plaintext(self):
        self.assert_serve_refused(self.guild, b'--rpc-fingerprint requires --rpc-home',
                                  '--rpc-fingerprint', '0' * 64, code=2)

    def remote(self, *args, **kwargs):
        return self.cli('A', '--url', f'http://127.0.0.1:{self.port}', *args, **kwargs)

    def test_restore_node_key_before_bounty_refund(self):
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
        args = ('post-bounty', 'job', '--criteria', 'text', '--reward', '70', '--key', 'post')
        receipt = self.remote(*args)
        snapshot = self.root / 'snapshot'
        self.server_command('backup', self.guild, snapshot)
        self.stop()
        self.assertEqual(list(snapshot.iterdir()), [snapshot / DB_NAME])
        restored = self.restore(snapshot)
        before = self.inspect(restored)
        self.assertEqual(before['bounty_timers']['due_refund_g'], 70)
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
        self.server_command('handover', self.guild, restored)
        self.assert_resume_required(restored, *options)
        after = self.inspect(restored)
        self.assertEqual(after, before | {'as_of': after['as_of']})

        self.start(restored, *options, '--resume-timers')
        self.cli('A', 'me', error='client_error')
        me = self.remote('me')
        for key in ('node_id', 'guild_id', 'member_id'):
            self.assertEqual(me[key], member[key])
        history = self.remote('history')
        refund, = [t for t in history['items'] if t['kind'] == 'bounty_refund']
        self.assertEqual((refund['amount_g'], refund['reference']), (70, receipt['bounty_id']))
        self.assertEqual(self.remote(*args), receipt)
        self.assertEqual(self.remote('history'), history)
        wallet = self.remote('wallet')
        self.assertEqual((wallet['available_g'], wallet['escrow_g']), (1000, 0))
