"""Opt-in sharing, search isolation, stable citations and withdrawal."""

from tests.contracts import DURATION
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
        task = self.call(self.a, 'post', POST | DURATION)['task_id']
        take = {'task_id': task, 'version': 1} | DURATION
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
            self.reject('not_found', self.b, 'read-answer', {'answer_id': source})
        self.assertFalse(self.call(self.a, 'search', {'before': 0})['items'])
        self.call(self.b, 'publish-article', ARTICLE)
        self.call(self.c, 'join', self.invitation())
        for actor in (self.b, self.c):
            for keyword in ('私密', '公屏', '自述', POST['title']):
                result = self.call(actor, 'search', {'before': 0, 'keyword': keyword})
                self.assertEqual(result['items'], [])
                self.assertIsNone(result['next_before'])
                self.assertFalse(self.call(actor, 'questions', {'before': 0, 'keyword': keyword})['items'])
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
        self.assertEqual(hit['cite_status'], 'none')
        self.assertEqual(hit['article_id'], ref['article_id'])
        self.assertFalse(self.call(self.c, 'search', {'before': 0, 'mine': True})['items'])
        follow = {'title': '例题', 'body': '零点加八小时是早上八点。',
                  'share_with_guild': True, 'cite_id': hit['article_id']}
        reply = self.call(self.c, 'publish-article', follow)
        follow_ref = {'article_id': reply['article_id']}
        self.assertEqual(self.call(self.a, 'article', follow_ref)['cite_status'], 'published')
        self.assertEqual(self.call(self.a, 'search', {'before': 0})['items'][0]['cite_status'], 'published')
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
        remaining, = self.call(self.a, 'search', {'before': 0})['items']
        self.assertEqual(remaining['cite_status'], 'withdrawn')
        article = self.call(self.a, 'article', follow_ref)
        self.assertEqual(article['cite_status'], 'withdrawn')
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

    def test_question_consent_and_choice_bound_to_asker_and_question(self):
        self.reject('unauthorized', self.c, 'questions', {'before': 0})
        self.reject('invalid_fields', self.b, 'ask', {'title': 'x', 'body': 'details'})
        self.reject('invalid_fields', self.b, 'ask', ARTICLE | {'share_with_guild': False})
        self.reject('invalid_text', self.b, 'ask', ARTICLE | {'body': ' '})
        self.reject('invalid_fields', self.b, 'ask', ARTICLE | {'attempt_id': 'a' * 32})
        ask = (self.b, 'ask', ARTICLE)
        asked, replay = self.race(ask, ask)
        self.assertEqual(asked, replay)
        self.assertNotIn('body', asked)
        ref = {'question_id': asked['question_id']}
        self.reject('unauthorized', self.c, 'question', ref | {'before': 0})
        self.call(self.c, 'join', self.invitation())
        self.assertEqual(self.call(self.a, 'lobby')['questions'], {'unanswered': 1, 'pending': 0})
        data = ref | {'body': '10:00', 'share_with_guild': True}
        self.reject('invalid_fields', self.a, 'answer', data | {'share_with_guild': 1})
        self.reject('forbidden', self.b, 'answer', data)
        self.reject('not_found', self.a, 'answer', data | {'cite_id': ref['question_id']})
        source = self.call(self.a, 'publish-article', ARTICLE)['article_id']
        answer = (self.a, 'answer', data | {'cite_id': source})
        first, retry = self.race(answer, answer)
        self.assertEqual(first, retry)
        self.call(self.a, 'withdraw-article', {'article_id': source})
        self.reject('not_found', *answer, 'late')
        second = self.call(self.c, 'answer', data | {'body': '另一解'})
        self.assertEqual(self.call(self.a, 'lobby')['questions'], {'unanswered': 0, 'pending': 0})
        self.assertEqual(self.call(self.b, 'lobby')['questions'], {'unanswered': 0, 'pending': 1})
        self.assertFalse(self.call(self.a, 'questions', {'before': 0, 'pending': True})['items'])
        other = self.call(self.b, 'ask', ARTICLE, 'other')['question_id']
        choice = ref | {'answer_id': first['answer_id']}
        self.reject('not_found', self.b, 'choose-answer', choice | {'question_id': other})
        self.reject('forbidden', self.a, 'choose-answer', choice)
        choices = [(self.b, 'choose-answer', ref | {'answer_id': item['answer_id']}, str(i))
                   for i, item in enumerate((first, second))]
        results = self.race(*choices)
        self.assertEqual(results.count('state_changed'), 1)
        winner = 1 - results.index('state_changed')
        self.assertEqual(self.call(*choices[winner]), results[winner])
        self.assertEqual(self.call(*answer), first)
        self.reject('idempotency_conflict', self.a, 'answer', data)
        self.reject('state_changed', self.a, 'answer', data, 'late')
        detail = self.call(self.c, 'question', ref | {'before': 0})
        self.assertEqual(detail['chosen']['answer_id'], results[winner]['chosen_id'])
        answers = [detail['chosen'], *detail['items']]
        self.assertCountEqual([a['cite_id'] for a in answers], [source, None])
        self.assertEqual({a['cite_id']: a['cite_status'] for a in answers}, {source: 'withdrawn', None: 'none'})
        self.assertEqual(self.call(self.b, 'lobby')['questions'], {'unanswered': 1, 'pending': 0})
        self.assertFalse(self.call(self.c, 'search', {'before': 0})['items'])
        self.assert_ledger(3000)

    def test_question_and_answer_pagination_search_and_pinning(self):
        ids = [self.call(self.a, 'ask', ARTICLE, str(i))['question_id'] for i in range(21)]
        filters = {'before': 0, 'mine': True, 'keyword': 'utc'}
        page = self.call(self.a, 'questions', filters)
        self.assertEqual([q['question_id'] for q in page['items']], ids[:0:-1])
        rest = self.call(self.a, 'questions', filters | {'before': page['next_before']})
        self.assertEqual(rest['items'][0]['question_id'], ids[0])
        self.assertFalse(self.call(self.b, 'questions', filters)['items'])
        ref = {'question_id': ids[0]}
        data = ref | {'body': 'test%_match', 'share_with_guild': True}
        answers = [self.call(self.b, 'answer', data, str(i))['answer_id'] for i in range(22)]
        hit, = self.call(self.a, 'questions', {'before': 0, 'keyword': '%_MATCH', 'pending': True})['items']
        self.assertEqual(hit['answer_count'], 22)
        self.assertFalse(self.call(self.b, 'questions', {'before': 0, 'keyword': 'test_match'})['items'])
        self.assertEqual(hit['matched_answer_id'], answers[-1])
        self.assertEqual(hit['matched_cite_status'], 'none')
        self.call(self.b, 'answer', ref | {'body': 'not a match', 'share_with_guild': True}, 'extra')
        self.call(self.a, 'choose-answer', ref | {'answer_id': answers[0]})
        ref['keyword'] = '%_MATCH'
        page = self.call(self.b, 'question', ref | {'before': 0})
        self.assertEqual(page['chosen']['answer_id'], answers[0])
        self.assertEqual([a['answer_id'] for a in page['items']], answers[:1:-1])
        more = self.call(self.b, 'question', ref | {'before': page['next_before']})
        self.assertEqual([a['answer_id'] for a in more['items']], [answers[1]])
        self.assertIsNone(more['next_before'])

    def test_older_answer_found_without_unrelated_pages_or_source_text(self):
        source = self.call(self.b, 'publish-article', ARTICLE)['article_id']
        question = self.call(self.a, 'ask', ARTICLE | {'title': '分班', 'body': '前' * 150 + '哪天？'})
        ref = {'question_id': question['question_id']}
        data = ref | {'share_with_guild': True}
        body = '前' * 200 + '蓝钟100%_UTC' + '后' * 200
        old = self.call(self.b, 'answer', data | {'body': body, 'cite_id': source})
        exact = {'answer_id': old['answer_id']}
        self.reject('unauthorized', self.c, 'read-answer', exact)
        self.reject('invalid_text', self.a, 'read-answer', {'answer_id': old['answer_id'][:8]})
        self.reject('invalid_fields', self.a, 'read-answer', exact | ref)
        for wrong in (ref['question_id'], source):
            self.reject('not_found', self.a, 'read-answer', {'answer_id': wrong})
        opened = self.call(self.a, 'read-answer', exact)
        self.assertIsNone(opened['chosen_id'])
        self.assertEqual(opened['answer']['cite_status'], 'published')
        for i in range(21):
            newest = self.call(self.b, 'answer', data | {'body': '另一解'}, str(i))
        self.call(self.a, 'choose-answer', ref | {'answer_id': newest['answer_id']})
        self.call(self.b, 'withdraw-article', {'article_id': source})
        query = {'before': 0, 'keyword': '蓝钟100%_utc'}
        self.reject('unauthorized', self.c, 'question', ref | query)
        self.call(self.c, 'join', self.invitation())
        hit, = self.call(self.c, 'questions', query)['items']
        self.assertEqual(hit['matched_answer_id'], old['answer_id'])
        self.assertEqual(hit['matched_cite_status'], 'withdrawn')
        self.assertEqual(hit['answer_count'], 22)
        self.assertIn('蓝钟100%_UTC', hit['excerpt'])
        self.assertLessEqual(len(hit['excerpt']), 120)
        detail = self.call(self.c, 'question', ref | query)
        self.assertIsNone(detail['chosen'])
        self.assertEqual(detail['chosen_id'], newest['answer_id'])
        self.assertIsNone(detail['next_before'])
        item, = detail['items']
        self.assertEqual((item['answer_id'], item['body'], item['cite_id']), (hit['matched_answer_id'], body, source))
        self.assertEqual(item['cite_status'], 'withdrawn')
        self.assertNotIn(ARTICLE['body'], str(detail))
        # The old answer is off the first page. Its ID resolves the original question,
        # not the new choice, the previously live article or any other answer.
        first = self.call(self.c, 'question', ref | {'before': 0})
        self.assertNotIn(body, str(first))
        reread = self.call(self.c, 'read-answer', exact)
        post = {k: v for k, v in detail.items() if k not in ('chosen', 'items', 'next_before')}
        self.assertEqual(reread, post | {'answer': item})
        self.assertEqual(self.call(self.c, 'read-answer', {'answer_id': newest['answer_id']}),
                         post | {'answer': first['chosen']})
        self.reject('not_found', self.c, 'article', {'article_id': source})
        text_hit, = self.call(self.c, 'questions', {'before': 0, 'keyword': '哪天'})['items']
        self.assertIsNone(text_hit['matched_answer_id'])
        self.assertIsNone(text_hit['matched_cite_status'])
        self.assertIn('哪天', text_hit['excerpt'])
        for bad in (' ', 'a' * 65):
            self.reject('invalid_text', self.c, 'question', ref | {'before': 0, 'keyword': bad})
        self.assertFalse(self.call(self.c, 'question', ref | {'before': 0, 'keyword': '100_utc'})['items'])
