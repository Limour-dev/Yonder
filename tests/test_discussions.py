"""Article discussion writes through authenticated service calls in isolated guilds."""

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
