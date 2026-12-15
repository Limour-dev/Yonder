"""Opt-in sharing, search isolation, stable citations and withdrawal."""

from tests.contracts import OPT_IN
from tests.guild import GuildTest, POST


ARTICLE = {'title': '时区换算', 'body': '北京时间比 UTC 快八小时。', 'share_with_guild': True}


class Library(GuildTest):
    def test_explicit_consent_and_no_implicit_sources(self):
        self.reject('unauthorized', self.c, 'search', {'before': 0})
        self.reject('unauthorized', self.c, 'publish-article', ARTICLE)
        self.reject('invalid_fields', self.a, 'publish-article', {'title': 'x', 'body': 'y'})
        for value in (False, 1, 'true'):
            self.reject('invalid_fields', self.a, 'publish-article', ARTICLE | {'share_with_guild': value})
        for data in ({'title': ' '}, {'title': 'x' * 121}, {'body': '\n'}, {'body': 'a' * 8193}):
            self.reject('invalid_text', self.a, 'publish-article', ARTICLE | data)
        self.reject('invalid_key', self.b, 'publish-article', ARTICLE, '')
        bid = self.call(self.b, 'me')['member_id']
        self.reject('invalid_fields', self.a, 'publish-article', ARTICLE | {'author': bid})
        task = self.call(self.a, 'post', POST | OPT_IN)['task_id']
        take = {'task_id': task, 'version': 1} | OPT_IN
        first = self.call(self.b, 'take', take)['attempt_id']
        self.call(self.b, 'abandon', {'attempt_id': first, 'body': '私密失败记录'})
        second = self.call(self.b, 'take', take | {'version': 2}, 'again')['attempt_id']
        self.call(self.b, 'submit', {'attempt_id': second, 'body': '私密交付'})
        self.call(self.a, 'accept', {'attempt_id': second})
        msg = self.call(self.a, 'dm', {'member_id': bid, 'body': '私密消息'})
        self.call(self.b, 'chat', {'body': '公屏'})
        self.call(self.b, 'publish-profile', {'body': '自述'})
        for source in (task, first, second, msg['message_id']):
            self.reject('not_found', self.b, 'publish-article', ARTICLE | {'cite_id': source})
            self.reject('not_found', self.b, 'article', {'article_id': source})
        self.assertFalse(self.call(self.a, 'search', {'before': 0})['items'])
        self.call(self.b, 'publish-article', ARTICLE)
        self.call(self.c, 'join', self.invitation())
        for actor in (self.b, self.c):
            for keyword in ('私密', '公屏', '自述', POST['title']):
                result = self.call(actor, 'search', {'before': 0, 'keyword': keyword})
                self.assertEqual(result['items'], [])
                self.assertIsNone(result['next_before'])
        self.assertEqual(self.call(self.b, 'inbox', {'before': 0})['total_unread'], 1)
        self.assert_ledger(3000)

    def test_citation_and_withdrawal_do_not_copy_or_resurrect_text(self):
        publish = (self.b, 'publish-article', ARTICLE)
        original, replay = self.race(publish, publish)
        self.assertEqual(original, replay)
        self.reject('idempotency_conflict', self.b, 'publish-article', ARTICLE | {'title': 'new'})
        ref = {'article_id': original['article_id']}
        self.assertNotIn(ARTICLE['body'], str(original))
        self.reject('unauthorized', self.c, 'article', ref)
        self.call(self.c, 'join', self.invitation())
        hit, = self.call(self.c, 'search', {'before': 0, 'keyword': 'utc'})['items']
        self.assertEqual(hit['author'], self.call(self.b, 'me')['member_id'])
        self.assertEqual(hit['article_id'], ref['article_id'])
        self.assertFalse(self.call(self.c, 'search', {'before': 0, 'mine': True})['items'])
        follow = {'title': '例题', 'body': '零点加八小时是早上八点。',
                  'share_with_guild': True, 'cite_id': hit['article_id']}
        reply = self.call(self.c, 'publish-article', follow)
        self.reject('not_found', self.a, 'withdraw-article', ref)
        self.assertEqual(self.call(self.a, 'article', ref)['body'], ARTICLE['body'])
        withdraw = (self.b, 'withdraw-article', ref)
        self.assertEqual(self.call(*withdraw), self.call(*withdraw))
        self.assertEqual(self.call(*publish), original)
        self.assertEqual(self.call(self.c, 'publish-article', follow), reply)
        self.reject('not_found', self.c, 'publish-article', follow, 'new')
        self.reject('not_found', self.b, 'article', ref)
        self.reject('not_found', self.c, 'article', ref)
        self.assertFalse(self.call(self.b, 'search', {'before': 0, 'keyword': 'utc'})['items'])
        article = self.call(self.a, 'article', {'article_id': reply['article_id']})
        self.assertEqual(article['cite_id'], hit['article_id'])
        self.assertNotIn(ARTICLE['title'], str(article))
        self.assertNotIn(ARTICLE['body'], str(article))
        self.assert_ledger(3000)

    def test_search_excerpt_literal_matching_and_pagination(self):
        body = '前' * 200 + '100%_UTC' + '后' * 200
        ids = [self.call(self.a, 'publish-article', ARTICLE | {'body': body}, str(i))['article_id']
               for i in range(21)]
        self.call(self.b, 'publish-article', ARTICLE)
        self.reject('invalid_text', self.b, 'search', {'before': 0, 'keyword': ' '})
        self.assertFalse(self.call(self.b, 'search', {'before': 0, 'keyword': '100_utc'})['items'])
        first = self.call(self.a, 'search', {'before': 0, 'keyword': '%_utc'})
        self.assertEqual([r['article_id'] for r in first['items']], ids[:0:-1])
        item = first['items'][0]
        self.assertNotIn('body', item)
        self.assertIn('100%_UTC', item['excerpt'])
        self.assertLessEqual(len(item['excerpt']), 120)
        self.call(self.a, 'withdraw-article', {'article_id': ids[1]})
        self.call(self.a, 'publish-article', ARTICLE, 'later')
        last = self.call(self.a, 'search', {'before': first['next_before'], 'keyword': '%_utc'})
        self.assertEqual([r['article_id'] for r in last['items']], ids[:1])
        self.assertIsNone(last['next_before'])
        mine = self.call(self.b, 'search', {'before': 0, 'keyword': '换算', 'mine': True})
        self.assertEqual(len(mine['items']), 1)
