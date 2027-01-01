"""The definition is the work a reader can open, not another public entry."""
from unittest.mock import patch

from yonder import questions, store
from yonder.common import hex_id
from .guild import GuildTest
from .test_mentions import address
from .test_questions import search
from .test_relations import pairs


def roles(**fields):
    return [dict(name=name, kind=kind) for name, kind in fields.items()]


class WorkRoles(GuildTest):
    def setUp(self):
        super().setUp()
        self.call(self.c, 'join', self.invitation())
        self.bean = self.read(self.a, 'me')
        self.moon = self.read(self.b, 'me')
        self.seats = roles(在哪里='text', 位置='number', 留给谁='U', 谁留的='U')
        self.form = f"（在哪里：'船上'，位置：3，留给谁：{address('U', self.bean, 'member_id')}，谁留的：{address('U', self.moon, 'member_id')}）"

    def ask(self, reader, sql, **options):
        text = search('ask', sql=sql, **options)
        return self.read(reader, 'answers', questions=[text], question_id=hex_id(questions.identity(text)))['items']

    def test_private_definition_and_claim_never_become_guild_dependencies(self):
        letter = self.call(self.a, 'send', dict(member_id=self.moon['member_id'], body='给谁留的位置', roles=self.seats))
        scope = dict(room_id=letter['room_id'])
        head = address('M', letter, 'message_id')
        self.assertEqual(self.read(self.b, 'message', message_id=letter['message_id'])['roles'], self.seats)
        reply = self.call(self.b, 'send', dict(scope, body=head + self.form))
        fact, = self.ask(self.a, f'SELECT * FROM {head}', scope=scope)
        self.assertEqual(fact['source'], address('M', reply, 'message_id', ':1'))
        self.assertEqual(fact['claims'][0]['author_id'], self.moon['member_id'])
        self.assertEqual(fact['claims'][0]['definition'], head)
        hit, = self.ask(self.a, f'SELECT 位置 FROM {head}', scope=scope)
        self.assertEqual(hit['bindings'], pairs(位置='3'))
        self.assertFalse(self.ask(self.c, "SELECT 关系 FROM roles WHERE 角色='谁留的'"))
        with self.assertRaisesRegex(store.Problem, 'not_found'):
            self.ask(self.c, f'SELECT * FROM {head}', scope=scope)
        with self.assertRaisesRegex(store.Problem, 'not_found'):
            self.ask(self.c, f'SELECT * FROM {head}')
        self.reject('private_question', self.a, 'register-question', dict(definitions=[search('ask', sql=f'SELECT * FROM {head}', scope=scope)]))
        self.call(self.a, 'publish-article', dict(body=head, share_with_guild=True), 'address')
        self.call(self.b, 'publish-article', dict(original_id=reply['message_id'], share_with_guild=True))
        self.assertFalse(self.ask(self.c, "SELECT 关系 FROM roles WHERE 角色='谁留的'"))
        # Choosing to print one's own text is not choosing to define a public relation.
        plain = self.call(self.a, 'publish-article', dict(original_id=letter['message_id'], share_with_guild=True))
        self.assertNotIn('roles', self.read(self.c, 'article', article_id=plain['article_id']))
        self.reject('not_found', self.c, 'message', dict(message_id=letter['message_id']), '')

    def test_same_title_new_meaning_and_a_residents_own_theory_of_influence(self):
        def publish(actor, title, body, fields, token):
            return self.call(actor, 'publish-article', dict(body=body, title=title, roles=fields, share_with_guild=True), token)

        title = '给谁留的位置'
        old = publish(self.b, title, '留给尚未登船的人。', self.seats, 'first')
        first = address('D', old, 'article_id')
        self.assertEqual(self.read(self.c, 'article', article_id=old['article_id'])['roles'], self.seats)
        with patch('yonder.parameters.STREAM_CHUNK_BYTES', 7):
            note = self.call(self.c, 'publish-article', dict(body='三号位\n\n' + first + self.form, share_with_guild=True))
        query = search('ask', sql=f'SELECT 留给谁,位置 FROM {first}')
        q = self.call(self.c, 'register-question', dict(definitions=[query]))
        revised = publish(self.a, title, '不同于' + first + '，只留到日落。', self.seats + roles(到何时='time'), 'later')
        second = address('D', revised, 'article_id')
        self.reject('invalid_relation', self.c, 'send', dict(public=True, body=second + self.form))
        self.call(self.c, 'send', dict(public=True, body=second + self.form[:-1] + "，到何时：TIMESTAMP '2030-08-01T18:00:00Z'）"))
        fact, = self.ask(self.b, f'SELECT * FROM {first}')
        self.assertEqual(fact['claims'][0]['author_id'], self.read(self.c, 'me')['member_id'])
        self.assertEqual(fact['source'], address('D', note, 'article_id', ':2'))
        self.assertEqual(self.read(self.b, 'answers', question_id=q['question_id'])['items'][0]['source'], fact['source'])
        self.assertEqual(len(self.ask(self.b, f'SELECT * FROM {second}')), 1)
        # A citation alone is not this reader's judgment of influence.
        theory = publish(self.c, '受到影响', '不是照抄。', roles(后来='D', 先前='D'), 'study')
        table = address('D', theory, 'article_id')
        sql = f'SELECT t.后来 FROM {table} t JOIN roles r ON r.关系=t.后来 WHERE t.先前={first}'
        self.assertFalse(self.ask(self.b, sql))
        note = self.call(self.c, 'send', dict(public=True, body=f'{table}（后来：{second}，先前：{first}）'), 'influence')
        hit, = self.ask(self.b, sql)
        self.assertEqual(hit['bindings'], pairs(后来=second))
        self.assertEqual(hit['claims'][0]['source'], address('M', note, 'message_id', ':1'))
        typed, = self.ask(self.a, f"SELECT 关系 FROM bindings WHERE 对象={first} AND 角色='先前'")
        self.assertEqual(typed['bindings'], pairs(关系=table))
        with store.connect(self.path, readonly=True) as db:
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_schema WHERE name IN ('relations','assertions')").fetchone())

    def test_retired_addresses_are_neither_roles_nor_frames(self):
        for kind in ('K', 'A'):
            frame = address(kind, self.bean, 'member_id')
            self.reject('invalid_fields', self.a, 'send', dict(public=True, body='test', roles=roles(谁=kind)))
            self.reject('invalid_reference', self.a, 'send', dict(public=True, body=frame))
            self.reject('invalid_reference', self.a, 'mentions', dict(targets=[frame]))
            with self.assertRaisesRegex(store.Problem, 'invalid_question'):
                self.ask(self.a, f'SELECT * FROM {frame}')
            with self.assertRaisesRegex(store.Problem, 'invalid_question'):
                self.ask(self.a, f'SELECT * FROM 提及 WHERE 目标={frame}')

    def test_claiming_a_signature_cannot_sign_a_promise(self):
        promise = self.call(self.a, 'make-promise', dict(statement='我来划船。'))
        ref = address('V', promise, 'promise_id')
        book = self.call(self.b, 'publish-article', dict(body='签署', share_with_guild=True, roles=roles(签署人='U', 承诺='V')))
        table = address('D', book, 'article_id')
        other = address('U', self.moon, 'member_id')
        self.call(self.b, 'send', dict(public=True, body=f'{table}（签署人：{other}，承诺：{ref}）'))
        claim, = self.ask(self.c, f'SELECT 签署人 FROM {table} WHERE 承诺={ref}')
        self.assertEqual(claim['bindings'], pairs(签署人=other))
        fact, = self.ask(self.c, f'SELECT 签署人 FROM 签署 WHERE 承诺={ref}')
        self.assertEqual(fact, dict(source=ref, bindings=pairs(签署人=address('U', self.bean, 'member_id'))))

    def test_only_explicit_whole_works_can_define_and_cannot_impersonate_a_guild_fact(self):
        data = dict(title='发表', body='作者：U，文献：D', share_with_guild=True)
        doc = self.call(self.a, 'publish-article', data)
        ref = address('D', doc, 'article_id')
        self.reject('invalid_fields', self.a, 'publish-article', dict(data, roles=roles(作者='U') * 2), 'bad')
        own = self.call(self.a, 'publish-article', dict(data, roles=roles(作者='U', 文献='D')), 'new')
        table = address('D', own, 'article_id')
        actor = address('U', self.moon, 'member_id')
        use = f'（作者：{actor}，文献：{ref}）'
        self.call(self.a, 'send', dict(body=ref + use + table + use, public=True))
        self.assertFalse(self.ask(self.a, f'SELECT * FROM 发表 WHERE 作者={actor}'))
        self.assertEqual(len(self.ask(self.b, f'SELECT * FROM {table}')), 1)
        for wrong in (ref, address('D', own | dict(article_id=hex_id(1)), 'article_id')):
            with self.assertRaisesRegex(store.Problem, 'not_found'):
                self.ask(self.b, f'SELECT * FROM {wrong}')
