"""Count records, values or answers. None of those choices confers access."""
from yonder import questions
from yonder.common import hex_id
from .guild import GuildTest
from .test_mentions import address
from .test_questions import search
from .test_relations import pairs


def query(text, *deps):
    return dict(question_id=hex_id(questions.identity(text)), questions=[*deps, text])


def rows(page):
    return [tuple(binding['value'] for binding in item['bindings']) for item in page['items']]


class Counts(GuildTest):
    personal = 10
    def ask(self, sql, *deps, **options):
        return self.read(self.b, 'answers', **query(search('ask', sql=sql), *deps), **options)

    def publish(self, actor, body, key):
        book = self.call(actor, 'publish-article', dict(body=body, share_with_guild=True), key)
        return address('D', book, 'article_id')

    def test_ordered_witnesses_and_extrema_are_typed_and_composable(self):
        book = self.call(self.a, 'publish-article', dict(body='时刻', share_with_guild=True, roles=[
            dict(name='人', kind='text'), dict(name='数', kind='number'), dict(name='时间', kind='time')]))
        table = address('D', book, 'article_id')
        for n, (speaker, number, fraction) in enumerate([('甲', '-2', ''), ('乙', '10', '.1'), ('甲', '2', '.01')]):
            stamp = f"TIMESTAMP '2030-01-02T00:00:00{fraction}Z'"
            self.call(self.a, 'send', dict(public=True, body=f"{table}（人：'{speaker}'，数：{number}，时间：{stamp}）"), str(n))
        sql = f'SELECT 人 FROM {table} WHERE 数>=2 AND 数<>3 ORDER BY 时间 DESC LIMIT 1'
        self.assertEqual(rows(self.ask(sql)), [("'乙'",)])
        best = self.call(self.a, 'register-question', dict(definitions=[search('ask', sql=sql)]))
        self.assertEqual(rows(self.ask('SELECT 人 FROM ' + address('Q', best, 'question_id'))), [("'乙'",)])
        group = f'SELECT 人, MAX(数) AS 高, MIN(数) AS 低 FROM {table} GROUP BY 人 ORDER BY 高 DESC'
        page = self.ask(group, page_size=1)
        self.assertEqual(rows(page), [("'乙'", '10', '10')])
        self.assertEqual(rows(self.ask(group, before=page['next_before'], evidence=True)), [("'甲'", '2', '-2')])
        self.assertEqual(rows(self.ask(f'SELECT MAX(数) AS 高 FROM {table} WHERE 数 < -2')), [])
        self.assertEqual(rows(self.ask(f"SELECT 数 FROM {table} WHERE 时间 < TIMESTAMP '2030-01-02T00:00:00.01Z'")), [('-2',)])

    def test_same_citations_opposite_rankings_and_a_follow_up_question(self):
        sea = self.publish(self.a, 'Sea', 'sea')
        hill = self.publish(self.a, 'Hill', 'hill')
        self.publish(self.a, sea + hill * 23, 'first')
        self.publish(self.b, sea, 'second')
        sql = ('SELECT c.所引文献 AS 书, COUNT(DISTINCT p.作者) AS 数 FROM citations c '
               'JOIN 发表 p ON p.文献=c.文献 GROUP BY c.所引文献')
        text = search('ask', sql=sql)
        people = self.call(self.a, 'register-question', dict(definitions=[text]))
        key = dict(question_id=people['question_id'])
        original = self.read(self.b, 'question', **key)
        self.assertEqual(original['definition'], text)
        changed = search('ask', sql=sql.replace('DISTINCT p.作者', '*'))
        mentions = self.call(self.b, 'register-question', dict(definitions=[changed]))
        a, b = (address('Q', q, 'question_id') for q in (people, mentions))
        page = self.read(self.b, 'answers', **key, page_size=1, evidence=True)
        self.assertEqual(page['columns'], [dict(name='书', kind='D'), dict(name='数', kind='number')])
        self.assertEqual(page['items'], [dict(source=a, bindings=pairs(书=sea, 数='2'))])
        tail = self.read(self.b, 'answers', **key, before=page['next_before'])
        self.assertEqual(rows(tail), [(hill, '1')])
        self.assertIsNone(tail['next_before'])
        self.assertEqual(rows(self.read(self.a, 'answers', question_id=mentions['question_id'], page_size=1)), [(sea, '2')])
        compare = f'SELECT x.书, x.数 AS 人, y.数 AS 次 FROM {a} x JOIN {b} y ON x.书=y.书'
        self.assertEqual(rows(self.ask(compare)), [(sea, '2', '2'), (hill, '1', '23')])
        self.assertEqual(rows(self.ask(f'SELECT 书 FROM {a} WHERE 数=2.0')), [(sea,)])
        self.assertEqual(rows(self.ask(f'SELECT COUNT(*) AS 本 FROM {a} WHERE 数=1')), [('1',)])
        self.assertEqual(rows(self.read(self.b, 'answers', **query(search('ask', sql=sql, bindings=pairs(数='1'))))),
                         [(hill, '1')])
        bound = search('ask', sql='SELECT * FROM 发表', bindings=pairs(文献=a[:-1] + ':书}'))
        self.assertEqual(self.read(self.b, 'answers', **query(bound))['items'][0]['witnesses'], [a])

    def test_weather_observations_are_not_readings_or_people(self):
        book = self.call(self.a, 'publish-article', dict(body='观测', share_with_guild=True, roles=[
            dict(name='地点', kind='text'), dict(name='温度', kind='number'), dict(name='记录者', kind='U')]))
        table = address('D', book, 'article_id')
        for i, (actor, place, value) in enumerate([(self.a, '湖', '2.0'), (self.a, '湖', '2'),
                                                   (self.b, '湖', '2'), (self.b, '谷', '3')]):
            person = address('U', self.read(actor, 'me'), 'member_id')
            body = f"{table}（地点：'{place}'，温度：{value}，记录者：{person}）"
            self.call(actor, 'send', dict(public=True, body=body), str(i))
        sql = (f'SELECT 地点, COUNT(*) AS 次, COUNT(DISTINCT 温度) AS 度, '
               f'COUNT(DISTINCT 记录者) AS 人 FROM {table} GROUP BY 地点')
        result = self.ask(sql, evidence=True)
        self.assertEqual(rows(result), [("'湖'", '3', '1', '2'), ("'谷'", '1', '1', '1')])
        stage = result['outline'][0]
        self.assertEqual((stage['group_by'], stage['counts'], stage['head']), ([0], [None, 1, 2], [0, 3, 4, 5]))
        self.assertEqual(rows(self.ask(sql, role='度')), [('1',)])
        grouped = self.ask(f'SELECT 地点, 记录者, COUNT(*) AS 次 FROM {table} GROUP BY 地点, 记录者')
        self.assertEqual(sorted(r[-1] for r in rows(grouped)), ['1', '1', '2'])
        # A recorded role needn't be the declarant. Count actual declarations or their sources via bindings.
        self.assertEqual(rows(self.ask('SELECT COUNT(DISTINCT 记录) AS 次, COUNT(DISTINCT 声明者) AS 人 '
                                       f'FROM bindings WHERE 关系={table}')), [('4', '2')])
        readings = self.ask(f'SELECT 地点, 温度 FROM {table}')
        q = address('Q', readings, 'question_id')
        self.assertEqual(rows(self.ask(f'SELECT COUNT(*) AS 读数 FROM {q}', readings['definition'])), [('2',)])

    def test_empty_and_withdrawn_inputs_never_leave_groups_or_proofs(self):
        book = self.call(self.a, 'publish-article', dict(body='天气', share_with_guild=True, roles=[dict(name='天气', kind='text')]))
        table = address('D', book, 'article_id')
        total = f'SELECT COUNT(*) AS n, COUNT(DISTINCT 天气) AS d FROM {table}'
        groups = f'SELECT 天气, COUNT(*) AS n FROM {table} GROUP BY 天气'
        note = self.call(self.a, 'send', dict(member_id=self.read(self.b, 'me')['member_id'], body=table + "（天气：'雨'）"))
        private = search('ask', sql=total, scope=dict(room_id=note['room_id']))
        self.assertEqual(rows(self.read(self.b, 'answers', **query(private))), [('1', '1')])
        self.call(self.c, 'join', self.invitation())
        self.reject('not_found', self.c, 'answers', query(private))
        self.reject('private_question', self.a, 'register-question', dict(definitions=[private]))
        space = self.call(self.a, 'create-space', dict(title='station'))['space_id']
        draft = self.call(self.a, 'write-draft', dict(space_id=space, body=table + "（天气：'雪'）",
                                                      space_access=['read']))
        saved = self.call(self.a, 'register-question', dict(definitions=[search('ask', sql=groups)]), 'public')
        key = dict(question_id=saved['question_id'], page_size=1, evidence=True)
        for change, expected in [(None, []), (dict(subject='guild', permissions=['read']), [("'雪'", '1')])]:
            if change:
                self.call(self.a, 'draft-access', dict(change, draft_id=draft['draft_id']), str(bool(expected)))
            page = self.read(self.b, 'answers', **key)
            self.assertEqual((rows(page), page['next_before']), (expected, None))
            result = self.ask(total, evidence=True)
            n = str(len(expected))
            self.assertEqual(result['items'], [dict(source=address('Q', result, 'question_id'), bindings=pairs(n=n, d=n))])

    def test_all_pages_of_a_search_and_no_derivation_multiplication_across_q(self):
        for i in range(23):
            self.publish(self.a, 'fog', str(i))
        books = search('search', keyword='fog')
        q = address('Q', self.read(self.a, 'me') | query(books), 'question_id')
        result = self.ask(f'SELECT COUNT(*) AS 本, COUNT(DISTINCT 作者) AS 人 FROM {q}', books, page_size=1)
        self.assertEqual(rows(result), [('23', '1')])
        joined = f'FROM {q} x JOIN {q} y ON x.作者=y.作者'
        self.assertEqual(rows(self.ask('SELECT COUNT(*) AS n ' + joined, books)), [('529',)])
        authors = self.ask('SELECT x.作者 ' + joined, books)
        people = address('Q', authors, 'question_id')
        self.assertEqual(rows(self.ask(f'SELECT COUNT(*) AS n FROM {people}', authors['definition'], books)), [('1',)])

    def test_two_counts_can_restrict_the_same_mention_index_differently(self):
        first = self.publish(self.a, 'one', 'one')
        second = self.publish(self.b, 'two', 'two')
        self.publish(self.a, first + second + second, 'both')
        counts = [self.ask(f'SELECT COUNT(*) AS n FROM 提及 WHERE 目标={target}')
                  for target in (first, second)]
        x, y = (address('Q', q, 'question_id') for q in counts)
        both = self.ask(f'SELECT a.n AS 一, b.n AS 二 FROM {x} a JOIN {y} b ON a.n=a.n',
                        *(q['definition'] for q in counts))
        self.assertEqual(rows(both), [('1', '2')])

    def test_counts_are_not_conjunctive_proofs_or_an_sql_escape(self):
        for sql in ['SELECT count(角色) AS n FROM roles', 'SELECT 关系, COUNT(*) AS n FROM roles',
                    'SELECT COUNT(*) AS n FROM roles GROUP BY n', 'SELECT COUNT(*) AS n FROM events',
                    'SELECT COUNT(*) AS n FROM roles; DELETE FROM roles', 'SELECT 角色 FROM roles GROUP BY 角色',
                    'SELECT COUNT(*) AS n FROM roles WHERE 关系 IN (SELECT 关系 FROM roles)',
                    'SELECT 序号 FROM roles WHERE 序号 IN (SELECT COUNT(*) AS n FROM roles)',
                    'SELECT COUNT(*) AS n, COUNT(DISTINCT 角色) AS n FROM roles',
                    'SELECT COUNT(DISTINCT random()) AS n FROM roles']:
            self.reject('invalid_question', self.b, 'answers', query(search('ask', sql=sql)))
        # Existing identifiers are not reserved by the new syntax.
        self.call(self.a, 'publish-article', dict(body='名字', share_with_guild=True, roles=[dict(name='字', kind='text')]))
        self.assertTrue(self.ask('SELECT count.角色 AS count FROM roles count')['items'])
        sides = []
        for number, what in enumerate(['*', 'DISTINCT 关系']):
            text = search('ask', sql=f'SELECT COUNT({what}) AS n FROM roles')
            q = self.call(self.a, 'register-question', dict(definitions=[text]), str(number))
            outer = search('ask', sql=f"SELECT * FROM {address('Q', q, 'question_id')}")
            wrapped = self.call(self.a, 'register-question', dict(definitions=[outer]), f'wrap{number}')
            key = dict(question_id=wrapped['question_id'])
            program = self.read(self.b, 'answers', **key, describe_only=True)['outline']
            plans = [[] for _ in program]
            sides.append(dict(key, reductions=plans, order=[0]))
            self.reject('invalid_question', self.b, 'answers', dict(key, reductions=[[0], *plans[1:]]))
        self.reject('invalid_question', self.b, 'register-question', dict(proof=sides))
