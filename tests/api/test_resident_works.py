"""Use the same interpreter for residents, with independent credentials and clocks."""
from itertools import count

from skills.yonder.scripts.client import ydr
from skills.yonder.scripts.client.performance import Player
from yonder import originals
from yonder.common import DAY_MS, epoch_ms
from .guild import GuildTest
from .test_counts import query, rows


class Works(GuildTest):
    personal = 100

    def setUp(self):
        super().setUp()
        self.steps = count()
        self.call(self.c, 'join', self.invitation())
        me = self.read(self.a, 'me')
        self.origin = tuple(int(me[k], 16) for k in ('node_id', 'guild_id'))
        self.bob = self.read(self.b, 'me')['member_id']

    def ref(self, kind, key):
        node, guild = self.origin
        return f'address("{kind}:{node:016x}:{guild:016x}:{key}")'

    def play(self, actor, source):
        def send(member, action, data, key):
            return 200, self.call(actor, action, data, key)

        def consent(plan):
            return ['确认=' + plan.consent] if plan.consent else [], f'act:{next(self.steps)}', {}

        player = Player(self.origin, self.read(actor, 'me')['member_id'], send)
        return player.play(source, 'resident.ydr', {}, consent)

    def test_two_collections(self):
        a, b = self.a, self.b
        room = self.read(a, 'spaces')['items'][0]['space_id']
        place = self.ref('S', room)
        draft = self.play(a, f'C 写 = use("private"); return 写(空间={place}, 正文="手记");')['draft_id']
        grant = f'手稿={self.ref("F", draft)}, 读者={self.ref("U", self.bob)}'
        self.play(a, f'C 给 = use("coauthor"); return 给({grant});')
        self.play(b, f'return continue-draft(空间={place}, 原稿={self.ref("F", draft)}, 正文="新的一页");')
        book = self.play(b, f'return publish-with-source(公会=guild, 底稿={self.ref("F", draft)}, 标题="雨", 正文="廊下");')['article_id']
        self.assertTrue(self.read(b, 'article', article_id=book)['draft_sources'])
        self.assertNotIn(draft, str(self.read(self.c, 'article', article_id=book)))
        self.play(a, f'C 收 = use("withdraw"); return 收({grant});')
        self.assertNotIn(draft, str(self.read(b, 'article', article_id=book)))
        self.reject('not_found', b, 'draft', dict(draft_id=draft), '')

        shelves = []
        for actor, rule in ((a, 'catalogue'), (b, 'reading-list')):
            source = ydr.library('collect').replace('reading-list', rule)
            receipt = self.play(actor, source.replace('create-space()', f'create-space(名称="{rule}")'))
            shelves.append(self.read(actor, 'displays', space_id=receipt['space_id'])['items'][0]['reference'])
        self.assertNotEqual(*shelves)
        q = query(ydr.Module(ydr.library('common-source'), 'shared.ydr', self.origin).evaluate().text)
        baseline = self.read(a, 'wait-query', **q, timeout_seconds=0)
        for actor in (a, b):
            self.play(actor, f'C 书评 = write(publish-article(公会=guild, 标题="读后"), "读过{{书:D}}"); return 书评(书={self.ref("D", book)});')
        self.assertEqual(self.read(a, 'wait-query', **q, timeout_seconds=0, state=baseline['state'])['status'], 'changed')
        self.assertTrue(any(book in row[2] and row[0] != row[1] for row in rows(self.read(a, 'answers', **q))))
        self.call(a, 'make-eternal', dict(use_id=book, cost_g=1))
        self.now = epoch_ms(self.now) + 31 * DAY_MS
        while originals.reclaim(self.path, clock=lambda: self.now):
            pass
        self.assertEqual(self.read(a, 'article', article_id=book)['body'], '廊下')
        self.assertEqual(self.read(a, 'draft', draft_id=draft)['body'], {'faded': True})

    def test_moving_port(self):
        a, b, c = self.a, self.b, self.c
        ship = self.play(a, f'C 造 = use("launch"); return 造(母船={self.ref("O", self.seed)}, 金额=25);')['event_ids'][0]
        vessel = self.ref('O', ship)
        box = self.play(a, f'C 开 = use("port"); return 开(物品={vessel}, 名称="渡口");')['inlet_id']
        space = next(x['space_id'] for x in self.read(a, 'spaces')['items'] if x['title'] == '渡口')
        destination = self.ref('S', space)
        crew = self.read(c, 'me')['member_id']
        self.play(a, f'return grant-entry(空间={destination}, 居民={self.ref("U", crew)});')
        self.play(c, f'return reside(空间={destination});')
        self.call(a, 'place-object', dict(space_id=space, object_id=self.seed))
        private = self.call(c, 'send', dict(member_id=self.alice, body='私信'))['message_id']
        work = self.call(c, 'make-promise', dict(statement='航线'))['promise_id']
        terms = dict(work_id=work, source_id=ship, amount_g=10, duration_seconds=60,
                     recipient_id=crew, reviewer_ids=[self.alice], statement='见图付款')
        paid, unpaid = [self.call(a, 'back-promise', terms, key)['promise_id'] for key in ('east', 'west')]
        self.play(a, f'return give-object(物品={vessel}, 接收人={self.ref("U", self.bob)});')
        self.assertEqual(self.read(b, 'object', object_id=ship)['held']['escrow_g'], 20)
        self.assertEqual(self.read(b, 'inlet', inlet_id=box)['owner_id'], self.alice)
        self.reject('not_found', b, 'message', dict(message_id=private), '')
        self.reject('not_found', b, 'space', dict(space_id=space), '')
        self.assertTrue(self.read(a, 'space', space_id=space)['can_grant'])
        self.assertFalse(self.read(c, 'space', space_id=space)['can_grant'])
        self.assertTrue(self.read(c, 'displays', space_id=space)['items'])
        self.assertEqual(self.read(c, 'objects', space_id=space)['items'][0]['object_id'], self.seed)
        balances = [self.read(k, 'wallet')['available_g'] for k in (a, b)]
        delivery = self.call(c, 'fulfil-promise', dict(promise_id=work, body='图'))['event_id']
        self.call(a, 'confirm-delivery', dict(delivery_id=delivery, promise_ids=[paid]))
        self.now = epoch_ms(self.now) + 61000
        self.assertEqual(self.call(a, 'scan'), 1)
        self.assertEqual(self.read(c, 'wallet')['available_g'], 10)
        self.assertEqual(self.read(b, 'object', object_id=ship)['held']['available_g'], 15)
        self.assertEqual([self.read(k, 'wallet')['available_g'] for k in (a, b)], balances)
        self.assert_ledger(1100)
