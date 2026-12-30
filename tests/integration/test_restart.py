"""A restart must check the ledger and the node key before processing overdue funds."""

import shutil
import sys

from tests.client import SerialClientCase
from yonder import server, store
from yonder.genesis import initialize


def source_time():
    return '2020-01-01T00:00:00.000+00:00'


def serve_source():
    # Start in the past so the reservation is due when restarting with the real UTC clock.
    from yonder import outages
    from yonder.common import epoch_ms
    from time import monotonic_ns
    start = monotonic_ns()
    store.time_ns = lambda: epoch_ms(source_time()) * 1_000_000 + monotonic_ns() - start
    outages.monotonic = lambda: 0
    server.main()


class Restart(SerialClientCase):
    def boot(self):
        initialize(self.guild, clock=source_time, daily_g=86_400_000_000, unclaimed_cap_g=1000)
        self.port = '0'

    def start_source(self, *options):
        if sys.platform == 'linux':
            return self.fork_server(serve_source, self.guild, *options)
        self.start_process('-c', 'from tests.integration.test_restart import serve_source; serve_source()',
                           'serve', self.guild, *options)

    def test_letter_upgrade_preserves_the_old_guild_or_rolls_back(self):
        from contextlib import closing
        import sqlite3
        from unittest.mock import patch
        from tools import letter_custody

        self.start_source()
        self.cli('A', 'join', 'Alice', self.guild / 'root.invite')
        self.cli('A', 'claim-ubi', '--amount', '1000')
        self.cli('A', *self.prepare_review(lambda *args: self.cli('A', *args), 10))
        sent = self.cli('A', 'dm', self.cli('B', 'me')['member_id'], body=b'unchanged')
        held = self.cli('A', 'objects')['items']
        self.stop()
        with store.connect(self.guild) as db:
            db.execute('ALTER TABLE objects DROP COLUMN message_id')
            db.execute('PRAGMA user_version=127')
            before = list(db.iterdump())
        with patch.object(letter_custody.inspection, 'check_snapshot', side_effect=ValueError('stop')):
            with self.assertRaisesRegex(ValueError, 'stop'):
                letter_custody.convert(self.guild)
        with closing(sqlite3.connect(self.guild / store.DB_NAME)) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 127)
            self.assertEqual(list(db.iterdump()), before)
        letter_custody.convert(self.guild)
        self.start(self.guild, '--resume-timers', '--outage-start', '2020-01-01T00:05:00.000+00:00')
        self.assertEqual(self.cli('A', 'objects')['items'], held)
        self.assertEqual(self.cli('B', 'message', sent['message_id'])['body'], 'unchanged')
        self.cli('A', 'dm', self.cli('B', 'me')['member_id'], '--object', held[0]['object_id'], body=b'after')

    def test_no_automatic_reinterpretation_of_old_guild_rights(self):
        from tools.enclose_questions import convert
        self.start_source()
        self.cli('A', 'join', 'Alice', self.guild / 'root.invite')
        self.cli('A', 'claim-ubi', '--amount', '1000')
        self.cli('A', *self.prepare_review(lambda *args: self.cli('A', *args), 10))
        self.stop()
        with store.connect(self.guild) as db:
            before = list(db.iterdump())
            db.execute('PRAGMA user_version=126')
        with self.assertRaisesRegex(ValueError, 'unsupported schema'):
            with store.connect(self.guild):
                self.fail('opened obsolete rules')
        with self.assertRaises(ValueError):
            convert(self.guild)
        import sqlite3
        from contextlib import closing
        with closing(sqlite3.connect(self.guild / store.DB_NAME)) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 126)
            self.assertEqual(list(db.iterdump()), before)

    def test_single_writer(self):
        self.start_source()
        self.assert_serve_refused(self.guild, b'writer already running')
        self.assertEqual(self.http('/healthz')[::2], (200, b'{"settlement":"ok"}'))
        self.stop()
        clone = self.root / 'clone'
        shutil.copytree(self.guild, clone)
        self.assert_serve_refused(clone, b'no active writer authority')

    def prepare_review(self, client, amount):
        invite = self.root / 'B.invite'
        client('invite', invite)
        options = ['--url', f'http://127.0.0.1:{self.port}'] if (self.root / 'B/node.pub').exists() else []
        recipient = self.cli('B', *options, 'join', 'B', invite)['member_id']
        work = self.cli('B', 'make-promise', 'Prepare map')['promise_id']
        return ('back-promise', work, recipient, 'Check map', '--reviewer', client('me')['member_id'],
                '--amount', str(amount), '--duration-seconds', '3600', '--retry', 'post')

    def test_same_delivery_and_two_sided_receipt_after_restart(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from . import field_capture, fieldtrial

        self.start_source()
        ids, files = {}, []
        for who in 'ABC':
            path = self.guild / 'root.invite' if who == 'A' else self.root / who.lower()
            if who != 'A':
                self.cli('A', 'invite', path)
            ids[who] = self.cli(who, 'join', who, path)['member_id']
            if who == 'A':
                self.cli('A', 'claim-ubi', '--amount', '1000')
        work = self.cli('B', 'make-promise', 'Compare maps')['promise_id']
        ref = self.cli('A', 'back-promise', work, ids['B'], 'Check landmarks', '--reviewer', ids['C'],
                       '--amount', '15', '--duration-seconds', '3600')['promise_id']

        def capture(phase):
            who = field_capture.ROLES[phase]
            me = self.cli(who, 'me')
            def read(action, **args):
                target = args.get('promise_id')
                return self.cli(who, action, target) if target else self.cli(who, action, '--event-id', args['event_id'])
            report = self.root / (phase + '.json')
            args = SimpleNamespace(command='capture', key=self.root / who / 'member.key', phase=phase, pledge=ref,
                                   output=report, url=None, owner=me['guild_id'] + ':' + ids[who])
            with patch.object(field_capture, 'reader', return_value=(me, read)):
                field_capture.run_collector(None, args)
            files.append(report)

        capture('reserved')
        delivery = self.cli('B', 'fulfil-promise', work, body=b'Landmarks')['event_id']
        capture('delivered')
        self.stop()
        self.start(self.guild, '--resume-timers', '--outage-start', '2020-01-01T00:05:00.000+00:00')
        capture('review')
        self.cli('C', 'confirm-delivery', delivery, ref)
        capture('payer')
        capture('recipient')
        self.stop()
        with store.connect(self.guild, readonly=True) as db:
            db.execute('BEGIN')
            self.assertTrue(fieldtrial.verify(db, files))

    def test_wrong_promise_reference_blocks_inspection_and_startup_sweep(self):
        self.start_source()
        self.cli('A', 'join', '', self.guild / 'root.invite')
        self.cli('A', 'claim-ubi', '--amount', '1000')
        post = self.cli('A', *self.prepare_review(lambda *args: self.cli('A', *args), 40))
        self.stop()
        self.assertEqual(self.inspect(self.guild)['timers']['due_count'], 1)
        with store.connect(self.guild) as db:
            guard = db.execute("SELECT sql FROM sqlite_master WHERE name='immutable_transfers_UPDATE'").fetchone()[0]
            db.execute('DROP TRIGGER immutable_transfers_UPDATE')
            db.execute('UPDATE transfers SET reference=999999 WHERE kind=17')
            db.execute(guard)
            store.check_database(db)
        path = self.guild / store.DB_NAME
        before = path.read_bytes()
        for args in [('inspect', self.guild), ('serve', self.guild, '--port', '0', '--resume-timers')]:
            with self.subTest(command=args[0]):
                result = self.refused_command(*args)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stdout, b'')
                self.assertEqual(result.stderr, b'error: ledger audit failed: receipt mismatch at transfer 4\n')
                self.assertEqual(path.read_bytes(), before)
        with store.connect(self.guild, readonly=True) as db:
            self.assertEqual(store.balance(db, int(post['promise_id'], 16)), 40)

    def test_fingerprint_never_selects_plaintext(self):
        self.assert_serve_refused(self.guild, b'--rpc-fingerprint requires --rpc-home',
                                  '--rpc-fingerprint', '0' * 64, code=2)

    def remote(self, *args, **kwargs):
        return self.cli('A', '--url', f'http://127.0.0.1:{self.port}', *args, **kwargs)

    def test_verify_node_key_before_promise_refund(self):
        pin = self.root / 'A' / 'node.pub'
        pin.parent.mkdir(mode=0o700)
        fp = self.cli('node', 'node-keygen', pin)['fingerprint']
        verify = ('verify-key', pin, '--fingerprint', fp)
        self.cli('A', *verify)
        node = self.root / 'node'
        options = ('--rpc-home', node, '--rpc-fingerprint', fp)
        self.start_source(*options)
        member = self.remote('join', '', self.guild / 'root.invite')
        self.remote('claim-ubi', '--amount', '1000')
        (self.root / 'B').mkdir(mode=0o700)
        shutil.copy2(pin, self.root / 'B' / 'node.pub')
        args = self.prepare_review(self.remote, 70)
        receipt = self.remote(*args)
        self.stop()
        before = self.inspect(self.guild)
        self.assertEqual(before['timers']['escrow_g'], 70)
        self.cli('wrong', 'node-keygen', self.root / 'wrong.pub')
        self.cli('wrong', *verify, '--private', error='crypto_error')
        self.assert_serve_refused(self.guild, b'fingerprint mismatch', '--resume-timers',
                                  '--rpc-home', self.root / 'wrong', '--rpc-fingerprint', fp)
        self.assertTrue(self.cli('node', *verify, '--private')['private_checked'])
        self.assert_serve_refused(self.guild, b'fingerprint mismatch', '--resume-timers',
                                  '--rpc-home', node, '--rpc-fingerprint', '')
        self.assert_resume_required(self.guild, *options)
        after = self.inspect(self.guild)
        self.assertEqual(after, before | {'as_of': after['as_of']})

        self.start(self.guild, *options, '--resume-timers')
        self.cli('A', 'me', error='client_error')
        me = self.remote('me')
        for key in ('node_id', 'guild_id', 'member_id'):
            self.assertEqual(me[key], member[key])
        history = self.remote('history')
        refund, = [t for t in history['items'] if t['kind'] == 'release']
        self.assertEqual((refund['amount_g'], refund['reference']), (70, receipt['promise_id']))
        self.assertEqual(self.remote(*args), receipt)
        self.assertEqual(self.remote('history'), history)
        wallet = self.remote('wallet')
        self.assertEqual((wallet['available_g'], wallet['escrow_g']), (997, 0))
