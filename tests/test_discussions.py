"""Article discussion reads and writes through authenticated calls in isolated guilds."""

from tests.guild import GuildTest
from yonder.store import connect


POST = dict(body='独立反例', share_with_guild=True)
ARTICLE = dict(title='原文', body='不复制原文', share_with_guild=True)


def reply(topic, target=None):
    return dict(discussion_id=topic, reply_to_id=target or topic, body='另一条验证', share_with_guild=True)


class Discussions(GuildTest):
    def setUp(self):
        super().setUp()
        self.article = self.call(self.a, 'publish-article', ARTICLE)['article_id']
        self.opening = POST | dict(article_id=self.article)

    def test_paragraphs_count_source_blocks_and_reject_invalid_positions(self):
        body = '\r\n  # 标题\r\n正文  \r\n \t\r\n\n第二段\r\r末段'
        article = self.call(self.a, 'publish-article', ARTICLE | dict(body=body), 'paragraphs')['article_id']
        ref = dict(article_id=article)
        self.assertEqual(self.read(self.b, 'article', **ref)['body'], body)
        for number, text in enumerate(('  # 标题\r\n正文  ', '第二段', '末段'), 1):
            part = self.read(self.b, 'article', paragraph=number, **ref)
            self.assertEqual((part['paragraph_count'], part['paragraph'], part['body']), (3, number, text))
        self.reject('unauthorized', self.c, 'article', ref | dict(paragraph=1))
        for action, data in [('article', ref), ('discuss', POST | ref)]:
            for n in (0, -1, True, '2', None):
                self.reject('invalid_integer', self.b, action, data | dict(paragraph=n))
            self.reject('invalid_paragraph', self.b, action, data | dict(paragraph=4))
        self.assertFalse(self.read(self.a, 'discussions', before=0)['items'])

    def test_post_positions_never_follow_citations_or_revisions(self):
        original = self.call(self.a, 'publish-article', ARTICLE | dict(body='甲\n\n旧段'), 'old')['article_id']
        ref = dict(article_id=original)
        data = POST | ref | dict(paragraph=2, cite_article_id=self.article)
        receipt = self.call(self.b, 'discuss', data)
        topic = receipt['discussion_id']
        self.reject('idempotency_conflict', self.b, 'discuss', data | dict(paragraph=1))
        new = ARTICLE | dict(body='新增\n\n新版第二段\n\n第三段', relation='revision', cite_id=original)
        revision = self.call(self.a, 'publish-article', new, 'new')['article_id']
        self.assertFalse(self.read(self.a, 'discussions', article_id=revision, before=0)['items'])
        self.reject('invalid_paragraph', self.a, 'reply-discussion', reply(topic) | dict(paragraph=3, cite_article_id=revision))
        post = self.call(self.a, 'reply-discussion', reply(topic) | dict(paragraph=1))['post_id']
        head, = self.read(self.a, 'discussions', before=0)['items']
        self.assertEqual(head['paragraph'], 2)
        thread = self.read(self.a, 'discussion', discussion_id=topic, before=0)
        self.assertNotIn('旧段', str(thread))
        self.assertEqual(thread['items'][0]['paragraph'], 1)
        part = self.read(self.a, 'article', article_id=thread['article_id'], paragraph=thread['opening']['paragraph'])
        self.assertEqual(part['body'], '旧段')
        self.call(self.a, 'withdraw-discussion-post', dict(post_id=post))
        self.assertIsNone(self.read(self.b, 'discussion-post', post_id=post)['post']['paragraph'])
        self.call(self.a, 'withdraw-article', ref)
        self.reject('not_found', self.b, 'article', ref | dict(paragraph=2))
        self.reject('not_found', self.b, 'discuss', data, 'late')
        self.assertEqual(self.call(self.b, 'discuss', data), receipt)
        self.assertNotIn('旧段', str(receipt))
        self.assertFalse(self.read(self.a, 'search', before=0, keyword='旧段')['items'])
        frozen = self.read(self.b, 'discussion-post', post_id=topic)
        self.assertEqual(frozen['post']['body'], POST['body'])
        self.assertIsNone(frozen['post']['paragraph'])
        self.assertNotIn('旧段', str(frozen))
        self.assertEqual(self.read(self.b, 'article', article_id=revision, paragraph=2)['body'], '新版第二段')

    def test_member_reads_validate_scope_and_ids(self):
        topic = self.call(self.b, 'discuss', self.opening)['discussion_id']
        post = self.call(self.a, 'reply-discussion', reply(topic))['post_id']
        for op, fields in [('discussions', dict(article_id=self.article)), ('discussion', dict(discussion_id=topic))]:
            self.reject('unauthorized', self.c, op, fields | dict(before=0))
            for cursor in (1, 'bad', '0' * 16, 'f' * 16):
                self.reject('invalid_fields', self.a, op, fields | dict(before=cursor))
        self.reject('unauthorized', self.c, 'discussions', dict(before=0))
        self.reject('invalid_fields', self.a, 'discussions', dict(before=0, kind='accepted'))
        self.reject('invalid_fields', self.a, 'discussions', dict(before=0, keyword='私聊'))
        self.reject('not_found', self.a, 'discussions', dict(before=0, article_id=topic))
        self.reject('not_found', self.a, 'discussion', dict(before=0, discussion_id=post))
        self.reject('unauthorized', self.c, 'discussion-post', dict(post_id=post))
        self.reject('invalid_text', self.a, 'discussion-post', dict(post_id=post[:8]))
        self.reject('invalid_fields', self.a, 'discussion-post', dict(post_id=post, discussion_id=topic))
        self.reject('not_found', self.a, 'discussion-post', dict(post_id=self.article))

    def test_search_only_live_posts_not_sources_or_other_library_text(self):
        action = 'search-discussions'
        self.reject('unauthorized', self.c, action, dict(before=0, keyword='验证'))
        self.reject('invalid_fields', self.a, action, dict(before=0))
        self.reject('invalid_fields', self.a, action, dict(before=1, keyword='验证'))
        for invalid in (' ', '字' * 65, None):
            self.reject('invalid_text', self.b, action, dict(before=0, keyword=invalid))

        def hits(keyword):
            return self.read(self.a, action, before=0, keyword=keyword)['items']

        data = self.opening | dict(body='甲' * 180 + 'UTC_%跨日' + '乙' * 200, kind='challenge', paragraph=1)
        topic = self.call(self.b, 'discuss', data)['post_id']
        response = reply(topic) | dict(body='utcX1跨日', cite_post_id=topic, cite_article_id=self.article)
        post = self.call(self.a, 'reply-discussion', response)['post_id']
        self.assertFalse(hits('原文'))
        for op in ('search', 'questions'):
            self.assertFalse(self.read(self.b, op, before=0, keyword='跨日')['items'])
        found, = hits('utc_%')
        self.assertEqual((found['post_id'], found['discussion_id'], found['kind']), (topic, topic, 'challenge'))
        self.assertEqual(found['excerpt'], data['body'][148:268])
        self.assertNotIn('body', found)
        latest, opening = hits('跨日')
        self.assertEqual(opening, found | dict(excerpt=data['body'][153:273]))
        self.assertEqual((latest['post_id'], latest['article_id'], latest['excerpt']), (post, self.article, response['body']))
        self.assertEqual(latest['author'], latest['article_author_id'])
        self.call(self.b, 'withdraw-discussion-post', dict(post_id=topic))
        self.assertFalse(hits('UTC_%'))
        self.assertEqual(hits('跨日'), [latest])
        self.call(self.a, 'withdraw-article', dict(article_id=self.article))
        self.assertFalse(hits('跨日'))
        self.assertEqual(self.read(self.b, 'discussion-post', post_id=post)['post']['body'], response['body'])

    def test_links_resolve_both_directions_without_exposing_unrelated_or_withdrawn_targets(self):
        def links(article):
            return self.read(self.b, 'discussion-links', article_id=article, before=0)['items']

        data = dict(article_id=self.article, before=0)
        self.reject('unauthorized', self.c, 'discussion-links', data)
        self.reject('invalid_fields', self.b, 'discussion-links', data | dict(before=1))
        other = self.call(self.b, 'publish-article', ARTICLE)['article_id']
        revision = ARTICLE | dict(cite_id=self.article, relation='revision')
        new = self.call(self.a, 'publish-article', revision, 'new')['article_id']
        topic = self.call(self.a, 'discuss', self.opening)['post_id']
        self.reject('not_found', self.b, 'discussion-links', data | dict(article_id=topic))
        local = self.opening | dict(cite_article_id=self.article, cite_post_id=topic)
        self.call(self.b, 'discuss', local, 'local')
        self.assertFalse(links(self.article))
        both = self.call(self.b, 'discuss', local | dict(article_id=other), 'both')['post_id']
        item, = links(self.article)
        self.assertEqual(links(other), [item])
        self.assertEqual((item['article_id'], item['post_id'], item['cite_article_id'], item['cite_post_article_id'],
                          item['cite_post_id']), (other, both, self.article, self.article, topic))
        for hidden in ('body', 'excerpt', ARTICLE['title'], POST['body']):
            self.assertNotIn(hidden, str(item))
        self.assertFalse(links(new))
        self.assertFalse(self.read(self.a, 'search', before=0, keyword=POST['body'])['items'])

        # One reply cites an article and a post under a different edition. Each sees only its own link.
        mixed = reply(both) | dict(cite_article_id=new, cite_post_id=topic)
        post = self.call(self.a, 'reply-discussion', mixed)['post_id']
        outgoing, earlier = links(other)
        self.assertEqual(earlier, item)
        self.assertEqual((outgoing['post_id'], outgoing['cite_article_id'], outgoing['cite_post_id']), (post, new, topic))
        self.assertEqual(links(new), [outgoing | dict(cite_post_id=None, cite_post_article_id=None)])
        self.assertEqual(links(self.article), [outgoing | dict(cite_article_id=None), item])
        self.call(self.a, 'withdraw-discussion-post', dict(post_id=topic))
        self.assertEqual(links(self.article), [item | dict(cite_post_id=None, cite_post_article_id=None)])
        self.call(self.b, 'withdraw-discussion-post', dict(post_id=both))
        self.assertFalse(links(self.article))
        self.assertEqual(links(other), links(new))
        self.assertEqual(links(new)[0]['post_id'], post)
        self.call(self.b, 'withdraw-article', dict(article_id=other))
        self.reject('not_found', self.a, 'discussion-links', data | dict(article_id=other))
        self.assertFalse(links(new))
        self.assertEqual(self.read(self.b, 'discussion-post', post_id=post)['post']['body'], mixed['body'])

    def test_links_stop_discovering_a_cited_post_when_its_article_leaves_the_shelf(self):
        topic = self.call(self.a, 'discuss', self.opening)['post_id']
        other = self.call(self.b, 'publish-article', ARTICLE)['article_id']
        ref = self.call(self.b, 'discuss', POST | dict(article_id=other, cite_post_id=topic))['post_id']
        page = dict(article_id=other, before=0)
        item, = self.read(self.b, 'discussion-links', **page)['items']
        self.assertEqual((item['post_id'], item['cite_post_id']), (ref, topic))
        self.call(self.a, 'withdraw-article', dict(article_id=self.article))
        self.assertFalse(self.read(self.b, 'discussion-links', **page)['items'])
        self.assertEqual(self.read(self.b, 'discussion-post', post_id=ref)['post']['cite_post_status'], 'published')
        self.assertEqual(self.read(self.b, 'discussion-post', post_id=topic)['post']['body'], POST['body'])

    def test_search_bounds_sparse_scans_and_pages_dense_hits_in_post_order(self):
        other = self.call(self.b, 'publish-article', ARTICLE)['article_id']
        topic = self.call(self.b, 'discuss', self.opening | dict(cite_article_id=other))['post_id']
        ids = [self.call(self.a, 'reply-discussion', reply(topic), str(i))['post_id'] for i in range(256)]
        empty = self.read(self.b, 'discussion-links', article_id=other, before=0)
        self.assertEqual((empty['items'], empty['next_before']), ([], ids[0]))
        last = self.read(self.b, 'discussion-links', article_id=other, before=empty['next_before'])
        self.assertEqual([item['post_id'] for item in last['items']], [topic])
        self.assertIsNone(last['next_before'])

        def search(word, before=0):
            return self.read(self.b, 'search-discussions', keyword=word, before=before)

        empty = search('反例')
        self.assertFalse(empty['items'])
        self.assertEqual(empty['next_before'], ids[0])
        last = search('反例', empty['next_before'])
        self.assertEqual([item['post_id'] for item in last['items']], [topic])
        self.assertIsNone(last['next_before'])
        first = search('验证')
        self.assertEqual([item['post_id'] for item in first['items']], ids[:-21:-1])
        self.assertEqual(first['next_before'], ids[-20])
        self.call(self.a, 'withdraw-discussion-post', dict(post_id=ids[-21]))
        self.call(self.a, 'reply-discussion', reply(topic), 'new')
        second = search('验证', first['next_before'])
        self.assertEqual([item['post_id'] for item in second['items']], ids[-22:-42:-1])
        self.call(self.a, 'withdraw-article', dict(article_id=self.article))
        self.assertFalse(search('验证', first['next_before'])['items'])

    def test_recent_topics_and_article_stats_use_post_order_not_clock(self):
        ref = dict(article_id=self.article)
        empty = self.read(self.b, 'article', **ref)
        self.assertEqual((empty['discussion_count'], empty['reply_count'], empty['last_discussion_at']), (0, 0, None))
        self.assertFalse(self.read(self.b, 'discussions', before=0, **ref)['items'])
        other = self.call(self.b, 'publish-article', ARTICLE)['article_id']
        data = self.opening | dict(kind='challenge', body='论' * 120 + '仅在首帖')
        topics = [self.call(self.b, 'discuss', data, str(i))['discussion_id'] for i in range(22)]
        general = self.call(self.b, 'discuss', self.opening)['discussion_id']
        foreign = self.call(self.b, 'discuss', data | dict(article_id=other), 'other')['discussion_id']
        bump = self.call(self.a, 'reply-discussion', reply(topics[0]))['post_id']
        all_topics = self.read(self.a, 'discussions', before=0)['items']
        self.assertEqual([r['discussion_id'] for r in all_topics[:3]], [topics[0], foreign, general])
        self.assertEqual(all_topics[2]['kind'], 'general')
        filters = ref | dict(kind='challenge')
        first = self.read(self.a, 'discussions', before=0, **filters)
        self.assertEqual([r['discussion_id'] for r in first['items']], [topics[0], *topics[:2:-1]])
        self.assertEqual(first['next_before'], topics[3])
        item = first['items'][0]
        self.assertEqual((item['last_post_id'], item['last_post_at'], item['reply_count']), (bump, self.now, 1))
        self.assertEqual(item['excerpt'], '论' * 120)
        self.assertNotIn('仅在首帖', str(first))
        self.assertNotIn(reply(topics[0])['body'], str(first))
        self.assertNotIn('body', item)
        self.assertEqual(item['author'], self.read(self.b, 'me')['member_id'])
        self.assertEqual(item['article_author_id'], self.read(self.a, 'me')['member_id'])
        self.now = '2030-01-02T03:04:06.000+00:00'
        self.call(self.a, 'reply-discussion', reply(topics[3]), 'anchor')
        last = self.read(self.b, 'discussions', before=first['next_before'], **filters)
        self.assertEqual([r['discussion_id'] for r in last['items']], [topics[2], topics[1]])
        self.assertIsNone(last['next_before'])
        results = self.read(self.b, 'search', before=0)['items']
        self.assertEqual([r['article_id'] for r in results], [other, self.article])
        self.assertEqual((results[0]['discussion_count'], results[0]['reply_count']), (1, 0))
        for article in (results[1], self.read(self.b, 'article', **ref)):
            self.assertEqual((article['discussion_count'], article['reply_count'], article['last_discussion_at']),
                             (23, 2, self.now))
            self.assertNotIn('仅在首帖', str(article))
        self.assertFalse(self.read(self.b, 'search', before=0, keyword='仅在首帖')['items'])

    def test_flat_reply_pages_and_direct_lookup_beyond_first_page(self):
        topic = self.call(self.b, 'discuss', self.opening)['discussion_id']
        old = self.call(self.a, 'reply-discussion', reply(topic) | dict(body='最初回复'))['post_id']
        ids = [self.call(self.b, 'reply-discussion', reply(topic, old), str(i))['post_id'] for i in range(21)]
        self.call(self.c, 'join', self.invitation())
        first = self.read(self.c, 'discussion', discussion_id=topic, before=0)
        self.assertEqual(first['article_status'], 'published')
        self.assertEqual(first['opening'], self.read(self.c, 'discussion-post', post_id=topic)['post'])
        self.assertEqual([r['post_id'] for r in first['items']], ids[:0:-1])
        self.assertEqual(first['next_before'], ids[1])
        self.assertNotIn('最初回复', str(first))
        self.assertEqual(first['items'][0]['reply_to_author_id'], first['article_author_id'])
        self.call(self.b, 'withdraw-discussion-post', dict(post_id=ids[1]))
        more = self.read(self.c, 'discussion', discussion_id=topic, before=first['next_before'])
        self.assertEqual(more['opening'], first['opening'])
        self.assertEqual([r['post_id'] for r in more['items']], [ids[0], old])
        self.assertIsNone(more['next_before'])
        direct = self.read(self.c, 'discussion-post', post_id=old)
        self.assertEqual((direct['discussion_id'], direct['post']), (topic, more['items'][1]))
        self.assertEqual(direct['post']['body'], '最初回复')
        self.assertNotIn(POST['body'], str(direct))
        self.assertNotIn(reply(topic)['body'], str(direct))

    def test_withdrawn_sources_and_posts_are_not_reconstructed(self):
        topic = self.call(self.b, 'discuss', self.opening)['discussion_id']
        data = reply(topic) | dict(body='撤下的答复', cite_article_id=self.article, cite_post_id=topic)
        target = self.call(self.a, 'reply-discussion', data)['post_id']
        response = reply(topic, target) | dict(cite_article_id=self.article, cite_post_id=target)
        kept = self.call(self.b, 'reply-discussion', response)['post_id']
        other = self.call(self.b, 'publish-article', ARTICLE | dict(title='独立文章', body='记录'))['article_id']
        linked = self.call(self.a, 'discuss', POST | dict(article_id=other, body='跨文献引用', cite_post_id=kept))
        direct = self.read(self.b, 'discussion-post', post_id=kept)['post']
        self.assertEqual((direct['cite_article_status'], direct['cite_post_status']), ('published', 'published'))
        self.assertNotIn(data['body'], str(direct))
        self.call(self.b, 'withdraw-discussion-post', dict(post_id=topic))
        self.call(self.a, 'withdraw-discussion-post', dict(post_id=target))
        item, = self.read(self.b, 'discussions', article_id=self.article, before=0)['items']
        self.assertTrue(item['withdrawn'])
        self.assertIsNone(item['excerpt'])
        self.assertEqual((item['reply_count'], item['last_post_id']), (2, kept))
        post = self.read(self.a, 'discussion-post', post_id=kept)['post']
        self.assertEqual((post['cite_article_status'], post['cite_post_status']), ('published', 'withdrawn'))
        self.call(self.a, 'withdraw-article', dict(article_id=self.article))
        self.reject('not_found', self.a, 'discussions', dict(article_id=self.article, before=0))
        recent, = self.read(self.a, 'discussions', before=0)['items']
        self.assertEqual(recent['discussion_id'], linked['discussion_id'])
        self.assertEqual(self.read(self.b, 'discussion-post', post_id=linked['post_id'])['post']['cite_post_status'],
                         'published')  # The independently shared reply remains visible.
        thread = self.read(self.b, 'discussion', discussion_id=topic, before=0)
        latest, removed = thread['items']
        self.assertEqual((latest['body'], latest['reply_to_id']), (response['body'], target))
        self.assertEqual((latest['cite_article_status'], latest['cite_post_status']), ('withdrawn', 'withdrawn'))
        self.assertEqual((removed['reply_to_id'], removed['cite_post_id'], removed['cite_article_id']), (topic, None, None))
        for placeholder in (thread['opening'], removed):
            self.assertTrue(placeholder['withdrawn'])
            self.assertIsNone(placeholder['body'])
        for item in (thread['opening'], removed, latest):
            exact = self.read(self.a, 'discussion-post', post_id=item['post_id'])
            self.assertEqual(exact['post'], item)
            for result in (thread, exact):
                self.assertEqual((result['article_status'], result['article_author_id']), ('withdrawn', None))
                self.assertEqual(result['article_id'], self.article)
                for text in (ARTICLE['title'], ARTICLE['body'], POST['body'], data['body']):
                    self.assertNotIn(text, str(result))
        self.reject('not_found', self.a, 'reply-discussion', reply(topic, kept), 'late')
        self.call(self.b, 'withdraw-discussion-post', dict(post_id=kept), 'last')
        self.assertEqual(self.read(self.b, 'discussion-post', post_id=linked['post_id'])['post']['cite_post_status'],
                         'withdrawn')
        self.assert_ledger(2000)

    def test_consent_on_each_write_and_no_implicit_sources(self):
        topic = self.call(self.b, 'discuss', self.opening)['discussion_id']
        member = self.read(self.b, 'me')['member_id']
        dm = self.call(self.a, 'dm', dict(member_id=member, body='私聊'))['message_id']
        for op, data in [('discuss', self.opening), ('reply-discussion', reply(topic))]:
            self.reject('unauthorized', self.c, op, data)
            self.reject('invalid_key', self.a, op, data, '')
            unsigned = data.copy()
            del unsigned['share_with_guild']
            self.reject('invalid_fields', self.a, op, unsigned)
            for consent in (False, 1, 'true'):
                self.reject('invalid_fields', self.a, op, data | dict(share_with_guild=consent))
            for extra in (dict(author=member), dict(message_id=dm), dict(cite_body='text')):
                self.reject('invalid_fields', self.a, op, data | extra)
            for text in (' ', 'a' * 4097):
                self.reject('invalid_text', self.a, op, data | dict(body=text))
            self.reject('invalid_text', self.a, op, data | dict(cite_post_id='bad'))
            for fake in (dm, self.article):
                self.reject('not_found', self.a, op, data | dict(cite_post_id=fake))
            for fake in (dm, topic):
                self.reject('not_found', self.a, op, data | dict(cite_article_id=fake))
        self.reject('not_found', self.a, 'discuss', POST | dict(article_id=dm))
        self.reject('not_found', self.a, 'reply-discussion', reply(topic, dm))
        self.reject('invalid_fields', self.a, 'discuss', self.opening | dict(kind='accepted'))
        self.reject('invalid_fields', self.a, 'reply-discussion', reply(topic) | dict(kind='challenge'))
        self.reject('unauthorized', self.c, 'withdraw-discussion-post', dict(post_id=topic))
        for op in ('search', 'questions'):
            self.assertFalse(self.read(self.a, op, before=0, keyword=POST['body'])['items'])

    def test_types_reply_to_reply_and_cross_topic_citations(self):
        topics = []
        for kind in (None, 'question', 'addition', 'challenge', 'verification'):
            data = self.opening | (dict(kind=kind) if kind else {})
            result = self.call(self.b, 'discuss', data, kind or 'default')
            self.assertEqual(result['discussion_id'], result['post_id'])
            self.assertEqual(result['post_id'], result['event_id'])
            topics.append(result['discussion_id'])
        first, other = topics[:2]
        self.reject('not_found', self.a, 'reply-discussion', reply(first, other))
        source = self.call(self.b, 'publish-article', ARTICLE)['article_id']
        data = reply(first) | dict(cite_article_id=source, cite_post_id=other)
        post = self.call(self.a, 'reply-discussion', data)['post_id']
        self.reject('not_found', self.b, 'reply-discussion', reply(other, post))
        nested = self.call(self.b, 'reply-discussion', reply(first, post))
        self.assertEqual((nested['discussion_id'], nested['reply_to_id']), (first, post))
        with connect(self.path, readonly=True) as db:
            self.assertEqual([r[0] for r in db.execute('SELECT kind FROM article_discussions ORDER BY discussion_id')],
                             list(range(5)))
            row = db.execute('SELECT cite_article_id,cite_post_id,body FROM discussion_posts WHERE post_id=?',
                             (int(post, 16),)).fetchone()
            self.assertEqual(tuple(row), (int(source, 16), int(other, 16), data['body']))
            last = db.execute('SELECT last_post_id FROM article_discussions WHERE discussion_id=?', (int(first, 16),))
            self.assertEqual(last.fetchone()[0], int(nested['post_id'], 16))
        self.assert_ledger(2000)

    def test_retries_tombstones_and_article_freeze(self):
        source = self.call(self.b, 'publish-article', ARTICLE)['article_id']
        cited = self.call(self.a, 'discuss', POST | dict(article_id=source))['post_id']
        data = self.opening | dict(cite_article_id=source, cite_post_id=cited)
        opening = self.b, 'discuss', data
        first, retry = self.race(opening, opening)
        self.assertEqual(first, retry)
        topic = first['discussion_id']
        self.reject('idempotency_conflict', self.b, 'discuss', data | dict(kind='challenge'))
        response = self.a, 'reply-discussion', reply(topic)
        second, retry = self.race(response, response)
        self.assertEqual(second, retry)
        self.reject('idempotency_conflict', self.a, 'reply-discussion', reply(topic) | dict(body='changed'))
        remove = self.b, 'withdraw-discussion-post', dict(post_id=topic)
        withdrawn, retry = self.race(remove, remove)
        self.assertEqual(withdrawn, retry)
        self.reject('not_found', *remove, 'again')
        self.reject('idempotency_conflict', self.b, 'withdraw-discussion-post', dict(post_id=cited))
        self.reject('not_found', *response, 'late')
        self.reject('not_found', self.a, 'discuss', self.opening | dict(cite_post_id=topic), 'late')
        # A withdrawn opener does not silence independent replies.
        active = reply(topic, second['post_id'])
        third = self.call(self.b, 'reply-discussion', active)
        self.call(self.a, 'withdraw-article', dict(article_id=self.article))
        self.reject('not_found', *opening, 'late')
        self.reject('not_found', self.b, 'reply-discussion', active, 'late')
        self.reject('not_found', self.a, 'reply-discussion', reply(cited) | dict(cite_article_id=self.article), 'late')
        self.call(self.a, 'withdraw-discussion-post', dict(post_id=second['post_id']))
        for args, receipt in [(opening, first), (response, second), (remove, withdrawn)]:
            self.assertEqual(self.call(*args), receipt)
            self.assertNotIn('body', receipt)
            self.assertNotIn('cite_post_id', receipt)
            self.assertNotIn('cite_article_id', receipt)
        with connect(self.path, readonly=True) as db:
            rows = db.execute('''SELECT body,cite_article_id,cite_post_id,reply_to_id FROM discussion_posts
                                 WHERE discussion_id=? ORDER BY post_id''', (int(topic, 16),))
            self.assertEqual(list(map(tuple, rows)), [(None, None, None, None), (None, None, None, int(topic, 16)),
                                                     (active['body'], None, None, int(second['post_id'], 16))])
            self.assertEqual(db.execute('SELECT max(post_id) FROM discussion_posts').fetchone()[0], int(third['post_id'], 16))
        self.assert_ledger(2000)

    def test_author_report_does_not_grant_control_and_restriction_allows_withdrawal(self):
        self.call(self.c, 'join', self.invitation())
        self.appoint_appeals()
        article = self.call(self.c, 'publish-article', ARTICLE)['article_id']
        opening = self.b, 'discuss', POST | dict(article_id=article, kind='challenge')
        receipt = self.call(*opening)
        topic = receipt['discussion_id']
        self.reject('not_found', self.c, 'withdraw-discussion-post', dict(post_id=topic))
        report = self.call(self.c, 'report', dict(member_id=self.read(self.b, 'me')['member_id'], body=topic))
        decision = dict(report_id=report['report_id'], scope='social', duration_seconds=60, body='review')
        self.reject('forbidden', self.c, 'restrict', decision)
        self.reject('not_found', self.c, 'withdraw-discussion-post', dict(post_id=topic))
        self.call(self.b, 'reply-discussion', reply(topic))
        self.call(self.a, 'restrict', decision)
        self.reject('not_found', self.a, 'withdraw-discussion-post', dict(post_id=topic))
        self.reject('restricted', *opening, 'new')
        self.reject('restricted', self.b, 'reply-discussion', reply(topic), 'new')
        self.assertEqual(self.call(*opening), receipt)
        self.call(self.b, 'withdraw-discussion-post', dict(post_id=topic))
        self.assert_ledger(4000)

    def test_write_withdrawal_races_are_serial(self):
        topic = self.call(self.b, 'discuss', self.opening)['discussion_id']
        source = self.call(self.b, 'publish-article', ARTICLE)['article_id']
        cited = self.call(self.b, 'discuss', self.opening, 'other')['post_id']
        expected = 2
        for i, (op, data, remove) in enumerate([
            ('reply-discussion', reply(topic) | dict(cite_article_id=source),
             (self.b, 'withdraw-article', dict(article_id=source))),
            ('discuss', self.opening | dict(cite_post_id=cited),
             (self.b, 'withdraw-discussion-post', dict(post_id=cited), 'cited')),
            ('reply-discussion', reply(topic), (self.b, 'withdraw-discussion-post', dict(post_id=topic))),
            ('discuss', self.opening, (self.a, 'withdraw-article', dict(article_id=self.article))),
        ]):
            write = self.a, op, data, str(i)
            result, withdrawal = self.race(write, remove)
            self.assertIn('event_id', withdrawal)
            self.reject('not_found', self.a, op, data, 'late')
            if result != 'not_found':
                self.assertLess(result['event_id'], withdrawal['event_id'])
                self.assertEqual(self.call(*write), result)
                expected += 1
            with connect(self.path, readonly=True) as db:
                self.assertEqual(db.execute('SELECT count(*) FROM discussion_posts').fetchone()[0], expected)
        self.assert_ledger(2000)
