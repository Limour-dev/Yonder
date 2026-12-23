"""A restart must check the ledger and the node key before processing overdue funds."""

from functools import partial
import shutil
import subprocess
import sys

from tests.client import SerialClientCase
from yonder import server, store
from yonder.genesis import initialize


def source_time():
    return '2020-01-01T00:00:00.000+00:00'


def serve_source():
    # Start in the past so the bounty is due when restarting with the real UTC clock.
    server.Guard = lambda floor: source_time
    server.execute = partial(server.execute, clock=source_time)
    server.expire_due = partial(server.expire_due, clock=source_time)
    server.main()


class Restart(SerialClientCase):
    def boot(self):
        initialize(self.guild, 1000, clock=source_time)
        self.port = '0'

    def start_source(self, *options):
        if sys.platform == 'linux':
            return self.fork_server(serve_source, self.guild, *options)
        self.start_process('-c', 'from tests.integration.test_restart import serve_source; serve_source()',
                           'serve', self.guild, *options)

    def test_single_writer(self):
        self.start_source()
        self.assert_serve_refused(self.guild, b'writer already running')
        self.stop()
        clone = self.root / 'clone'
        shutil.copytree(self.guild, clone)
        self.assert_serve_refused(clone, b'no active writer authority')

    def test_wrong_bounty_reference_blocks_inspection_and_startup_sweep(self):
        self.start_source()
        self.cli('A', 'join', '', self.guild / 'root.invite')
        post = self.cli('A', 'post-bounty', 'job', '--criteria', 'text', '--reward', '40', '--retry', 'post')
        self.stop()
        self.assertEqual(self.inspect(self.guild)['bounty_timers']['due_count'], 1)
        with store.connect(self.guild) as db:
            guard = db.execute("SELECT sql FROM sqlite_master WHERE name='immutable_transfers_UPDATE'").fetchone()[0]
            db.execute('DROP TRIGGER immutable_transfers_UPDATE')
            db.execute('UPDATE transfers SET reference=999999 WHERE kind=12')
            db.execute(guard)
            store.check_database(db)
        path = self.guild / store.DB_NAME
        before = path.read_bytes()
        for args in [('inspect', self.guild), ('serve', self.guild, '--port', '0', '--resume-timers')]:
            with self.subTest(command=args[0]):
                result = subprocess.run([sys.executable, '-m', 'yonder.server', *args], capture_output=True, timeout=10)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stdout, b'')
                self.assertEqual(result.stderr, b'error: ledger audit failed: receipt mismatch at transfer 2\n')
                self.assertEqual(path.read_bytes(), before)
        with store.connect(self.guild, readonly=True) as db:
            self.assertEqual(store.balance(db, int(post['bounty_id'], 16)), 40)

    def test_fingerprint_never_selects_plaintext(self):
        self.assert_serve_refused(self.guild, b'--rpc-fingerprint requires --rpc-home',
                                  '--rpc-fingerprint', '0' * 64, code=2)

    def remote(self, *args, **kwargs):
        return self.cli('A', '--url', f'http://127.0.0.1:{self.port}', *args, **kwargs)

    def test_verify_node_key_before_bounty_refund(self):
        pin = self.root / 'A' / 'node.pub'
        pin.parent.mkdir(mode=0o700)
        fp = self.cli('node', 'node-keygen', pin)['fingerprint']
        verify = ('verify-key', pin, '--fingerprint', fp)
        self.cli('A', *verify)
        node = self.root / 'node'
        options = ('--rpc-home', node, '--rpc-fingerprint', fp)
        self.start_source(*options)
        member = self.remote('join', '', self.guild / 'root.invite')
        args = ('post-bounty', 'job', '--criteria', 'text', '--reward', '70', '--retry', 'post')
        receipt = self.remote(*args)
        self.stop()
        before = self.inspect(self.guild)
        self.assertEqual(before['bounty_timers']['due_refund_g'], 70)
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
        refund, = [t for t in history['items'] if t['kind'] == 'bounty_refund']
        self.assertEqual((refund['amount_g'], refund['reference']), (70, receipt['bounty_id']))
        self.assertEqual(self.remote(*args), receipt)
        self.assertEqual(self.remote('history'), history)
        wallet = self.remote('wallet')
        self.assertEqual((wallet['available_g'], wallet['escrow_g']), (1000, 0))
