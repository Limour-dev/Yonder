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
            self.assertIsNone(db.execute('SELECT entry_s FROM setting').fetchone()[0])
            self.assertEqual(db.execute('SELECT count(*) FROM custody').fetchone()[0], 1)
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
        self.assertEqual(self.call('wallet', {})['available_g'], 7)
        self.assertEqual(len(self.call('displays', dict(space_id=receipt['space_id']))['items']), 1)
        with store.connect(self.path) as db:
            self.assertEqual([r[0] for r in db.execute('SELECT amount_g FROM transfers WHERE kind=7 ORDER BY seq')],
                             [30, 30, 30, 10, 10])
            self.assertEqual(db.execute('SELECT count(DISTINCT owner_u) FROM inlets').fetchone()[0], 2)
            self.assertEqual(db.execute('SELECT count(*) FROM fastenings').fetchone()[0], 2)
            self.assertEqual(db.execute('SELECT count(*) FROM spaces WHERE title IN (\'河岸\',\'小院\',\'雨棚\')').fetchone()[0], 3)
            db.execute('BEGIN')
            self.assertEqual(audit.verify(db), 110)

    def test_an_invitation_grant_is_not_management_and_can_end(self):
        initialize(self.path, clock=lambda: self.now)
        room = self.join()['space_id']
        self.assertFalse(self.call('space', dict(space_id=room))['can_grant'])
        with store.connect(self.path) as db:
            host = db.execute('SELECT key_hash FROM credentials,world WHERE member_id=host_u').fetchone()[0].hex()
        revoke = dict(space_id=room, via_space_id=room, right='invite', revoke=True)
        with self.assertRaisesRegex(store.Problem, 'forbidden'):
            self.call('grant-entry', revoke, 'revoke')
        invoke(self.path, host, 'grant-entry', revoke, 'revoke', clock=lambda: self.now)
        with self.assertRaisesRegex(store.Problem, 'forbidden'):
            self.call('invite', dict(space_id=room, invite_hash='a' * 64), 'invite')
        with store.connect(self.path) as db:
            db.execute('BEGIN')
            self.assertIsNone(db.execute('SELECT entry_s FROM setting').fetchone()[0])
            self.assertEqual(audit.verify(db), 100)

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
            self.assertEqual({r[0] for r in db.execute('SELECT title FROM spaces')}, {'潮汐书馆', '阅览室'})
            self.assertEqual({r[0][2] for r in db.execute('SELECT reference FROM placements')}, {'Q', 'C'})
            self.assertEqual(db.execute('SELECT count(*) FROM invitations').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT count(*) FROM transfers WHERE kind=7').fetchone()[0], 1)

    def test_invalid_works_never_publish(self):
        file = self.root / 'work.ydr'
        for text, error in [('return !!!', ValueError), ('return use("../file");', ValueError),
                            ('return create-space(名称="甲");', ValueError),
                            ('return then(create-space(名称="甲"), enter-space(), 空间="空间");', store.Problem)]:
            file.write_text(text)
            with self.assertRaises(error):
                initialize(self.path, genesis=file)
            self.assertFalse(self.path.exists())
        with self.assertRaisesRegex(ValueError, '未知参数'):
            initialize(self.path, parameters={'不存在': 2})
        self.assertFalse(self.path.exists())
