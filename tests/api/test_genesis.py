"""Whole works, signed ordinary receipts, and the single delivery boundary."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from skills.yonder.scripts.client import ydr
from skills.yonder.scripts.client.performance import Player
from yonder import audit, store
from yonder.common import DAY_MS, epoch_ms
from yonder.genesis import initialize
from yonder.service import invoke
from .guild import NOW, key_hash


class Opening(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.root / 'world'
        self.now = epoch_ms(NOW)
        self.actor = key_hash()

    def call(self, action, data, key=''):
        return invoke(self.path, self.actor, action, data, key, clock=lambda: self.now)

    def join(self):
        path = self.path / 'root.invite'
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        return self.call('join', dict(invite=path.read_text().strip()), 'join')

    def test_replace_source_and_withhold_default(self):
        shelf = self.root / 'works'
        shelf.mkdir()
        (shelf / 'admission.ydr').write_text(ydr.library('admission'))
        work = self.root / 'apart.ydr'
        work.write_text(ydr.library('minimal').replace('门廊', '甲板'))
        with patch.object(ydr, 'SHELF', shelf):
            initialize(self.path, genesis=work, clock=lambda: self.now)
        joined = self.join()
        with store.connect(self.path) as db:
            self.assertEqual(db.execute('SELECT title FROM spaces WHERE title<>\'\'').fetchone()[0], '甲板')
            self.assertFalse(store.public_stream(db))
            self.assertEqual(db.execute('SELECT count(*) FROM custody').fetchone()[0], 2)
            self.assertEqual(db.execute('SELECT issuer=host_u FROM invitations,world').fetchone()[0], 1)
        self.assertEqual(self.call('displays', dict(space_id=joined['space_id']))['items'], [])
        with self.assertRaisesRegex(store.Problem, 'not_found'):
            self.call('send', dict(public=True, body='无入口'), 'test')

    def test_resident_reuses_facility_and_opens_another_library(self):
        initialize(self.path, unclaimed_cap_g=30, parameters={'储备': 6, '厅名': '河岸'}, clock=lambda: self.now)
        joined = self.join()
        self.now += DAY_MS
        self.call('claim-ubi', dict(amount_g=10), 'one')
        origin = tuple(int(joined[k], 16) for k in ('node_id', 'guild_id'))
        def send(member, action, data, key):
            return 200, self.call(action, data, key)
        resident = Player(origin, joined['member_id'], send)
        actions = []
        def consent(plan):
            actions.append(plan.forms[0].operation)
            return ['确认=' + plan.consent] if plan.consent else [], str(len(actions)), {}
        source = '''C 院 = use("courtyard", 厅名="小院");
                    C 设施 = use("facility");
                    C 书屋 = then(院, 设施(名称="雨棚"), 地点="门");
                    C 进入 = then(书屋, enter-space(), 空间="内部");
                    return then(进入, use("shelf"), 地点="内部");'''
        receipt = resident.play(source, '雨棚.ydr', {}, consent)
        self.assertEqual(self.call('wallet', {})['available_g'], 5)
        self.assertEqual(len(self.call('displays', dict(space_id=receipt['space_id']))['items']), 1)
        with store.connect(self.path) as db:
            self.assertEqual([r[0] for r in db.execute('SELECT amount_g FROM transfers WHERE kind=7 ORDER BY seq')],
                             [30, 30, 30, 10, 10])
            self.assertEqual(db.execute('SELECT count(DISTINCT owner_u) FROM inlets').fetchone()[0], 2)
            self.assertEqual(db.execute('SELECT count(*) FROM fastenings').fetchone()[0], 3)
            self.assertEqual(db.execute("SELECT count(*) FROM spaces WHERE title IN ('图书馆','告示栏','小院','雨棚')").fetchone()[0], 4)
            db.execute('BEGIN')
            self.assertEqual(audit.verify(db), 110)

    def test_every_subject_receives_world_access_at_birth(self):
        initialize(self.path, clock=lambda: self.now)
        with store.connect(self.path) as db:
            world, child = db.execute('SELECT host_u,issued_event FROM world,invitations').fetchone()
            self.assertEqual(db.execute('SELECT count(*) FROM custody WHERE holder=?', (child,)).fetchone()[0], 3)
            self.assertIsNotNone(db.execute("SELECT 1 FROM passages WHERE space_id=? AND bearer=?", (world, child)).fetchone())
        self.assertEqual(self.join()['member_id'], f'{child:016x}')
        places = {p['space_id']: p for p in self.call('spaces', {})['items']}
        self.assertEqual(places[f'{world:016x}']['resident'],
                         dict(member_id=f'{world:016x}', name='世界', is_self=False))
        self.assertTrue(places[f'{child:016x}']['resident']['is_self'])

    def test_library_and_delivery_failure(self):
        with patch('yonder.genesis.ownership.initialize', side_effect=OSError('disk')):
            with self.assertRaisesRegex(OSError, 'disk'):
                initialize(self.path, genesis='library')
        self.assertEqual(list(self.root.iterdir()), [])
        initialize(self.path, genesis='library', clock=lambda: self.now)
        with self.assertRaises(FileExistsError):
            initialize(self.path)
        self.join()
        with store.connect(self.path) as db:
            self.assertEqual({r[0] for r in db.execute('SELECT title FROM spaces WHERE title<>\'\'')}, {'潮汐书馆', '阅览室'})
            self.assertEqual({r[0][2] for r in db.execute('SELECT reference FROM placements')}, {'Q', 'C'})
            self.assertEqual(db.execute('SELECT count(*) FROM invitations').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT count(*) FROM transfers WHERE kind=7').fetchone()[0], 1)

    def test_invalid_works_never_publish(self):
        file = self.root / 'work.ydr'
        for text, error in [('return !!!', ValueError), ('return use("../file");', ValueError),
                            ('return create-space(名称="甲");', ValueError),
                            ('return then(create-space(名称="甲"), enter-space(), 空间="空间");', ValueError)]:
            file.write_text(text)
            with self.assertRaises(error):
                initialize(self.path, genesis=file)
            self.assertFalse(self.path.exists())
        with self.assertRaisesRegex(ValueError, '未知参数'):
            initialize(self.path, parameters={'不存在': 2})
        self.assertFalse(self.path.exists())
