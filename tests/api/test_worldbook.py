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

    def test_reachable_cycle_needs_a_live_entry(self):
        first = self.call(self.a, 'create-space')['space_id']
        second = self.call(self.a, 'create-space', {}, 'second')['space_id']
        for place, via in ((first, second), (second, first)):
            self.call(self.a, 'grant-entry', dict(space_id=place, via_space_id=via), place)
        self.reject('not_found', self.b, 'space', dict(space_id=second), '')
        self.call(self.a, 'grant-entry', dict(space_id=first, member_id=self.peer))
        self.call(self.b, 'send', dict(space_id=second, body='through both doors'))
        self.call(self.b, 'leave-space', self.departure(self.b, first))
        self.reject('not_found', self.b, 'space', dict(space_id=second), '')
        self.verify_world()

    def test_private_reuse_belongs_to_the_author(self):
        from .queries import ask
        draft = self.call(self.a, 'write-draft', dict(body='private'))
        self.call(self.a, 'write-draft', dict(original_id=draft['event_id']), 'reuse')
        query = ask("SELECT 使用 FROM 原文复用 WHERE 用途='draft'")
        self.assertEqual(len(self.read(self.a, 'answers', **query)['items']), 2)
        self.assertFalse(self.read(self.b, 'answers', **query)['items'])

    def test_portable_rights_and_replay(self):
        scope = dict(space_id=self.call(self.a, 'create-space')['space_id'])
        key = dict(object_id=self.call(self.a, 'create-object')['object_id'])
        draft = self.call(self.a, 'write-draft', dict(body='第一页'))['draft_id']
        self.call(self.a, 'draft-access', dict(draft_id=draft, subject=key['object_id'], permissions=['read', 'continue']))
        for right in ('enter', 'display', 'invite', 'grant'):
            self.call(self.a, 'grant-entry', dict(scope, **key, right=right, acquire=True), right)
        fund = dict(resource_id=self.seed, right='spend')
        self.call(self.a, 'grant-entry', fund | key, 'fund')
        self.call(self.a, 'send', dict(member_id=self.peer, **key))
        self.reject('not_found', self.b, 'space', scope, '')
        self.assertTrue(self.read(self.b, 'draft', draft_id=draft)['can_continue'])
        jar = self.call(self.b, 'create-object')['object_id']
        payment = dict(source_id=self.seed, object_id=jar, amount_g=1)
        self.call(self.b, 'deposit-g', payment)
        for right in ('enter', 'display', 'invite', 'grant'):
            self.call(self.b, 'enter-space', dict(scope, **key, right=right, acquire_only=True), right)
        self.call(self.b, 'transfer-grant', dict(scope, **key))
        self.assertTrue(self.read(self.a, 'space', **scope)['can_grant'])
        self.call(self.b, 'send', dict(member_id=self.alice, **key))
        self.assertFalse(self.read(self.b, 'space', **scope)['can_grant'])
        self.reject('not_found', self.b, 'draft', dict(draft_id=draft), '')
        self.reject('forbidden', self.b, 'deposit-g', payment, 'again')
        self.call(self.a, 'grant-entry', dict(fund, via_space_id=scope['space_id']), 'via')
        self.call(self.b, 'deposit-g', payment, 'via')
        self.verify_world()

    def test_second_key_and_history(self):
        from .queries import ask
        book = dict(object_id=self.call(self.a, 'create-object')['object_id'])
        self.fasten(self.a, book)
        key = dict(object_id=self.call(self.a, 'create-object', {}, 'another')['object_id'])
        self.call(self.a, 'grant-entry', dict(key, resource_id=book['object_id'], right='unfix'))
        self.call(self.a, 'send', dict(key, member_id=self.peer))
        self.call(self.b, 'unfix-object', dict(book, take=True))
        sql = f"SELECT 行动人 FROM 固定历史 WHERE 物品={self.frame(book['object_id'])}"
        self.assertIn(self.alice, str(self.read(self.b, 'answers', **ask(sql))['items']))
        self.verify_world()

    def test_expanded_and_faded_description(self):
        from .queries import ask
        text = self.frame(self.peer, 'U')
        self.call(self.a, 'send', dict(describe=self.seed, body=text))
        sql = ask(f"SELECT 说明,状态 FROM 历史说明 WHERE 对象={self.frame(self.seed)}")
        self.assertIn(self.peer, str(self.read(self.b, 'answers', **sql)['items']))
        self.now = '2060-01-01T00:00:00.000+00:00'
        self.call(self.a, 'scan')
        rows = str(self.read(self.b, 'answers', **sql)['items'])
        self.assertIn('消逝', rows)
        self.assertNotIn(self.peer, rows)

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
        self.reject('forbidden', self.a, 'send', dict(object_id=dest, body='不能改'))
        msg = self.call(self.b, 'send', dict(object_id=dest, body='说明'))['message_id']
        self.assertEqual(self.read(self.a, 'messages', object_id=dest)['items'][0]['message_id'], msg)
        self.call(self.a, 'send', dict(member_id=self.peer, object_id=obj), 'gift')
        self.call(self.a, 'grant-entry', dict(member_id=self.peer, space_id=room))
        self.call(self.b, 'enter-space', dict(space_id=room))
        self.call(self.b, 'send', dict(space_id=room, body=self.frame(obj), eternity_g=1), 'place')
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
