"""Isolated service fixtures, with a per-test clock and SQLite directory."""

import concurrent.futures
from contextlib import contextmanager
from pathlib import Path
import secrets
import shutil
import tempfile
import threading
import unittest

from yonder.common import DAY_MS, digest, epoch_ms
from yonder.secret_files import invite_code
from yonder.service import invoke
from yonder import audit, ownership
from yonder.genesis import initialize
from yonder.store import Problem, connect
from yonder.transitions import expire_due

NOW = '2030-01-02T03:04:05.000+00:00'


def key_hash():
    """Synthetic signing key fingerprint for direct service calls."""
    return secrets.token_hex(32)


ROOT = Path(tempfile.mkdtemp(prefix='yonder-guild-templates-'))
TEMPLATES = {}


def template(cls):
    """One immutable guild per policy, shared by every class in this process."""
    if cls.invitation is not GuildTest.invitation or cls.populate is not GuildTest.populate:
        return None
    key = (cls.funded, cls.history_days, cls.genesis, cls.personal, cls.now,
           tuple(sorted((k, str(v)) for k, v in cls.policy.items())))
    if key not in TEMPLATES:
        seed = cls()
        seed.path = ROOT / f'{len(TEMPLATES)}' / 'guild'
        seed.path.parent.mkdir(parents=True)
        seed.populate()
        seed.doCleanups()
        TEMPLATES[key] = seed.path, (seed.now, seed.a, seed.b, seed.host, seed.root, seed.alice, seed.seed)
    return TEMPLATES[key]


class GuildTest(unittest.TestCase):
    now = NOW
    funded = False
    policy = {}
    history_days = 100
    genesis = 'square'  # No pre-existing originals or public displays in isolated domain tests.
    personal = 0

    reuse_connections = True

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cached = template(cls)
        if cached:
            cls.template, cls.initial = cached
            return
        seed = cls()
        seed.path = Path(cls.enterClassContext(tempfile.TemporaryDirectory())) / 'guild'
        try:
            seed.populate()
        finally:
            seed.doCleanups()
        cls.template = seed.path
        cls.initial = seed.now, seed.a, seed.b, seed.host, seed.root, seed.alice, seed.seed

    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / 'guild'
        shutil.copytree(self.template, self.path)
        # Writer authority binds the copied directory and database inodes.
        with connect(self.path, readonly=True) as db:
            node, guild = db.execute('SELECT node_id,guild_id FROM world').fetchone()
        db_info = (self.path / 'guild.sqlite3').stat()
        state = f'active {node:016x}:{guild:016x}:{self.path.stat().st_ino}:{db_info.st_dev}:{db_info.st_ino} {secrets.token_hex(16)}'
        (self.path / ownership.STATE).write_text(state, encoding='ascii')
        self.now, self.a, self.b, self.host, self.root, self.alice, self.seed = self.initial
        self.c = key_hash()
    def populate(self):
        policy = self.policy.copy()
        if self.funded:
            self.now = '2029-12-23T03:04:05.000+00:00'
            policy.update(daily_g=100, unclaimed_cap_g=1000)
        start = epoch_ms(self.now)
        if self.personal:
            self.now = start - self.personal * DAY_MS // 10
        initialize(self.path, clock=lambda: self.now, history_days=self.history_days, genesis=self.genesis, **policy)
        self.a, self.b = key_hash(), key_hash()
        with connect(self.path, readonly=True) as db:
            self.host = db.execute('SELECT key_hash FROM credentials').fetchone()[0].hex()
        self.root = (self.path / 'root.invite').read_text(encoding='ascii').strip()
        self.alice = self.call(self.a, 'join', dict(invite=self.root, name='same'))['member_id']
        self.seed = self.call(self.host, 'create-object')['object_id']
        reserve = min(10**15, self.read(self.host, 'wallet')['available_g'] // 2)
        self.call(self.host, 'deposit-g', dict(object_id=self.seed, amount_g=reserve))
        self.call(self.host, 'send', dict(object_id=self.seed, member_id=self.alice), 'seed')
        self.call(self.b, 'join', self.invitation())
        if self.personal:
            self.now = NOW
            self.call(self.a, 'claim-ubi', dict(amount_g=self.personal), 'tools')
            self.call(self.b, 'claim-ubi', dict(amount_g=self.personal), 'tools')
        if self.funded:
            self.now = NOW
            for actor in (self.a, self.b):
                self.call(actor, 'claim-ubi', dict(amount_g=1000), 'initial-claim')

    def cargo(self, *objects, body='', **destination):
        info = self.read(self.a, 'me')
        prefix = f"\0{{O:{info['node_id']}:{info['guild_id']}:"
        if body or len(objects) > 1:
            destination['eternity_g'] = 1
        return dict(destination, body=body + ''.join(prefix + obj + '}' for obj in objects))

    def put(self, actor, item, key=None):
        space = item.get('space_id') or self.read(actor, 'spaces')['items'][-1]['space_id']
        return self.call(actor, 'send', self.cargo(item['object_id'], space_id=space), key or secrets.token_hex(8))

    def fasten(self, actor, item, key='test'):
        self.put(actor, item)
        return self.call(actor, 'fix-object', item, key)
    def circle(self, actor, title, *others):
        owner = self.read(actor, 'me')['member_id']
        return self.call(actor, 'set-inlet', dict(title=title, member_ids=[owner, *others], history_policy='fixed',
                                                  sender_policy='reader', notification_policy='readers'), secrets.token_hex(8))

    @contextmanager
    def checkout(self, readonly=False):
        # Race participants must never share a connection. Serial calls can
        # reuse SQLite's parsed schema, but never a transaction or snapshot.
        if not self.reuse_connections or threading.current_thread() is not threading.main_thread():
            with connect(self.path, readonly=readonly) as db:
                yield db
            return
        if not hasattr(self, '_connections'):
            self._connections = {}
        key = self.path, readonly
        if key not in self._connections:
            self._connections[key] = self.enterContext(connect(self.path, readonly=readonly))
        db = self._connections[key]
        try:
            yield db
        finally:
            db.rollback()

    def call(self, actor, op, data=None, key='test'):
        if op == 'scan':
            return expire_due(self.path, clock=lambda: self.now).processed
        if op == 'send' and data and data.keys() == {'object_id', 'member_id'} and key == 'test':
            key = 'parcel:test'
        return invoke(self.path, actor, op, data or {}, f'{op}:{key}' if key == 'test' else key,
                      clock=lambda: self.now, connection=self.checkout())

    def read(self, actor, action, **data):
        return invoke(self.path, actor, action, data, clock=lambda: self.now, connection=self.checkout(readonly=True))

    def regrant(self, issuer, actor, space_id):
        member = self.read(actor, 'me')['member_id']
        self.call(issuer, 'grant-entry', dict(space_id=space_id, member_id=member), 'regrant:' + member)
    def departure(self, actor, space_id):
        stay = self.read(actor, 'space', space_id=space_id)
        return dict(space_id=space_id, grant_id=stay['grant_id'])

    def invitation(self):
        code = invite_code()
        if self.policy.get('daily_g', 10) > 10**12:
            self.call(self.host, 'invite', dict(invite_hash=digest(code)), secrets.token_hex(8))
            return dict(invite=code)
        token = self.call(self.host, 'create-object', {}, secrets.token_hex(8))['object_id']
        self.call(self.host, 'send', dict(object_id=token, member_id=self.alice), secrets.token_hex(8))
        self.call(self.a, 'invite', dict(invite_hash=digest(code), source_id=self.seed, object_id=token), secrets.token_hex(8))
        return dict(invite=code)

    def limit_activity(self, actor):
        """A real, local, personally funded accusation in this synthetic guild."""
        payer = self.b if actor == self.a else self.a
        if not self.funded:
            self.now = epoch_ms(self.now) + DAY_MS
            self.call(payer, 'claim-ubi', dict(amount_g=2), 'fund-accusation')
        self.call(payer, 'accuse', dict(member_id=self.read(actor, 'me')['member_id'], amount_g=2))
        return self.read(actor, 'accusations')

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
            self.assertEqual(audit.verify(db), supply + self.personal * 2)
