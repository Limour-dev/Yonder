"""Cross-domain invariants of a fresh world, with real receipts and cold replay."""
from .guild import GuildTest, invite_code, digest
from yonder import audit
from yonder.common import DAY_MS, epoch_ms


class Worldbook(GuildTest):
    funded = True

    def setUp(self):
        super().setUp()
        me = self.read(self.a, 'me')
        self.prefix = f"{me['node_id']}:{me['guild_id']}:"
        self.peer = self.read(self.b, 'me')['member_id']

    def frame(self, obj, kind='O'):
        return '\0{' + kind + ':' + self.prefix + obj + '}'

    def verify_world(self):
        with self.checkout(True) as db:
            db.execute('BEGIN')
            audit.verify(db)

    def test_experiences_as_questions(self):
        from .queries import ask
        def rows(sql):
            result = self.read(self.b, 'answers', **ask(sql))
            return [[v['value'] for v in row['bindings']] for row in result['items']]

        first = self.call(self.a, 'send', dict(describe=self.seed, body='豆包'))
        self.call(self.a, 'publish-article', dict(share_with_guild=True, original_id=first['event_id']))
        where = f"FROM 历史说明 WHERE 对象={self.frame(self.seed)} AND 说明='豆包'"
        self.assertEqual(rows('SELECT MIN(时间) AS 初见 ' + where), rows('SELECT 时间 ' + where))
        self.assertTrue(rows("SELECT 使用 FROM 原文复用 WHERE 用途='description' AND 另一用途='article'"))
        self.assertTrue(rows("SELECT * FROM 物品履历 WHERE 时间 >= TIMESTAMP '2020-01-01T00:00:00Z' ORDER BY 时间 DESC LIMIT 1"))
        self.assertTrue(rows("SELECT MAX(金额) AS 最高 FROM 基金收支 WHERE 金额 > 2 AND 用途 != 'reserve'"))
        for name in ('物品交接', '物品移动', '基金支持', '固定', '空间通路', '物品通行证', '个人通路'):
            rows(f'SELECT * FROM {name}')

    def test_one_life(self):
        obj = self.seed
        card = self.read(self.a, 'object', object_id=obj)
        self.call(self.a, 'send', dict(describe=obj, body='first'), 'first')
        space = self.call(self.a, 'open-interior', dict(object_id=obj))
        self.assertEqual((space['space_id'], space['mark']), (obj, card['mark']))
        self.reject('already_interior', self.a, 'open-interior', dict(object_id=obj), 'second')
        self.call(self.a, 'enter-space', dict(space_id=obj))
        self.reject('containment_cycle', self.a, 'send', dict(space_id=obj, body=self.frame(obj), eternity_g=1))
        self.call(self.a, 'send', dict(object_id=obj, member_id=self.peer))
        self.call(self.b, 'send', dict(describe=obj, body='second'))
        self.assertEqual([r['body'] for r in self.read(self.a, 'story', object_id=obj)['items']], ['second','first'])
        self.assertEqual(self.read(self.b, 'movements', object_id=obj)['items'][0]['action'], 'send')
        self.assertIn('deposit', [t['kind'] for t in self.read(self.b, 'history', object_id=obj)['items']])
        self.assertEqual(self.read(self.a, 'history', mark=card['mark']), self.read(self.a, 'history', object_id=obj))
        self.verify_world()

    def test_message(self):
        obj = self.seed
        terms = dict(member_id=self.peer, body='gift ' + self.frame(obj))
        self.reject('eternity_required', self.a, 'send', terms)
        msg = self.call(self.a, 'send', dict(terms, eternity_g=1))['message_id']
        self.now = epoch_ms(self.now) + 40*DAY_MS
        self.assertEqual(self.read(self.b, 'message', message_id=msg)['body'], terms['body'])
        self.call(self.b, 'take-object', dict(message_id=msg, object_id=obj))
        self.assertEqual(self.read(self.b, 'message', message_id=msg)['body'], 'gift ' + self.frame(obj,'z'))
        self.verify_world()

    def test_destinations(self):
        room = self.call(self.a, 'create-space')['space_id']
        dest = self.call(self.a, 'create-object')['object_id']
        self.call(self.a, 'send', dict(member_id=self.peer, object_id=dest))
        obj = self.seed
        msg = self.call(self.a, 'send', dict(object_id=dest, body=self.frame(obj), eternity_g=1))['message_id']
        self.assertEqual(self.read(self.b, 'messages', object_id=dest)['items'][0]['message_id'], msg)
        self.call(self.b, 'take-object', dict(message_id=msg, object_id=obj))
        self.call(self.a, 'grant-entry', dict(member_id=self.peer, space_id=room))
        self.call(self.b, 'enter-space', dict(space_id=room))
        self.call(self.b, 'send', dict(space_id=room, body=self.frame(obj), eternity_g=1))
        self.assertEqual(self.read(self.a, 'objects', space_id=room)['items'][0]['object_id'], obj)
        self.call(self.a, 'fix-object', dict(object_id=obj, space_id=room))
        self.verify_world()

    def test_birth(self):
        code = invite_code()
        inv = self.call(self.a, 'invite', dict(invite_hash=digest(code), outside=True))
        self.assertEqual(inv['cost_g'], self.read(self.a, 'ubi')['daily_g']*3)
        self.now = epoch_ms(self.now) + DAY_MS
        self.assertEqual(self.call(self.c, 'join', dict(invite=code))['member_id'], inv['member_id'])
        self.assertEqual(self.read(self.c, 'ubi')['pending_g'], self.read(self.a, 'ubi')['daily_g'])
        self.verify_world()

    def test_grant_at_birth_survives_handoff(self):
        room = self.call(self.a, 'create-space')['space_id']
        code = invite_code()
        child = self.call(self.a, 'invite', dict(invite_hash=digest(code), space_id=room))['member_id']
        self.call(self.a, 'transfer-grant', dict(space_id=room, member_id=self.peer))
        self.call(self.a, 'send', dict(member_id=child, body=self.frame(self.seed)))
        joined = self.call(self.c, 'join', dict(invite=code))
        self.assertEqual((joined['member_id'], joined['space_id']), (child, room))
        self.assertIn('held', self.read(self.c, 'object', object_id=self.seed))
        self.verify_world()

    def test_a_subject_has_one_interior(self):
        self.call(self.a, 'grant-entry', dict(space_id=self.alice, member_id=self.peer))
        self.call(self.b, 'enter-space', dict(space_id=self.alice))
        self.call(self.b, 'take-object', dict(space_id=self.alice, object_id=self.seed))
        move = self.call(self.b, 'send', dict(space_id=self.alice, body=self.frame(self.seed)))
        self.assertNotIn('message_id', move)
        self.assertIn('held', self.read(self.a, 'object', object_id=self.seed))
        self.verify_world()

    def test_independent_authorities_and_later_reader(self):
        room = self.call(self.a, 'create-space')['space_id']
        for i in range(2):
            carrier = self.call(self.a, 'create-object', {}, f'carrier{i}')['object_id']
            self.call(self.a, 'grant-entry', dict(space_id=room, object_id=carrier, right='grant'), f'grant{i}')
            self.call(self.a, 'send', dict(object_id=carrier, member_id=self.peer), f'give{i}')
            self.assertEqual(self.read(self.b, 'authorities', object_id=carrier)['items'][0]['space_id'], room)
        msg = self.call(self.a, 'send', dict(space_id=room, body='take ' + self.frame(self.seed), eternity_g=1))
        self.call(self.b, 'grant-entry', dict(space_id=room, member_id=self.peer))
        self.call(self.b, 'enter-space', dict(space_id=room))
        self.call(self.b, 'take-object', dict(message_id=msg['message_id'], object_id=self.seed))
        self.verify_world()

    def test_necessary_terms(self):
        work = self.call(self.b, 'make-promise', dict(statement='work'))['promise_id']
        data = dict(work_id=work, recipient_id=self.peer, reviewer_ids=[self.alice], statement='terms',
                    amount_g=5, duration_seconds=3600, source_id=self.seed)
        self.reject('eternity_required', self.a, 'back-promise', data)
        v = self.call(self.a, 'back-promise', dict(data, eternity_g=2))['promise_id']
        self.call(self.a, 'back-promise', dict(data, eternity_g=1), 'another')
        self.now = epoch_ms(self.now) + 40*DAY_MS
        self.call(self.a, 'scan')
        self.assertEqual(self.read(self.a, 'promise', promise_id=work)['statement'], 'work')
        self.assertEqual(self.read(self.b, 'promise', promise_id=v)['statement'], 'terms')
        self.verify_world()
