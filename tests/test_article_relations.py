"""Direct publication links and private revision notices in isolated guilds."""

from tests.guild import GuildTest, key_hash


ORIGINAL = dict(title='原文独有标题', body='原文独有正文', share_with_guild=True)
NEW = dict(title='新文独有标题', body='新文独有正文', share_with_guild=True)


class ArticleRelations(GuildTest):
    def setUp(self):
        super().setUp()
        self.original = self.call(self.a, 'publish-article', ORIGINAL)['article_id']
        self.ref = dict(article_id=self.original)
        self.citation = NEW | dict(cite_id=self.original)
        self.revision = self.citation | dict(relation='revision')
        self.response = self.citation | dict(relation='response')

    def links(self, article, before=0):
        return self.read(self.b, 'article-relations', article_id=article, before=before)

    def updates(self, member, before=0):
        return self.read(member, 'revision-updates', before=before)

    def test_draft_only_links_visible_post_on_its_own_article(self):
        other = self.call(self.a, 'publish-article', NEW, 'other')['article_id']
        topic = self.call(self.a, 'discuss', self.ref | dict(body='opening', share_with_guild=True))['post_id']
        data = dict(discussion_id=topic, reply_to_id=topic, cite_article_id=other, cite_post_id=topic,
                    body='private-to-the-post', share_with_guild=True)
        post = self.call(self.a, 'reply-discussion', data)['post_id']
        self.reject('unauthorized', self.c, 'article-draft', dict(post_id=post))
        draft = self.read(self.b, 'article-draft', post_id=post)
        self.assertEqual(set(draft) - {'currency', 'guild_id', 'node_id', 'policy'}, {'cite_id', 'cite_post_id'})
        self.assertEqual((draft['cite_id'], draft['cite_post_id']), (self.original, post))
        draft = dict(cite_id=self.original, cite_post_id=post)
        self.assertFalse(self.links(self.original)['items'])
        publication = NEW | draft
        for invalid in [NEW | dict(cite_post_id=post), publication | dict(cite_id=other),
                        publication | dict(share_with_guild=False), draft]:
            self.reject('invalid_fields', self.b, 'publish-article', invalid)
        self.reject('forbidden', self.b, 'publish-article', publication | dict(relation='revision'))
        self.reject('not_found', self.b, 'publish-article', publication | dict(cite_post_id=other))
        publish = self.b, 'publish-article', publication, 'notes'
        receipt = self.call(*publish)
        article = receipt['article_id']
        self.assertEqual(receipt['cite_post_id'], post)
        self.reject('idempotency_conflict', self.b, 'publish-article', publication | dict(cite_post_id=topic), 'notes')
        backlink, = self.links(self.original)['items']
        self.assertEqual((backlink['cite_post_id'], backlink['cite_post_status']), (post, 'published'))
        self.assertNotIn(data['body'], str(backlink))
        self.assertEqual(self.read(self.a, 'article', article_id=article)['cite_post_status'], 'published')
        self.call(self.a, 'withdraw-article', self.ref)
        self.assertEqual(self.links(article)['cite_post_status'], 'published')
        self.reject('not_found', self.b, 'article-draft', dict(post_id=post))
        self.reject('not_found', self.b, 'publish-article', publication, 'late')
        self.call(self.a, 'withdraw-discussion-post', dict(post_id=post))
        for item in [self.links(article), self.read(self.a, 'article', article_id=article)]:
            self.assertEqual((item['cite_post_id'], item['cite_post_status']), (post, 'withdrawn'))
            self.assertNotIn(data['body'], str(item))
        self.assertNotIn(data['body'], str(receipt))
        self.assertEqual(self.call(*publish), receipt)
        self.call(self.b, 'withdraw-article', dict(article_id=article))
        self.assert_ledger(2000)

    def test_post_withdrawal_after_preview_races_publication(self):
        post = self.call(self.a, 'discuss', self.ref | dict(body='example', share_with_guild=True))['post_id']
        draft = self.read(self.b, 'article-draft', post_id=post)
        publish = self.b, 'publish-article', NEW | dict(cite_id=draft['cite_id'], cite_post_id=draft['cite_post_id'])
        result, _ = self.race(publish, (self.a, 'withdraw-discussion-post', dict(post_id=post)))
        self.reject('not_found', *publish, 'late')
        self.reject('not_found', self.b, 'article-draft', dict(post_id=post))
        if result == 'not_found':
            self.assertFalse(self.links(self.original)['items'])
        else:
            self.assertEqual(self.call(*publish), result)
            self.assertEqual(self.links(result['article_id'])['cite_post_status'], 'withdrawn')
        self.assert_ledger(2000)

    def test_only_current_source_author_can_revise_and_only_other_members_respond(self):
        page = self.ref | dict(before=0)
        self.reject('unauthorized', self.c, 'article-relations', page)
        self.reject('unauthorized', self.c, 'publish-article', self.response)
        self.reject('forbidden', self.b, 'publish-article', self.revision)
        self.reject('forbidden', self.a, 'publish-article', self.response, 'self')
        self.reject('invalid_fields', self.b, 'publish-article', self.response | dict(share_with_guild=False))
        self.reject('invalid_fields', self.b, 'publish-article', NEW | dict(relation='response'))
        self.reject('invalid_fields', self.b, 'publish-article', self.response | dict(relation='errata'))
        self.reject('invalid_fields', self.b, 'publish-article', self.response | dict(author=self.original))
        question = self.call(self.b, 'ask', NEW)['question_id']
        self.reject('not_found', self.b, 'publish-article', self.response | dict(cite_id=question))
        self.reject('not_found', self.b, 'article-relations', dict(article_id=question, before=0))
        self.assertEqual(self.links(self.original)['items'], [])

        # B publishes without A doing anything. Rotating A's key does not change authorship.
        reply = self.call(self.b, 'publish-article', self.response)['article_id']
        self.reject('idempotency_conflict', self.b, 'publish-article', self.citation)
        current = key_hash()
        self.call(self.a, 'rotate', dict(credential_id=self.read(self.a, 'me')['credential_id'], new_key_hash=current))
        self.reject('unauthorized', self.a, 'publish-article', self.revision, 'new')
        revision = self.call(current, 'publish-article', self.revision, 'new')['article_id']
        author = self.read(current, 'me')['member_id']
        other = self.read(self.b, 'me')['member_id']
        reverse = self.links(self.original)
        self.assertIsNone(reverse['relation'])
        self.assertEqual([(i['article_id'], i['relation'], i['author']) for i in reverse['items']],
                         [(revision, 'revision', author), (reply, 'response', other)])
        self.assertNotIn(NEW['body'], str(reverse))
        for article, kind in [(revision, 'revision'), (reply, 'response')]:
            link = self.links(article)
            self.assertEqual((link['relation'], link['cite_id'], link['source_author_id'], link['source_title']),
                             (kind, self.original, author, ORIGINAL['title']))
            self.assertNotIn(ORIGINAL['body'], str(link))
            self.assertEqual(self.read(self.b, 'article', article_id=article)['relation'], kind)
        self.reject('not_found', current, 'withdraw-article', dict(article_id=reply))
        self.assert_ledger(2000)

    def test_revisions_do_not_redirect_discussions_citations_or_other_revisions(self):
        topic = self.call(self.b, 'discuss', self.ref | dict(body='counterexample', share_with_guild=True))['discussion_id']
        cited = self.call(self.b, 'publish-article', self.citation)['article_id']
        self_cited = self.call(self.a, 'publish-article', self.citation, 'self')['article_id']
        revision = self.call(self.a, 'publish-article', self.revision, 'v2')['article_id']
        latest = self.call(self.a, 'publish-article', self.revision | dict(cite_id=revision), 'v3')['article_id']
        reverse = self.links(self.original)['items']
        self.assertEqual([(i['article_id'], i['relation']) for i in reverse],
                         [(revision, 'revision'), (self_cited, 'citation'), (cited, 'citation')])
        self.assertEqual(self.links(revision)['items'][0]['article_id'], latest)
        self.assertEqual(self.read(self.b, 'article', **self.ref)['body'], ORIGINAL['body'])
        self.assertEqual(self.read(self.b, 'article', article_id=cited)['cite_id'], self.original)
        self.assertEqual(self.read(self.b, 'discussion', discussion_id=topic, before=0)['article_id'], self.original)
        self.assertFalse(self.read(self.b, 'discussions', article_id=revision, before=0)['items'])
        self.call(self.a, 'withdraw-article', dict(article_id=revision))
        self.assertEqual(self.links(self.original)['items'], reverse[1:])
        self.assertEqual(self.links(latest)['cite_status'], 'withdrawn')
        self.assertEqual(self.links(latest)['cite_id'], revision)
        self.assert_ledger(2000)

    def test_delivery_snapshot_no_self_topic_or_response_notice_and_single_ack(self):
        self.call(self.c, 'join', self.invitation())
        topic = self.call(self.a, 'discuss', self.ref | dict(body='topic', share_with_guild=True))['discussion_id']
        self.call(self.c, 'watch-discussion', dict(discussion_id=topic))
        self.call(self.a, 'watch-article', self.ref)
        watch = self.call(self.b, 'watch-article', self.ref)['watch_id']
        self.call(self.c, 'publish-article', self.response)
        self.call(self.a, 'publish-article', self.citation, 'self')
        publish = self.a, 'publish-article', self.revision, 'revision'
        first, replay = self.race(publish, publish)
        self.assertEqual(first, replay)
        revision = first['article_id']
        self.assertFalse(self.updates(self.a)['items'])
        self.assertFalse(self.updates(self.c)['items'])
        self.call(self.c, 'watch-article', self.ref)
        self.call(self.b, 'drop-discussion-watch', dict(watch_id=watch))
        second = self.call(self.a, 'publish-article', self.revision, 'second')['article_id']
        self.assertEqual([r['revision_id'] for r in self.updates(self.c)['items']], [second])
        item, = self.updates(self.b)['items']
        self.assertEqual((item['revision_id'], item['cite_id'], item['cite_status']), (revision, self.original, 'published'))
        inbox = self.read(self.b, 'inbox', before=0)
        self.assertEqual((inbox['revision_unread'], inbox['discussion_unread'], inbox['total_unread']), (1, 0, 0))
        self.reject('invalid_fields', self.b, 'revision-updates', dict(before=0, member_id=self.original))
        data = dict(revision_id=revision)
        self.reject('not_found', self.c, 'mark-revision', data)
        ack = self.b, 'mark-revision', data
        self.assertEqual(self.call(*ack), self.call(*ack))
        self.reject('not_found', *ack, 'late')
        self.assertEqual(self.call(*publish), first)
        self.assertFalse(self.updates(self.b)['items'])
        self.call(self.a, 'withdraw-article', dict(article_id=second))
        self.assertFalse(self.updates(self.c)['items'])
        self.assert_ledger(3000)

    def test_source_withdrawal_hides_details_and_prevents_new_links_not_retries(self):
        self.call(self.b, 'watch-article', self.ref)
        publish = self.a, 'publish-article', self.revision, 'revision'
        receipt = self.call(*publish)
        response = self.call(self.b, 'publish-article', self.response)['article_id']
        self.call(self.a, 'withdraw-article', self.ref)
        self.reject('not_found', self.b, 'article-relations', self.ref | dict(before=0))
        self.reject('not_found', self.a, 'publish-article', self.revision, 'newer')
        self.reject('not_found', self.b, 'publish-article', self.response, 'late')
        self.assertEqual(self.call(*publish), receipt)
        notice, = self.updates(self.b)['items']
        self.assertEqual((notice['cite_status'], notice['cite_id']), ('withdrawn', self.original))
        self.assertEqual(notice['revision_id'], receipt['article_id'])
        for article in (response, receipt['article_id']):
            link = self.links(article)
            self.assertEqual((link['cite_status'], link['cite_id']), ('withdrawn', self.original))
            self.assertIsNone(link['source_author_id'])
            self.assertIsNone(link['source_title'])
            for text in (ORIGINAL['title'], ORIGINAL['body']):
                self.assertNotIn(text, str((link, receipt, notice)))
        for text in (NEW['title'], NEW['body']):
            self.assertNotIn(text, str((receipt, notice)))
        self.call(self.b, 'mark-revision', dict(revision_id=notice['revision_id']))
        self.assert_ledger(2000)

    def test_stable_id_pages_and_explicit_confirmation_at_same_time(self):
        self.call(self.b, 'watch-article', self.ref)
        ids = [self.call(self.a, 'publish-article', self.revision, str(i))['article_id'] for i in range(21)]
        first = self.links(self.original)
        notices = self.updates(self.b)
        self.assertEqual([i['article_id'] for i in first['items']], ids[:0:-1])
        self.assertEqual([i['revision_id'] for i in notices['items']], ids[:0:-1])
        self.assertEqual((first['next_before'], notices['next_before']), (ids[1], ids[1]))
        self.call(self.a, 'withdraw-article', dict(article_id=ids[1]))
        later = self.call(self.a, 'publish-article', self.revision, 'later')['article_id']
        self.call(self.b, 'mark-revision', dict(revision_id=ids[-1]))
        self.assertEqual(self.updates(self.b)['items'][0]['revision_id'], later)
        last = self.links(self.original, first['next_before'])
        remaining = self.updates(self.b, notices['next_before'])
        self.assertEqual([i['article_id'] for i in last['items']], ids[:1])
        self.assertEqual([i['revision_id'] for i in remaining['items']], ids[:1])
        self.assertIsNone(remaining['next_before'])
        self.assertIsNone(last['next_before'])
        self.assertEqual(self.read(self.b, 'inbox', before=0)['revision_unread'], 20)

    def test_concurrent_revision_and_withdrawal_commit_together_or_not_at_all(self):
        self.call(self.b, 'watch-article', self.ref)
        result, withdrawn = self.race((self.a, 'publish-article', self.revision, 'revision'),
                                      (self.a, 'withdraw-article', self.ref))
        self.assertFalse(withdrawn['published'])
        notices = self.updates(self.b)['items']
        if result == 'not_found':
            self.assertFalse(notices)
            self.assertFalse(self.read(self.b, 'search', before=0)['items'])
        else:
            self.assertEqual([i['revision_id'] for i in notices], [result['article_id']])
            self.assertEqual(self.links(result['article_id'])['cite_status'], 'withdrawn')
        self.assert_ledger(2000)
