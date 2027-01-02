"""A definition travels neither with the sender's authority nor with the whole envelope."""
from unittest.mock import patch
from yonder import questions, store
from yonder.common import hex_id
from .guild import GuildTest
from .test_mentions import address
from .test_questions import search


def key(text):
    return hex_id(questions.identity(text))


class Methods(GuildTest):
    personal = 10
    def setUp(self):
        super().setUp()
        self.call(self.c, 'join', self.invitation())
        self.peer = self.read(self.b, 'me')
        self.to = dict(member_id=self.peer['member_id'])
        self.other = dict(member_id=self.read(self.c, 'me')['member_id'])
        self.leaf = search('search', keyword='共读')
        self.query = search('ask', sql='SELECT 文献 FROM ' + self.frame('Q', self.leaf))
        self.role = self.frame('Q', self.query)[:-1] + ':文献}'
        self.form = search('command', type='send', values={'取_读物': self.role})
        self.command = self.frame('C', self.form)
        self.extra = search('people', keyword='only in the letter')
        self.content = dict(body='一起试试 ' + self.command + ' ' + self.role,
                            enclosures=[self.leaf, self.query, self.extra, self.form])

    def frame(self, kind, text):
        return address(kind, self.peer | dict(question_id=key(text)), 'question_id')

    def test_a_method_at_the_door_follows_the_live_mandate(self):
        from .test_counts import query
        room = self.call(self.a, 'create-space', {})
        gate = dict(space_id=room['space_id'])
        keyring = self.call(self.a, 'create-object')['object_id']
        self.call(self.a, 'grant-entry', dict(gate, right='grant', object_id=keyring))
        self.call(self.a, 'send', dict(self.to, object_id=keyring), 'carry')
        q = dict(query(search('ask', sql='SELECT 信件 FROM 权利来信')), timeout_seconds=0)
        initial = self.read(self.b, 'wait-query', **q)
        form = search('command', type='grant-entry', values={
            '空间': address('S', room, 'space_id'), '居民': address('U', room | self.other, 'member_id')})
        envelope = dict(gate, to_right='grant', body=self.frame('C', form), enclosures=[form])
        mid = self.call(self.c, 'send', envelope)['message_id']
        lookup = dict(question_id=key(form))
        self.assertEqual(self.read(self.b, 'question', **lookup)['definition'], form)
        self.assertEqual(self.read(self.b, 'wait-query', **q, state=initial['state'])['count'], 1)
        self.assertEqual(self.read(self.b, 'inbox')['total_unread'], 0)
        self.reject('forbidden', self.c, 'enter-space', gate)
        self.call(self.b, 'block', self.other)
        self.reject('not_found', self.b, 'question', lookup, '')
        self.reject('not_found', self.b, 'receipt', dict(event_id=mid), '')
        self.assertFalse(self.read(self.b, 'messages', to_right='grant')['items'])
        self.call(self.b, 'unblock', self.other)
        self.assertEqual(self.read(self.b, 'receipt', event_id=mid)['body'], envelope['body'])
        self.call(self.b, 'send', dict(object_id=keyring, member_id=self.alice))
        self.reject('not_found', self.b, 'question', lookup, '')
        self.reject('forbidden', self.b, 'grant-entry', gate | self.other)
        self.reject('not_found', self.b, 'original-life', dict(use_id=mid), '')
        self.call(self.a, 'make-eternal', dict(use_id=mid, cost_g=1))
        self.call(self.b, 'grant-entry', dict(space_id=self.peer['member_id'], member_id=self.alice), 'host')
        self.call(self.a, 'grant-entry', dict(gate, right='grant', via_space_id=self.peer['member_id']), 'via')
        self.assertEqual(len(self.read(self.a, 'messages', to_right='grant')['items']), 1)
        self.assertEqual(self.read(self.b, 'question', **lookup)['definition'], form)

    def test_module_spelling_is_a_byte_range_even_across_utf8_blocks(self):
        first = search('command', type='dm', values={'正文': '潮' * 200000})
        second = search('search', keyword='窗外')
        self.call(self.a, 'register-question', dict(definitions=[first, second]))
        packet = self.read(self.b, 'question', question_id=key(first), with_source=True)
        self.assertIn(first, packet['source'])
        for text in first, second:
            self.assertEqual(self.read(self.b, 'question', question_id=key(text))['definition'], text)

    def test_same_conversation_not_same_reader_or_same_bytes(self):
        first = self.call(self.a, 'send', self.to | self.content)
        source = dict(original_id=first['message_id'])
        self.reject('invalid_reference', self.a, 'send', self.to | source | dict(enclosures=[self.form]), 'again')
        self.reject('invalid_reference', self.a, 'send', self.other | source, 'again')
        self.reject('invalid_reference', self.a, 'send', self.other | dict(body=self.content['body']), 'again')
        self.reject('not_found', self.b, 'send', self.other | source)
        again = self.call(self.a, 'send', self.to | source, 'again')
        self.assertEqual(again, self.call(self.a, 'send', self.to | source, 'again'))
        third = self.call(self.a, 'send', dict(room_id=first['room_id'], original_id=again['message_id']), 'third')
        self.assertEqual(self.read(self.b, 'message', message_id=third['message_id'])['body'], self.content['body'])
        for text in self.form, self.query, self.leaf:
            self.assertEqual(self.read(self.b, 'question', question_id=key(text))['definition'], text)
            self.reject('not_found', self.c, 'question', dict(question_id=key(text)), '')
        self.assertFalse(self.read(self.b, 'answers', question_id=key(self.query))['registered'])
        result = self.read(self.b, 'question', question_id=key(self.form), with_dependencies=True)
        self.assertEqual(result['dependencies'], [self.leaf, self.query])
        query = dict(question_id=key(self.form), with_source=True)
        self.reject('not_found', self.c, 'question', query, '')
        packet = self.read(self.b, 'question', **query)
        self.assertNotIn('dependencies', packet)
        source = packet['source']
        self.assertLess(source.index(self.leaf), source.index(self.query))
        self.assertLess(source.index(self.query), source.index(self.form))
        self.assertNotIn(self.extra, source)
        self.assertTrue(source.endswith('return c' + format(int(key(self.form), 16), 'x') + ';\n'))
        with store.connect(self.path, readonly=True) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM enclosures').fetchone()[0], 4)
            self.assertFalse(db.execute('SELECT 1 FROM questions').fetchone())

    def test_no_partial_packet_or_borrowing_from_another_letter(self):
        self.call(self.a, 'send', self.to | self.content)
        self.call(self.a, 'send', self.to | dict(body=self.frame('Q', self.leaf), enclosures=[self.leaf]), 'other')
        query = dict(question_id=key(self.form), with_dependencies=True)
        with patch.object(questions, 'DEPENDENCY_BYTES', len((self.form + self.query).encode())):
            self.reject('resource_unavailable', self.b, 'question', query, '')
            self.assertEqual(self.read(self.b, 'question', question_id=key(self.form))['definition'], self.form)
        with store.connect(self.path) as db:
            db.execute('DELETE FROM enclosures WHERE question_id=? AND message_id=(SELECT message_id FROM enclosures WHERE question_id=?)',
                       (questions.identity(self.leaf), questions.identity(self.form)))
            db.commit()
        self.reject('invalid_question', self.b, 'question', query, '')

    def test_publication_is_explicit_and_does_not_lift_dependencies(self):
        first = self.call(self.a, 'send', self.to | self.content)
        source = dict(original_id=first['message_id'])
        again = self.call(self.a, 'send', self.to | source, 'again')
        article = dict(original_id=again['message_id'], share_with_guild=True)
        publish = article | dict(publish_commands=[key(self.form)])
        self.reject('invalid_reference', self.a, 'publish-article', publish)
        self.reject('not_found', self.b, 'publish-article', publish)
        self.reject('invalid_fields', self.a, 'publish-article', dict(body=self.command, share_with_guild=True,
                                                                     publish_commands=[key(self.form)]))
        self.reject('invalid_reference', self.b, 'send', self.other | dict(body=self.command))
        self.reject('not_found', self.c, 'question', dict(question_id=key(self.form)), '')
        self.call(self.a, 'register-question', dict(definitions=[self.leaf, self.query]))
        self.reject('invalid_reference', self.a, 'publish-article', article)
        self.reject('invalid_reference', self.a, 'publish-article', article | dict(publish_commands=[key(self.extra)]))
        self.reject('invalid_reference', self.a, 'publish-article', article | dict(publish_commands=[key(self.form), key(self.extra)]))
        self.reject('not_found', self.c, 'question', dict(question_id=key(self.form)), '')
        work = self.call(self.a, 'publish-article', publish)
        self.assertEqual(work['published_commands'], [key(self.form)])
        self.assertEqual(work, self.call(self.a, 'publish-article', publish))
        self.reject('idempotency_conflict', self.a, 'publish-article', article)
        page = self.read(self.c, 'article', article_id=work['article_id'])
        self.assertEqual(page['body'], self.content['body'])
        for private in first['message_id'], again['message_id'], first['room_id'], self.peer['member_id']:
            self.assertNotIn(private, str(page))
        self.reject('not_found', self.c, 'question', dict(question_id=key(self.extra)), '')
        self.assertEqual([x['event_id'] for x in self.read(self.c, 'uses', event_id=work['article_id'])['items']], [work['article_id']])
        for text in self.form, self.query, self.leaf:
            method = self.read(self.c, 'question', question_id=key(text))
            self.assertEqual(method['definition'], text)
            self.assertNotIn('enclosed', method)
        self.assertTrue(self.read(self.c, 'answers', question_id=key(self.query))['registered'])
        result = self.read(self.c, 'question', question_id=key(self.form), with_dependencies=True)
        self.assertEqual(result['dependencies'], [self.leaf, self.query])
        self.reject('invalid_question', self.c, 'answers', dict(question_id=key(self.form)), '')
        for kind, wrong in [('Q', self.form), ('C', self.query)]:
            self.reject('invalid_reference', self.b, 'send', dict(public=True, body=self.frame(kind, wrong)))
        self.call(self.b, 'send', self.other | dict(body='试一下 ' + self.command))
        space = self.call(self.a, 'create-space')['space_id']
        self.call(self.a, 'send', dict(space_id=space, original_id=work['article_id']), 'space')
        self.assert_ledger(1000)

    def test_space_reuse_includes_newcomers(self):
        scope = dict(space_id=self.call(self.a, 'create-space')['space_id'])
        first = self.call(self.a, 'send', dict(scope, **self.content))
        source = dict(scope, original_id=first['message_id'])
        self.call(self.a, 'send', source, 'same')
        self.call(self.a, 'send', dict(source, enclosures=[self.extra]), 'extra')
        self.call(self.a, 'grant-entry', scope | self.to)
        self.call(self.b, 'enter-space', scope)
        self.call(self.a, 'send', source, 'late')
        self.assertTrue(self.read(self.b, 'question', question_id=key(self.form))['enclosed'])

    def test_fresh_enclosures_belong_to_the_new_audience(self):
        first = self.call(self.a, 'send', dict(public=True, body='附上这次的做法'))
        source = dict(original_id=first['message_id'])
        form = search('command', type='send', values={'正文': '新的附件'})
        self.call(self.a, 'send', self.to | source | dict(enclosures=[form]), 'extra')
        self.assertEqual(self.read(self.b, 'question', question_id=key(form))['definition'], form)
        self.call(self.a, 'send', self.other | source, 'another')
        self.reject('not_found', self.c, 'question', dict(question_id=key(form)), '')

    def test_private_input_cannot_be_hidden_behind_a_command(self):
        first = self.call(self.a, 'send', self.to | self.content)
        private = address('M', first, 'message_id')
        for value in (private, self.role, self.command):
            form = search('command', type='send', values={'正文': value})
            packet = dict(body=self.frame('C', form), enclosures=[form])
            if value == private:
                self.call(self.a, 'send', self.other | packet, 'address')
                self.reject('not_found', self.c, 'message', dict(message_id=first['message_id']))
            else:
                self.reject('invalid_reference', self.a, 'send', self.other | packet, 'private')
        new = search('command', type='send', values={'正文': '橙皮可以改写'})
        self.call(self.b, 'send', self.other | dict(body=self.frame('C', new), enclosures=[new]))
        self.assertEqual(self.read(self.c, 'question', question_id=key(new))['definition'], new)
        self.reject('not_found', self.c, 'question', dict(question_id=key(self.form)), '')
