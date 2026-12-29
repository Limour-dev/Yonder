"""Address book invariants in an isolated user home, without a running guild."""
from concurrent.futures import ProcessPoolExecutor
from contextlib import chdir, closing
import multiprocessing
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from skills.yonder.scripts.client import addresses as a
from skills.yonder.scripts.client import brief, cli_objects, encounter
from skills.yonder.scripts.client.__main__ import run
from skills.yonder.scripts.client.client_paths import MemberPaths


USER = a.Address(1, 2, 'U', 3)


def register(i):
    return a.AddressBook().intern([USER, a.Address(1, 2, 'M', i + 1)])[USER]


class Addresses(unittest.TestCase):
    def setUp(self):
        home = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, HOME=home))
        self.path = a.address_directory() / a.BOOK
        self.book = a.AddressBook()

    def test_first_encounter_keeps_old_codes_and_clause_kind(self):
        with patch.object(a, 'SCHEMA', a.SCHEMA.replace(a.KINDS, a.KINDS.removesuffix('Y'))):
            clause = USER._replace(kind='H')
            old = self.book.intern([clause])[clause]
        turn = USER._replace(kind='Y')
        new = self.book.intern([turn])[turn]
        self.assertEqual(self.book.lookup([old, new]), {old: clause, new: turn})

    def test_new_kinds_preserve_existing_numbers_and_guards(self):
        with patch.object(a, 'SCHEMA', a.SCHEMA.replace(a.KINDS, a.KINDS.replace('KA', ''))):
            old = self.book.intern([USER])[USER]
        relation = USER._replace(kind='K')
        code = self.book.intern([relation])[relation]
        self.assertEqual(self.book.lookup([old, code]), {old: USER, code: relation})
        with self.book.database() as db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute('DELETE FROM refs')

    def test_only_displayed_objects_guide_the_same_member(self):
        home = Path.home() / 'member'
        budget, offer = '0000000000000004', '0000000000000005'
        reply = dict(budget_id=budget, offer_id=offer)
        refs = brief.References((1, 2)).shorten(reply)
        callbacks = []
        encounter.observe(home, b'alice', 'fund', reply, callbacks, 'scene')
        self.assertFalse(home.exists())
        for commit in callbacks:
            commit()

        requests = []

        def fetch(member, command, data, key):
            if command == 'space-offers':
                requests.append((command, data))
                return 200, dict(items=[dict(offer_id=offer)])
            requests.append((command, data['budget_id']))
            return 200, {}

        def read(scope, field):
            visits = Mock()
            visit = visits.at.return_value
            visit.paths.home, visit.scope, visit.send = home, scope, fetch
            visit.expected = None
            return cli_objects.original(visits, refs[field], encounter.Output())[0]

        self.assertEqual(read(b'bob', 'budget_id'), 400)
        self.assertEqual(read(b'bob', 'offer_id'), 400)
        self.assertEqual(read(b'alice', 'offer_id'), 200)
        self.assertEqual(read(b'alice', 'budget_id'), 200)
        self.assertEqual(requests, [('space-offers', {}), ('budget', budget)])

    def test_parallel_first_registration_and_read_only_hits(self):
        with ProcessPoolExecutor(4, mp_context=multiprocessing.get_context('spawn')) as pool:
            self.assertEqual(set(pool.map(register, range(10))), {'⟬U1⟭'})
        with closing(sqlite3.connect(self.path)) as db:
            def version():
                return db.execute('PRAGMA data_version').fetchone()
            before = version()
            self.assertEqual(self.book.intern([USER] * 200), {USER: '⟬U1⟭'})
            self.assertEqual(self.book.lookup(['⟬U1⟭']), {'⟬U1⟭': USER})
            self.assertEqual(version(), before)
        self.assertEqual(register(10), '⟬U1⟭')
        self.assertEqual(self.book.lookup(['⟬M12⟭'])['⟬M12⟭'].object_id, 11)

    def test_offline_scope_and_syntax(self):
        targets = [USER, USER._replace(node=4), USER._replace(guild=5), USER._replace(kind='R')]
        codes = self.book.intern(targets)
        self.assertEqual(list(codes.values()), ['⟬U1⟭', '⟬U2⟭', '⟬U3⟭', '⟬R4⟭'])
        with chdir(Path.home()), patch.object(MemberPaths, 'select', side_effect=AssertionError):
            status, reply = run(dict(action='resolve', port=None, object_ids=['⟬R4⟭', '⟬U1⟭', '⟬R4⟭']))
            self.assertEqual(status, 200)
            self.assertEqual(reply['refs'], [targets[-1].stable, USER.stable, targets[-1].stable])
        for code in ('@U1', '⟬U_1234⟭', '⟬R1⟭', '⟬U0⟭', '⟬U01⟭', '⟬U-1⟭', '⟬U１⟭', '⟬u1⟭', '⟬U5⟭',
                     f'⟬U{2**63}⟭', '⟬U' + '9'*5000 + '⟭'):
            with self.assertRaises(a.UnknownReference):
                self.book.lookup([code])

    def test_guild_and_member_share_immutable_numbers(self):
        self.book.intern([USER])
        guild = a.Address(1, 2, 'G', 2)
        self.assertEqual(self.book.intern([guild])[guild], '⟬G2⟭')
        self.assertEqual(self.book.lookup(['⟬U1⟭', '⟬G2⟭']), {'⟬U1⟭': USER, '⟬G2⟭': guild})
        with closing(sqlite3.connect(self.path)) as db:
            for sql in ('DELETE FROM refs', 'UPDATE refs SET number=99'):
                with self.assertRaisesRegex(sqlite3.IntegrityError, 'immutable'):
                    db.execute(sql)

    def test_unpaired_missing_corrupt_or_rolled_back_storage(self):
        self.book.intern([USER])
        old = self.path.read_bytes()
        self.book.intern([USER._replace(guild=4)])
        owner = self.path.with_name(a.OWNER)
        for path, damaged in ((self.path, old), (self.path, b'bad'), (owner, None), (self.path, None)):
            original = path.read_bytes()
            if damaged is None:
                path.unlink()
            else:
                path.write_bytes(damaged)
            with self.assertRaises(a.BookUnavailable):
                self.book.intern([USER._replace(guild=6)])
            with self.assertRaises(a.BookUnavailable):
                self.book.lookup(['⟬U1⟭'])
            if damaged is None:
                self.assertFalse(path.exists())
            path.write_bytes(original)
            path.chmod(0o600)
        self.assertEqual(self.book.lookup(['⟬U1⟭']), {'⟬U1⟭': USER})
