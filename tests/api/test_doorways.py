"""Exercise changes of audience through the signed operation surface."""
from secrets import token_hex

from yonder import questions
from yonder.common import DAY_MS, encode, epoch_ms, hex_id
from .guild import GuildTest


class Doorways(GuildTest):
    personal = 100
    history_days = 90

    def setUp(self):
        super().setUp()
        self.bob = self.read(self.b, 'me')['member_id']
        self.world = self.read(self.host, 'me')['member_id']

    def act(self, actor, op, **fields):
        return self.call(actor, op, fields, token_hex(8))

    def place(self, title):
        return self.act(self.a, 'create-space', title=title)['space_id']

    def work(self, text, **route):
        return self.act(self.a, 'publish-article', body=text, **route)['article_id']

    def ask(self, actor, sql):
        text = encode(['ask', dict(sql=sql)]).decode()
        return self.read(actor, 'answers', questions=[text], question_id=hex_id(questions.identity(text)))['items']

    def works(self, actor, **fields):
        return [r['article_id'] for r in self.read(actor, 'search', **fields)['items']]

    def unreadable(self, actor, article):
        self.reject('not_found', actor, 'article', dict(article_id=article), '')
        self.reject('not_found', actor, 'original-life', dict(use_id=article), '')
        self.reject('not_found', actor, 'uses', dict(event_id=article), '')
        self.assertNotIn(article, self.works(actor))

    def test_world_is_the_address_not_another_room(self):
        self.act(self.host, 'send', object_id=self.world, body='世界自述')
        self.act(self.a, 'send', member_id=self.world, body='私信')
        public = self.act(self.a, 'send', public=True, body='过去')
        self.assertEqual(public['space_id'], self.world)
        self.act(self.a, 'send', space_id=self.world, body='现在')
        book = self.work('世界作品', share_with_guild=True)
        self.act(self.c, 'join', **self.invitation())
        for actor in (self.c, self.host):
            self.assertEqual(self.read(actor, 'messages')['items'], self.read(actor, 'messages', space_id=self.world)['items'])
            self.assertEqual([m['body'] for m in self.read(actor, 'messages')['items']], ['现在', '过去'])
            self.assertEqual(self.works(actor, space_id=self.world), [book])
        self.assert_ledger(900)

    def test_description_travels_without_the_envelope_or_a_new_clock(self):
        self.now = epoch_ms(self.now)
        obj = self.act(self.a, 'create-object')
        dog = obj['object_id']
        mail = self.act(self.a, 'send', member_id=self.bob, body='小狗')['message_id']
        self.now += 29 * DAY_MS
        note = self.act(self.a, 'send', object_id=dog, original_id=mail)['message_id']
        work = self.work_from(mail, object_id=dog)
        self.assertEqual([r['event_id'] for r in self.read(self.host, 'uses', event_id=note)['items']], [note])
        self.assertEqual(self.ask(self.host, 'SELECT * FROM 原文复用'), [])
        self.assertEqual(len(self.ask(self.b, 'SELECT * FROM 原文复用')), 2)
        self.reject('not_found', self.host, 'message', dict(message_id=mail), '')
        self.act(self.a, 'send', member_id=self.bob, object_id=dog)
        self.assertEqual(self.read(self.b, 'article', article_id=work)['body'], '小狗')
        self.act(self.b, 'make-eternal', use_id=work, cost_g=1)
        self.act(self.b, 'send', object_id=dog, body='船长')
        self.act(self.b, 'send', member_id=self.alice, object_id=dog)
        self.act(self.a, 'send', object_id=dog, body='黄色的小狗')
        self.assertEqual([r['body'] for r in self.read(self.host, 'story', mark=obj['mark'])['items']], ['黄色的小狗','船长','小狗'])
        self.now += 31 * DAY_MS
        self.assertTrue(self.read(self.host, 'original-life', use_id=note)['eternal'])
        self.assertEqual(self.read(self.b, 'message', message_id=mail)['body'], '小狗')
        self.assertEqual(self.read(self.host, 'object', mark=obj['mark'])['description']['body'], {'faded': True})
        self.unreadable(self.b, work)
        self.assert_ledger(900)

    def work_from(self, original, **route):
        return self.act(self.a, 'publish-article', original_id=original, **route)['article_id']

    def test_opening_does_not_restart_life(self):
        self.now = epoch_ms(self.now)
        m = self.act(self.a, 'send', space_id=self.world, body='有限')['message_id']
        self.now += 29 * DAY_MS
        d = self.work_from(m, object_id=self.seed)
        self.act(self.a, 'article-access', article_id=d, member_id=self.bob)
        self.assertEqual(self.read(self.b, 'article', article_id=d)['body'], '有限')
        self.now += DAY_MS
        self.assertEqual(self.read(self.b, 'article', article_id=d)['body'], {'faded': True})
        self.assertEqual(self.read(self.b, 'message', message_id=m)['body'], {'faded': True})
        self.assertEqual(self.works(self.b), [])

    def test_direct_outside_moves_not_the_inner_place(self):
        port, other, ship, library = map(self.place, ('港', '湾', '船', '图书馆'))
        self.put(self.a, dict(object_id=library, space_id=ship))
        self.put(self.a, dict(object_id=ship, space_id=port))
        self.assertEqual(self.read(self.a, 'space', space_id=ship)['outside_space_id'], port)
        self.act(self.a, 'take-object', object_id=ship, space_id=port)
        self.put(self.a, dict(object_id=ship, space_id=other))
        self.assertEqual(self.read(self.a, 'space', space_id=ship)['outside_space_id'], other)
        self.assertEqual(self.read(self.a, 'space', space_id=library)['outside_space_id'], ship)
        self.act(self.a, 'take-object', object_id=ship, space_id=other)
        self.act(self.a, 'send', member_id=self.bob, object_id=ship)
        self.assertEqual(self.read(self.b, 'object', object_id=ship)['holder_id'], self.bob)
        self.reject('not_found', self.b, 'space', dict(space_id=library), '')

    def test_two_places_return_and_union(self):
        x, y = self.place('一'), self.place('二')
        left = self.work('甲', space_id=x)
        right = self.work('乙', space_id=y)
        both = self.work('丙', space_id=x)
        self.act(self.a, 'article-access', article_id=both, space_id=y)
        self.assertEqual(self.works(self.b), [])
        for place in (x, y):
            self.act(self.a, 'grant-entry', space_id=place, member_id=self.bob)
        self.assertEqual(self.works(self.b), [both, right, left])
        self.assertEqual(self.works(self.b, space_id=x), [both, left])
        self.assertEqual(len(self.ask(self.b, 'SELECT * FROM 空间开放')), 4)
        self.assertEqual(len(self.ask(self.b, 'SELECT * FROM 发表')), 3)
        self.act(self.b, 'leave-space', **self.departure(self.b, x))
        self.unreadable(self.b, left)
        self.assertEqual(self.works(self.b), [both, right])
        self.act(self.a, 'grant-entry', space_id=x, member_id=self.bob)
        self.assertEqual(self.works(self.b), [both, right, left])
        self.assert_ledger(900)

    def test_portable_path_and_other_paths(self):
        star = self.seed
        d = self.work('小说', object_id=star)
        other = self.work('另一篇', object_id=star)
        self.act(self.a, 'article-access', article_id=other, member_id=self.bob)
        self.unreadable(self.b, d)
        self.act(self.a, 'send', object_id=star, member_id=self.bob)
        self.assertEqual(self.read(self.b, 'article', article_id=d)['via_object_id'], star)
        parcel = self.act(self.b, 'send', **self.cargo(star, body='给你', member_id=self.alice))
        self.unreadable(self.b, d)
        self.assertEqual(self.works(self.b), [other])
        self.assertTrue(self.read(self.host, 'object', object_id=star)['in_transit'])
        self.assertNotIn('message_id', self.read(self.host, 'object', object_id=star))
        self.assertNotIn(parcel['message_id'], str(self.read(self.host, 'movements', object_id=star)))
        self.act(self.a, 'take-object', object_id=star, message_id=parcel['message_id'])
        self.put(self.a, dict(object_id=star, space_id=self.world))
        self.unreadable(self.b, d)
        self.act(self.b, 'take-object', object_id=star, space_id=self.world)
        self.assertEqual(self.works(self.b, object_id=star), [other, d])
        self.assert_ledger(900)

    def test_doorways_do_not_merge(self):
        place = self.place('书')
        m = self.act(self.a, 'send', space_id=place, body='里面')
        self.act(self.a, 'send', object_id=place, body='封面')
        cover = self.work('外', object_id=place)
        inner = self.work('里', space_id=place)
        self.assertEqual(self.read(self.b, 'object', object_id=place)['description']['body'], '封面')
        self.assertEqual(self.works(self.b), [])
        self.act(self.a, 'send', member_id=self.bob, object_id=place)
        self.assertEqual(self.works(self.b), [cover])
        self.reject('not_found', self.b, 'message', dict(message_id=m['message_id']), '')
        self.act(self.a, 'grant-entry', space_id=place, member_id=self.bob)
        self.assertEqual(self.works(self.b), [inner, cover])
        self.assertEqual(self.read(self.b, 'messages', space_id=place)['items'][0]['body'], '里面')
        self.act(self.b, 'send', member_id=self.alice, object_id=place)
        self.assertEqual(self.works(self.b), [inner])
        self.assert_ledger(900)

    def test_display_and_revision_do_not_disclose_private_work(self):
        public = self.work('序言', share_with_guild=True)
        self.act(self.b, 'watch-article', article_id=public)
        private = self.work('未公开', member_id=self.world, relations=[dict(source_article_id=public, relation='revision')])
        me = self.read(self.a, 'me')
        frame = f"\0{{D:{me['node_id']}:{me['guild_id']}:{private}}}"
        self.act(self.a, 'place-reference', space_id=self.world, reference=frame)
        self.assertEqual(self.read(self.b, 'displays', space_id=self.world)['items'][0]['reference'], frame)
        self.unreadable(self.b, private)
        self.assertEqual(self.ask(self.b, 'SELECT * FROM 修订'), [])
        self.assertNotIn(private, str(self.ask(self.b, 'SELECT * FROM 作品')))
        self.assertEqual(self.read(self.b, 'revision-updates')['items'], [])
        self.act(self.a, 'take-reference', space_id=self.world, reference=frame)
        self.assertEqual(self.read(self.host, 'article', article_id=private)['body'], '未公开')
        self.act(self.a, 'article-access', article_id=private, member_id=self.bob)
        self.assertEqual(self.read(self.b, 'revision-updates')['items'][0]['revision_id'], private)
        self.assert_ledger(900)
