"""A choice of methods is itself a method, never a saved list of answers."""
from unittest.mock import patch

from yonder import relational
from yonder.common import digest
from .guild import GuildTest
from .test_counts import query, rows
from .test_mentions import address
from .test_questions import search
from .test_relations import pairs


class Union(GuildTest):
    def setUp(self):
        super().setUp()
        self.me = self.read(self.a, 'me')
        self.definitions = []

    def define(self, action, **args):
        text = search(action, **args)
        self.definitions.append(text)
        return address('Q', self.me | query(text), 'question_id')

    def combine(self, *refs):
        return self.define('union', members=sorted(refs))

    def request(self):
        return query(self.definitions[-1], *self.definitions[:-1])

    def page(self, **options):
        return self.read(self.a, 'answers', **self.request(), **options)

    def publish(self, actor, body):
        book = self.call(actor, 'publish-article', dict(body=body, share_with_guild=True), digest(body))
        return address('D', book, 'article_id')

    def test_tuples_supports_paging_and_counts(self):
        a, b = (self.define('search', keyword=k) for k in ('river', 'hill'))
        c = self.define('ask', sql='SELECT 作者, 文献 FROM 发表 WHERE 作者=' + address('U', self.me, 'member_id'))
        union = self.combine(a, b, c)
        self.assertFalse(rows(self.page()))
        one = self.publish(self.a, 'river hill')
        two = self.publish(self.a, 'sea')
        three = self.publish(self.b, 'river')
        four = self.publish(self.b, 'hill')
        alice = address('U', self.me, 'member_id')
        bob = address('U', self.read(self.b, 'me'), 'member_id')
        found = []
        page = self.page(page_size=1)
        while True:
            found.extend(rows(page))
            if page['next_before'] is None:
                break
            page = self.page(page_size=1, before=page['next_before'])
        self.assertCountEqual(found, [(alice, one), (alice, two), (bob, three), (bob, four)])
        self.assertEqual(rows(self.page()), found)
        proof = self.page(evidence=True, page_size=10)
        self.assertCountEqual([p['source'] for p in proof['items'] if p['bindings'] == pairs(作者=alice, 文献=one)], [a, b, c])
        self.assertCountEqual(rows(self.page(role='作者')), [(alice,), (bob,)])
        self.assertCountEqual(rows(self.page(role='作者', evidence=True)), [(alice,)] * 3 + [(bob,)] * 2)
        self.define('ask', sql=f'SELECT COUNT(*) AS n FROM {union}')
        self.assertEqual(rows(self.page()), [('4',)])
        self.define('ask', sql=f'SELECT 作者, COUNT(DISTINCT 文献) AS n FROM {union} GROUP BY 作者', bindings=pairs(作者=bob))
        self.assertEqual(rows(self.page()), [(bob, '2')])

    def test_projection_before_distinct_and_counts_as_members(self):
        whole = self.publish(self.a, 'up')
        part = whole[:-1] + ':1}'
        self.publish(self.b, whole + part + part)
        citations = self.define('ask', sql='SELECT * FROM citations')[:-1]
        selected = [citations + ':' + name + '}' for name in ('所引位置', '所引文献')]
        union = self.combine(*selected)
        self.assertEqual(self.page()['roles'], ['合并'])
        self.assertCountEqual(rows(self.page()), [(whole,), (part,)])
        self.assertCountEqual([r['source'] for r in self.page(evidence=True)['items']], [*selected, selected[0]])
        self.define('ask', sql=f'SELECT * FROM {union}', bindings=pairs(合并=whole))
        self.assertCountEqual(rows(self.page()), [(whole,), (part,)])
        counts = [self.define('ask', sql=f'SELECT COUNT(*) AS n FROM {source}') for source in (union, 'citations')]
        self.combine(*counts)
        self.assertCountEqual(rows(self.page()), [('2',), ('3',)])

    def test_program_and_evidence_grow_with_edges_not_combinations(self):
        self.publish(self.a, 'river')
        a = self.define('search', keyword='river')
        inputs = [self.combine(a, self.define('search', keyword=f'hill{i}')) for i in range(20)]
        join = ''.join(f' JOIN {q} t{i} ON t.文献=t{i}.文献' for i, q in enumerate(inputs[1:]))
        result = self.define('ask', sql=f'SELECT t.* FROM {inputs[0]} t' + join)
        for q in inputs:
            result = self.combine(result, q)
        outline = self.page(describe_only=True)['outline']
        self.assertEqual(len(outline), len(self.definitions))
        self.assertEqual(max(len(q['sources']) for q in outline), 20)
        with patch.object(relational.Plan, 'derive', autospec=True, side_effect=relational.Plan.derive) as derive:
            self.assertEqual(len(rows(self.page(evidence=True))), 2)
        self.assertEqual(len({c.args[0].query for c in derive.call_args_list}), derive.call_count)
        clock = iter([0])
        with patch.object(relational, 'monotonic', side_effect=lambda: next(clock, 10)):
            self.reject('resource_unavailable', self.a, 'answers', self.request())

    def test_definitions_do_not_carry_access(self):
        self.call(self.c, 'join', self.invitation())
        bob = self.read(self.b, 'me')['member_id']
        self.publish(self.a, 'up')
        self.publish(self.b, 'down')
        a = self.define('search', mine=True)
        b = self.define('search', keyword='dry')
        both = self.combine(a, b)
        key = dict(question_id=self.request()['question_id'])
        self.call(self.a, 'send', dict(member_id=bob, body=both, enclosures=self.definitions))
        packet = self.read(self.b, 'question', **key, with_dependencies=True)
        self.assertCountEqual(packet['dependencies'], self.definitions[:-1])
        self.reject('not_found', self.c, 'answers', key)
        self.reject('not_found', self.c, 'answers', dict(key, questions=self.definitions[-1:]))
        self.reject('invalid_reference', self.b, 'register-question', dict(definitions=self.definitions[-1:]))
        self.assertEqual(rows(self.read(self.b, 'answers', **key))[0][0], address('U', self.read(self.b, 'me'), 'member_id'))
        self.call(self.a, 'register-question', dict(definitions=self.definitions))
        self.call(self.b, 'send', dict(public=True, body=both))
        self.assertFalse(rows(self.read(self.c, 'answers', **key)))
        self.publish(self.a, 'dry')
        self.assertEqual(len(rows(self.read(self.c, 'answers', **key))), 1)

    def test_reopening_a_public_union_rechecks_the_original_even_for_evidence(self):
        work = self.call(self.a, 'publish-article', dict(body='天气', share_with_guild=True,
                         roles=[dict(name='天气', kind='text')]))
        table = address('D', work, 'article_id')
        space = self.call(self.a, 'create-space', dict(title='station'))['space_id']
        draft = self.call(self.a, 'write-draft', dict(space_id=space, body=table + "（天气：'雨'）", space_access=['read']))
        a = self.define('ask', sql=f'SELECT * FROM {table}')
        b = self.define('ask', sql=f"SELECT * FROM {table} WHERE 天气='雨'")
        self.combine(a, b)
        saved = self.call(self.a, 'register-question', dict(definitions=self.definitions))
        key = dict(question_id=saved['question_id'])
        for change, visible in [(None, False), (dict(subject='guild', permissions=['read']), True), (dict(subject='guild', permissions=[]), False)]:
            if change:
                self.call(self.a, 'draft-access', dict(change, draft_id=draft['draft_id']), str(visible))
            expected = [("'雨'",)] if visible else []
            self.assertEqual(rows(self.read(self.b, 'answers', **key)), expected)
            self.assertEqual(rows(self.read(self.b, 'answers', evidence=True, **key)), expected * 2)

    def test_missing_scope_is_not_an_empty_branch(self):
        self.call(self.c, 'join', self.invitation())
        room = self.call(self.a, 'send', dict(member_id=self.read(self.b, 'me')['member_id'], body='secret'))['room_id']
        sql = 'SELECT * FROM 发言'
        a = self.define('ask', sql=sql, scope=dict(room_id=room))
        b = self.define('ask', sql=sql)
        self.combine(a, b)
        self.assertTrue(rows(self.page()))
        self.reject('not_found', self.c, 'answers', self.request())
        self.reject('private_question', self.a, 'register-question', dict(definitions=self.definitions))

    def test_ordinary_member_reduction_and_later_alias_do_not_double_support(self):
        self.publish(self.a, 'river')
        a = self.define('ask', sql='SELECT p.* FROM 发表 p JOIN 发表 q ON p.文献=q.文献 AND p.作者=q.作者')
        b = self.define('ask', sql='SELECT * FROM 发表')
        self.combine(a, b)
        outline = self.page(describe_only=True)['outline']
        plans = [[0, 0] if len(q['sources']) == 2 else [] for q in outline]
        self.assertEqual(rows(self.page(reductions=plans)), rows(self.page()))
        self.assertEqual(len(rows(self.page(evidence=True))), 2)
        public = self.call(self.a, 'register-question', dict(definitions=self.definitions))
        proof = [dict(question_id=query(text)['question_id'], reductions=[targets], order=[0])
                 for text, targets in zip(self.definitions[:2], ([0, 0], []))]
        self.call(self.a, 'register-question', dict(proof=proof), 'merge')
        after = self.read(self.b, 'answers', question_id=public['question_id'], evidence=True)
        self.assertEqual(len(rows(after)), 1)
        self.assertEqual(after['definition'], self.definitions[-1])

    def test_contract_and_distinct_predicates(self):
        a, b, c = [self.define('search', keyword=k) for k in 'abc']
        alias = self.define('ask', sql='SELECT 作者, 文献 AS 书 FROM 发表')
        col = b[:-1] + ':作者}'
        foreign = a.replace(self.me['guild_id'], '0000000000000001')
        for members in ([a, a], sorted([a, b], reverse=True), sorted([a, col]), sorted([a, alias]),
                        sorted([col, a[:-1] + ':文献}']), sorted([col, a[:-1] + ':书}']), sorted([b, foreign])):
            self.reject('invalid_question', self.a, 'answers', query(search('union', members=members), *self.definitions))
        x, y = self.combine(a, b), self.combine(a, c)
        proof = []
        for q in (x, y):
            self.define('ask', sql=f'SELECT * FROM {q}')
            steps = self.page(describe_only=True)['outline']
            proof.append(dict(question_id=self.request()['question_id'], reductions=[[] for _ in steps], order=[0]))
        self.call(self.a, 'register-question', dict(definitions=self.definitions))
        self.reject('invalid_question', self.a, 'register-question', dict(proof=proof), 'merge')
        self.define('ask', sql=f'SELECT t.* FROM {x} t JOIN {y} u ON t.文献=u.文献 AND t.作者=u.作者')
        plans = [[] for _ in self.page(describe_only=True)['outline']]
        plans[-1] = [0, 0]
        self.reject('invalid_question', self.a, 'answers', dict(self.request(), reductions=plans))
