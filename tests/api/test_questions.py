"""An address survives changes in answers. A question never conveys the writer's access."""
from yonder import questions, store
from yonder.common import encode, hex_id
from .guild import GuildTest
from .test_mentions import address
from .test_relations import pairs
from .queries import ask as question


def search(action, **fields):
    return encode([action, fields]).decode()


class Questions(GuildTest):
    personal = 10
    def test_shelf_matches_only_open_roles_cited_together_in_a_public_work(self):
        def form(text, token):
            q = self.call(self.a, 'register-question', dict(definitions=[text]), token)
            return address('Q', q, 'question_id')[:-1]

        def publish(title, body):
            return self.call(self.a, 'publish-article', dict(title=title, body=body, share_with_guild=True), 'publish:' + title)

        sql = 'SELECT * FROM citations'
        q = form(search('ask', sql=sql), 'citations')
        a, b = q + ':文献}', q + ':所引文献}'
        first = publish('first', f'开头\n\n这篇 {a}\n\n引用过 {b} 吗？')
        second = publish('second', f'{b} {a} {a}')
        other = form(search('search'), 'books')
        publish('different', f'{a} {a} {other}:文献}} {q}}}')
        source = address('D', first, 'article_id')
        filled = form(search('ask', sql=sql, bindings=pairs(文献=source)), 'bound')
        publish('bound', f'{filled}:文献}} {filled}:所引文献}}')
        self.call(self.a, 'send', dict(member_id=self.read(self.b, 'me')['member_id'], body=f'{a} {b}'))
        options = dict(method_inputs=['D', 'D'], page_size=1)
        page = self.read(self.b, 'search', **options)
        self.assertEqual(page['items'][0]['method_roles'], [b, a])
        tail = self.read(self.b, 'search', **options, before=page['next_before'])
        self.assertIsNone(tail['next_before'])
        only, = tail['items']
        self.assertEqual(only['method_roles'], [a, b])
        self.assertEqual(only['matched_paragraph'], 2)
        self.assertIn('这篇', only['excerpt'])
        self.assertFalse(self.read(self.b, 'search', method_inputs=['D', 'U'])['items'])
        self.assertEqual(self.read(self.b, 'search', method_inputs=['*'], keyword='bound')['items'][0]['method_roles'],
                         [filled + ':所引文献}'])
        text = search('search', method_inputs=['D', 'D'])
        answers = self.read(self.b, 'answers', questions=[text], question_id=hex_id(questions.identity(text)), role='文献')
        self.assertEqual([r['source'] for r in answers['items']], [address('D', second, 'article_id'), source])
        names = [f'书{i}' for i in range(10)]
        columns = ', '.join(f'文献 AS {name}' for name in names)
        many = form(search('ask', sql=f'SELECT {columns} FROM citations'), 'many')
        refs = [many + ':' + n + '}' for n in names]
        publish('many', ' '.join(refs))
        item, = self.read(self.b, 'search', method_inputs=['D'] * len(names))['items']
        self.assertEqual(item['method_roles'], refs)

    def test_wait_streams_rows_beyond_the_first_window(self):
        leaf = search('search', keyword='共同')
        ref = address('Q', self.read(self.b, 'me') | dict(question_id=hex_id(questions.identity(leaf))), 'question_id')
        text = search('ask', sql='SELECT 文献 FROM ' + ref + ' ' * 70000)
        request = dict(question_id=hex_id(questions.identity(text)), questions=[leaf, text], timeout_seconds=0)
        for i in range(160):
            self.call(self.a, 'publish-article', dict(title=f'共同{i}', body='文', share_with_guild=True), f'q{i}')
        baseline = self.read(self.b, 'wait-query', **request)
        self.assertEqual(baseline['count'], 160)
        same = self.read(self.b, 'wait-query', **request, state=baseline['state'])
        self.assertEqual(same['status'], 'timeout')

    def test_enclosed_question_is_not_a_public_definition(self):
        self.call(self.c, 'join', self.invitation())
        peer = self.read(self.b, 'me')
        text = search('search', keyword='private phrase')
        key = dict(question_id=hex_id(questions.identity(text)))
        frame = address('Q', peer | key, 'question_id')
        letter = dict(member_id=peer['member_id'], body=frame[:-1] + ':文献}', enclosures=[text])
        sent = self.call(self.a, 'send', letter)
        self.assertEqual(sent, self.call(self.a, 'send', letter))
        self.assertTrue(self.read(self.b, 'question', **key)['enclosed'])
        self.assertFalse(self.read(self.b, 'answers', **key)['registered'])
        for action in ('question', 'answers'):
            with self.assertRaisesRegex(store.Problem, 'not_found'):
                self.read(self.c, action, **key)
        self.reject('invalid_reference', self.b, 'send', dict(public=True, body=frame), 'public')
        self.call(self.b, 'read-chat', dict(message_ids=[sent['message_id']]))
        self.assertTrue(self.read(self.b, 'question', **key)['enclosed'])

    def test_space_question_requires_the_actual_message_audience(self):
        scope = dict(space_id=self.call(self.a, 'create-space', dict(title='Lab'))['space_id'])
        peer = self.read(self.b, 'me')
        text = search('search', keyword='sample')
        key = dict(question_id=hex_id(questions.identity(text)))
        data = dict(scope, body=address('Q', peer | key, 'question_id'), enclosures=[text])
        self.call(self.a, 'send', data)
        self.call(self.a, 'grant-entry', dict(scope, member_id=peer['member_id']))
        self.call(self.b, 'enter-space', scope)
        self.assertTrue(self.read(self.b, 'question', **key)['enclosed'])
        self.call(self.b, 'leave-space', self.departure(self.b, **scope))
        with self.assertRaisesRegex(store.Problem, 'not_found'):
            self.read(self.b, 'answers', **key)

        self.call(self.b, 'enter-space', scope, 'again')
        self.assertTrue(self.read(self.b, 'question', **key)['enclosed'])
        self.assertTrue(self.read(self.b, 'mentions', scope=scope, targets=[data['body']])['items'])

    def test_only_proven_equivalence_retires_an_address(self):
        def register(text, token):
            return self.call(self.a, 'register-question', dict(definitions=[text]), token)

        def side(q, *plans, order=(0,)):
            return dict(question_id=q['question_id'], reductions=list(plans), order=list(order))

        def merge(a, b):
            return self.call(self.b, 'register-question', dict(proof=[a, b]), 'merge')

        text = search('ask', sql='SELECT DISTINCT 关系 FROM roles')
        direct = register(text, 'simple')
        joined = search('ask', sql='SELECT b.关系 FROM roles a JOIN roles b ON a.关系=b.关系')
        wide = register(joined, 'wide')
        for index, sql in enumerate(["SELECT 关系 FROM roles WHERE 角色='x'", 'SELECT 关系 AS k FROM roles',
                                     'SELECT 关系 FROM bindings', 'SELECT 角色 AS 关系 FROM roles']):
            wrong = register(search('ask', sql=sql), str(index))
            with self.assertRaisesRegex(questions.Problem, 'invalid_question'):
                merge(side(wrong, []), side(direct, []))
        for bad in [side(wide, [0]), side(wide, [1, 0]), side(wide, [0, 0], order=[1]), side(wide, [])]:
            with self.assertRaisesRegex(questions.Problem, 'invalid_question'):
                merge(bad, side(direct, []))
        old = address('Q', wide, 'question_id')
        new = address('Q', direct, 'question_id')
        wrapped = register(search('ask', sql=f'SELECT * FROM {old}'), 'wrapped')
        note = self.call(self.a, 'publish-article', dict(body=old[:-1] + ':关系}', share_with_guild=True))
        work = self.call(self.a, 'publish-article', dict(body='问题', share_with_guild=True,
                         roles=[dict(name='题', kind='Q')]), 'method')
        table = address('D', work, 'article_id')
        self.call(self.a, 'send', dict(public=True, body=f'{table}（题：{old}）'))
        winner = direct['question_id']
        self.assertEqual(merge(side(wide, [1, 1]), side(direct, []))['question_id'], winner)
        self.assertEqual(register(joined, 'again')['question_id'], winner)
        self.assertEqual(self.read(self.a, 'article', article_id=note['article_id'])['body'], old[:-1] + ':关系}')
        for ref in [old, new]:
            role = ref[:-1] + ':关系}'
            self.assertEqual(len(self.read(self.b, 'mentions', targets=[role])['items']), 1)
            self.assertEqual(len(self.read(self.b, 'search', keyword=role)['items']), 1)
            args = question(f'SELECT * FROM {table}', bindings=pairs(题=ref))
            self.assertEqual(self.read(self.b, 'answers', **args)['items'][0]['bindings'], pairs(题=new))
        arg = dict(question_id=wide['question_id'])
        self.assertEqual(self.read(self.b, 'question', **arg)['definition'], text)
        self.assertEqual(self.read(self.b, 'answers', questions=[joined], **arg)['question_id'], winner)
        self.assertEqual(self.read(self.b, 'answers', question_id=wrapped['question_id'])['items'],
                         self.read(self.b, 'answers', **arg)['items'])
        self.call(self.b, 'send', dict(public=True, body=old[:-1] + ':关系}'))
        self.reject('invalid_reference', self.b, 'send', dict(public=True, body=old[:-1] + ':不存在}'), 'bad')
        proof = [side(wrapped, [], []), side(wide, [])]
        self.assertEqual(self.call(self.b, 'register-question', dict(proof=proof), 'fold')['question_id'], winner)
        self.assertEqual(self.read(self.a, 'question', question_id=wrapped['question_id'])['question_id'], winner)
        # A later, smaller representative must flatten even previously retired addresses.
        shorter = register(search('ask', sql='SELECT 关系 FROM roles'), 'another')
        winner = shorter['question_id']
        proof = [side(wrapped, []), side(shorter, [])]
        self.assertEqual(self.call(self.a, 'register-question', dict(proof=proof), 'third')['question_id'], winner)
        with store.connect(self.path, readonly=True) as db:
            self.assertEqual({row[0] for row in db.execute('SELECT question_id FROM question_aliases')}, {int(winner, 16)})

    def test_outline_and_verified_leaf_retractions(self):
        me = self.read(self.a, 'me')
        author = address('U', me, 'member_id')
        table = '发表'
        doc = address('D', self.call(self.b, 'publish-article', dict(body='book', share_with_guild=True)), 'article_id')

        def ask(sql, *deps, **options):
            text = search('ask', sql=sql)
            return self.read(self.a, 'answers', questions=[*deps, text], question_id=hex_id(questions.identity(text)), **options)

        direct = ask('SELECT * FROM 发表', describe_only=True)
        subset = ask(f'SELECT 作者 AS Author, 文献 FROM {table} WHERE {author} = 作者')
        q = address('Q', subset, 'question_id')
        for result in [ask(f'SELECT * FROM {q} WHERE 文献 = {doc}', subset['definition']),
                       ask(f'SELECT DISTINCT p.* FROM {table} p JOIN {table} b ON b.作者=p.作者 '
                           f'WHERE p.作者={author} AND {doc}=p.文献')]:
            self.assertEqual(result['items'], [])
            self.assertNotIn('mathematical_id', result)
        self.assertEqual(direct['outline'][0]['kinds'], ['U', 'D'])
        sql = f'SELECT 作者 FROM {table} WHERE 文献 IN (SELECT 文献 FROM {table})'
        shape, = ask(sql, describe_only=True)['outline']
        self.assertEqual(shape['equal'], [[1, 3]])
        one = ask(sql, reductions=[[0, 0]])
        self.assertEqual(one['items'], ask(f'SELECT 作者 FROM {table}')['items'])
        self.assertEqual(one['question_id'], ask(sql)['question_id'])
        self.call(self.b, 'publish-article', dict(body='another book', share_with_guild=True), 'another')
        joined = f'SELECT a.作者 FROM {table} a JOIN {table} b ON a.作者=b.作者'
        self.assertEqual(len(ask(joined, reductions=[[0, 0]])['items']), 1)
        self.assertEqual(len(ask(joined, reductions=[[0, 0]], evidence=True)['items']), 4)
        for query, proof in [(sql, [1, 1]), (sql, [0, -1]), (sql, [0, 2]), (sql, [0]),
                             (f'SELECT b.文献 FROM {table} a JOIN {table} b ON a.作者=b.作者', [0, 0]),
                             (f'SELECT a.* FROM {table} a JOIN {table} b ON a.作者=b.作者 WHERE b.文献={doc}', [0, 0]),
                             (f'SELECT a.* FROM {table} a JOIN roles b ON b.角色=b.角色', [0, 0])]:
            text = search('ask', sql=query)
            self.reject('invalid_question', self.a, 'answers', dict(questions=[text], reductions=[proof],
                        question_id=hex_id(questions.identity(text))), '')
        self.reject('not_found', self.a, 'question', dict(question_id=one['question_id']))
        for sql in ['SELECT * FROM events', 'SELECT * FROM sqlite_schema', f'SELECT count(*) FROM {table}',
                    f'SELECT * FROM {table}; DELETE FROM articles', f'SELECT * FROM {table} WHERE 文献 = {author}',
                    f'SELECT * FROM {table} WHERE 文献 IS NULL', f'SELECT * FROM {table} WHERE 作者=\'U1\'',
                    f'SELECT 作者 FROM {table} p JOIN {table} q ON p.作者=q.作者']:
            text = search('ask', sql=sql)
            self.reject('invalid_question', self.a, 'answers', dict(questions=[text], question_id=hex_id(questions.identity(text))), '')

    def test_connections_pair_one_record_and_citations_keep_both_passages(self):
        def ask(sql, **options):
            text = search('ask', sql=sql, **options)
            return self.read(self.b, 'answers', questions=[text], question_id=hex_id(questions.identity(text)))['items']

        def publish(body, key):
            work = self.call(self.a, 'publish-article', dict(body=body, share_with_guild=True), key)
            return address('D', work, 'article_id')

        a, b = publish('spring', 'a'), publish('winter', 'b')
        first = a[:-1] + ':1}'
        doc = publish(f'foreword\n\n{first} and {b}', 'later')
        place = doc[:-1] + ':2}'
        row, = ask(f'SELECT * FROM citations WHERE 所引文献={a}')
        self.assertEqual(row, dict(source=place, bindings=pairs(文献=doc, 所引文献=a, 所引位置=first)))
        self.assertFalse(ask('SELECT * FROM citations', scope=dict(article_id=a.split(':')[-1][:-1])))
        sql = f'SELECT 左角色,右角色 FROM connections WHERE 左项={first} AND 右项='
        self.assertFalse(ask(sql + b))  # Two mentions on the same line are two records.
        self.assertFalse(ask(sql + first))
        row, = ask(sql + place)
        self.assertEqual(row['bindings'], pairs(左角色="'目标'", 右角色="'出处'"))
        peer = self.read(self.b, 'me')['member_id']
        note = self.call(self.a, 'send', dict(member_id=peer, body=a))
        private = address('M', note, 'message_id', ':1')
        join = f'SELECT 关系 FROM connections WHERE 左项={private} AND 右项={a}'
        self.assertFalse(ask(join))
        self.assertEqual(ask(join, scope=dict(room_id=note['room_id']))[0]['source'], private)

    def test_discover_only_roles_of_one_visible_record(self):
        me = self.read(self.a, 'me')
        author = address('U', me, 'member_id')
        other = address('U', self.read(self.b, 'me'), 'member_id')
        first = self.call(self.a, 'publish-article', dict(body='first', share_with_guild=True))
        doc = address('D', first, 'article_id')
        self.call(self.b, 'publish-article', dict(body='second', share_with_guild=True))
        sql = ('SELECT a.关系, a.角色 AS LeftRole, b.角色 AS RightRole FROM bindings a '
               f'JOIN bindings b ON a.记录=b.记录 WHERE a.对象={author} AND b.对象={doc}')

        def ask(sql):
            text = search('ask', sql=sql)
            return self.read(self.b, 'answers', questions=[text], question_id=hex_id(questions.identity(text)))['items']

        row, = ask(sql)
        self.assertEqual([p['value'] for p in row['bindings'][1:]], ["'作者'", "'文献'"])
        self.assertFalse(ask(sql.replace(author, other)))
        self.assertEqual(row['bindings'][0]['value'], "'发表'")
        self.call(self.b, 'publish-article', dict(body=doc[:-1] + ':1}', share_with_guild=True), 'cite')
        self.assertFalse(ask(f'SELECT * FROM 提及 WHERE 目标={doc}'))
        query = question('SELECT * FROM 提及', bindings=pairs(目标=doc))
        self.assertEqual(len(self.read(self.a, 'answers', **query)['items']), 1)

    def test_one_paragraph_multiple_claims_and_a_reply_to_just_one(self):
        def relation(title, **roles):
            info = self.call(self.b, 'publish-article', dict(body=title, share_with_guild=True, roles=[
                dict(name=name, kind=kind) for name, kind in roles.items()]), title.encode().hex())
            return address('D', info, 'article_id')

        def ask(sql, **options):
            text = search('ask', sql=sql)
            return self.read(self.b, 'answers', questions=[text], question_id=hex_id(questions.identity(text)), **options)

        support = relation('支持', 居民='U', 颜色='text')
        against = relation('反对', 判断='*', 依据='D')
        me, peer = (address('U', self.read(who, 'me'), 'member_id') for who in (self.a, self.b))
        blue = f"{support}（居民：{me}，颜色：'蓝'）"
        red = f"{support}（居民：{peer}，颜色：'红'）"
        body = '开头。' + blue + red + blue.replace('蓝', '黄') + red
        doc = self.call(self.a, 'publish-article', dict(body=body, share_with_guild=True))
        sql = f'SELECT * FROM {support} WHERE 居民={peer}'
        one, = ask(sql)['items']
        page = ask(sql, evidence=True, page_size=1)
        first, = page['items']
        last, = ask(sql, evidence=True, before=page['next_before'])['items']
        self.assertEqual(one, first)
        self.assertEqual(first['source'], last['source'])
        claim, = first['claims']
        other, = last['claims']
        self.assertNotEqual(claim['record'], other['record'])
        places = self.read(self.b, 'mentions', targets=[support])['items'][0]['places']
        self.assertEqual([places[i]['claim'] for i in (1, 3)], [claim['at'], other['at']])
        self.assertEqual(len({p['claim'] for p in places}), 4)
        quote = claim['at']
        self.assertEqual(claim['author_id'], self.read(self.a, 'me')['member_id'])
        self.assertEqual(claim['source'], address('D', doc, 'article_id', ':1'))
        roles = ask(f'SELECT 角色,对象 FROM bindings WHERE 出处={quote}')['items']
        self.assertCountEqual([r['bindings'] for r in roles],
                              [pairs(角色="'居民'", 对象=peer), pairs(角色="'颜色'", 对象="'红'")])
        self.reject('invalid_reference', self.b, 'publish-article',
                    dict(body=quote[:-17] + '0000000000000000}', share_with_guild=True), 'fake')
        reply = f"{against}（判断：{quote}，依据：{places[0]['claim']}）"
        self.call(self.b, 'publish-article', dict(body=reply, share_with_guild=True))
        self.assertEqual(len(self.read(self.a, 'mentions', targets=[quote])['items']), 1)
        self.assertFalse(self.read(self.a, 'mentions', targets=[other['at']])['items'])
        row, = ask(f"SELECT a.声明者 AS 作者,b.声明者 AS 反对者,c.对象 AS 依据 FROM bindings a "
                   f"JOIN bindings b ON a.出处=b.对象 JOIN bindings c ON b.记录=c.记录 "
                   f"WHERE a.记录={claim['record']} AND a.角色='居民' AND b.关系={against} AND c.角色='依据'")['items']
        self.assertEqual(row['bindings'], pairs(作者=me, 反对者=peer, 依据=places[0]['claim']))
        self.assertEqual(len(row['claims']), 2)
        self.assertFalse(ask(f"SELECT 出处 FROM connections WHERE 关系={support} AND 左项={peer} AND 右项='蓝'")['items'])
        own = ask(f"SELECT 对象 FROM bindings WHERE 关系={support} AND 对象=声明者")
        self.assertEqual([r['bindings'] for r in own['items']], [pairs(对象=me)])

    def test_scalar_bindings_can_ask_who_said_the_same_thing(self):
        info = self.call(self.a, 'publish-article', dict(body='选择', share_with_guild=True, roles=[dict(name='颜色', kind='text')]), 'colors')
        table = address('D', info, 'article_id')
        for who in self.a, self.b:
            self.call(who, 'publish-article', dict(body=table + "（颜色：'蓝'）", share_with_guild=True))
        sql = f"SELECT 对象,声明者,记录,出处 FROM bindings WHERE 关系={table} AND 对象='蓝'"
        text = search('ask', sql=sql)
        key = self.call(self.a, 'register-question', dict(definitions=[text]))['question_id']
        rows = self.read(self.b, 'answers', question_id=key)['items']
        self.assertEqual(len(rows), 2)
        for row, who in zip(rows, (self.b, self.a)):
            claim, = row['claims']
            self.assertEqual(row['bindings'], pairs(对象="'蓝'", 声明者=address('U', self.read(who, 'me'), 'member_id'),
                                                    记录=claim['record'], 出处=claim['at']))
        self.assertEqual(len(self.read(self.b, 'answers', question_id=key, role='对象')['items']), 1)
        self.assertEqual(len(self.read(self.b, 'answers', question_id=key, role='对象', evidence=True)['items']), 2)

    def test_scalar_proofs_have_an_audience_and_a_lifetime(self):
        info = self.call(self.a, 'publish-article', dict(body='观测', share_with_guild=True, roles=[
            dict(name='地点', kind='text'), dict(name='时间', kind='time'), dict(name='温度', kind='number')]))
        table = address('D', info, 'article_id')
        bindings = pairs(地点="'湖，北）''岸'", 时间="TIMESTAMP '2030-01-02T03:04:05+08:00'", 温度='-2.50')
        body = table + '（' + '，'.join(b['name'] + '：' + b['value'] for b in bindings) + '）'
        note = self.call(self.a, 'send', dict(member_id=self.read(self.b, 'me')['member_id'], body=body))
        sql = f"SELECT * FROM {table} WHERE 温度=-2.5 AND 时间=TIMESTAMP '2030-01-01T19:04:05Z'"
        private = search('ask', sql=sql, scope=dict(room_id=note['room_id']))
        public = search('ask', sql=sql)

        def args(text):
            return dict(questions=[text], question_id=hex_id(questions.identity(text)))

        self.call(self.c, 'join', self.invitation())
        self.assertEqual(self.read(self.b, 'answers', **args(private))['items'][0]['source'], address('M', note, 'message_id', ':1'))
        self.reject('not_found', self.c, 'answers', args(private), '')
        self.reject('private_question', self.b, 'register-question', dict(definitions=[private]))
        self.assertFalse(self.read(self.b, 'answers', **args(public))['items'])
        events = [self.call(who, 'send', dict(public=True, body=body), 'public') for who in (self.a, self.b)]
        self.assertEqual(len(self.read(self.c, 'answers', **args(public))['items']), 1)
        paths = self.read(self.c, 'answers', evidence=True, **args(public))['items']
        self.assertEqual({p['source'] for p in paths}, {address('M', e, 'message_id', ':1') for e in events})
        sql = (f"SELECT t.声明者,t.出处 FROM bindings t JOIN bindings n ON t.记录=n.记录 "
               f"WHERE t.关系={table} AND t.对象=TIMESTAMP '2030-01-01T19:04:05Z' AND n.对象=-2.50")
        rows = self.read(self.c, 'answers', **args(search('ask', sql=sql)))['items']
        self.assertEqual([r['bindings'] for r in rows], [
            pairs(声明者=address('U', self.read(who, 'me'), 'member_id'),
                  出处=address('M', event, 'message_id', f":@{event['message_id']}.0000000000000000"))
            for who, event in zip((self.b, self.a), reversed(events))])

    def test_filling_and_reasking_page_answers_not_duplicate_declarations(self):
        info = self.call(self.a, 'publish-article', dict(body='读数', share_with_guild=True, roles=[dict(name='值', kind='number')]))
        table = address('D', info, 'article_id')
        for actor, value in [(self.a, '1.0'), (self.a, '2'), (self.b, '1')]:
            self.call(actor, 'send', dict(public=True, body=f'{table}（值：{value}）'), value)
        args = question(f'SELECT * FROM {table}')
        first = self.read(self.a, 'answers', **args, page_size=1)
        second = self.read(self.a, 'answers', **args, before=first['next_before'])
        self.assertEqual([row['bindings'] for row in first['items'] + second['items']], [pairs(值='1'), pairs(值='2')])
        self.assertIsNone(second['next_before'])
        self.assertEqual(len(self.read(self.a, 'answers', **args, evidence=True)['items']), 3)
        self.assertEqual(len(self.read(self.a, 'answers', **args)['items']), 2)

    def test_correlated_roles_and_live_provenance(self):
        first = self.call(self.a, 'publish-article', dict(body='ice', share_with_guild=True))
        second = self.call(self.b, 'publish-article', dict(body='ice', share_with_guild=True))
        a, b = (address('U', self.read(actor, 'me'), 'member_id') for actor in (self.a, self.b))
        doc = address('D', first, 'article_id')
        other = address('D', second, 'article_id')
        definition = self.call(self.a, 'publish-article', dict(body='获奖', share_with_guild=True, roles=[
            dict(name='获奖者', kind='U'), dict(name='获奖作品', kind='D')]), 'award')
        table = address('D', definition, 'article_id')
        for key, author, work in [('one', a, doc), ('two', b, other), ('cross', a, other)]:
            self.call(self.b, 'send', dict(public=True, body=f'{table}（获奖者：{author}，获奖作品：{work}）'), key)
        text = search('search', keyword='ice')
        q = self.call(self.a, 'register-question', dict(definitions=[text]))
        self.assertEqual(q['question_id'], self.call(self.b, 'register-question', dict(definitions=[text]))['question_id'])
        authors = address('Q', q, 'question_id', ':作者')
        books = address('Q', q, 'question_id', ':文献')
        query = question(f'SELECT * FROM {table}', bindings=pairs(获奖作品=books, 获奖者=authors))
        rows = self.read(self.b, 'answers', **query)['items']
        self.assertEqual([(v['bindings'][0]['value'], v['bindings'][1]['value']) for v in rows], [(b, other), (a, doc)])
        arg = dict(question_id=q['question_id'], role='作者', page_size=1)
        page = self.read(self.b, 'answers', **arg)
        self.assertEqual(page['items'][0]['source'], other)
        self.assertEqual(self.read(self.b, 'answers', **arg, before=page['next_before'])['items'][0]['source'], doc)
        body = '问问' + authors
        note = self.call(self.b, 'publish-article', dict(body=body, share_with_guild=True), 'note')
        self.assertEqual(self.read(self.a, 'article', article_id=note['article_id'])['body'], body)
        self.assertFalse(self.read(self.a, 'mentions', targets=[books])['items'])
        self.assertNotIn(address('D', note, 'article_id'), [r['source'] for r in self.read(self.a, 'mentions', targets=[a])['items']])
        self.reject('invalid_reference', self.b, 'send', dict(public=True, body=authors.replace('作者', '读者')))

    def test_one_witness_per_target_even_across_excerpt_pages(self):
        targets = sorted(address('U', self.read(who, 'me'), 'member_id') for who in (self.a, self.b))
        book = self.call(self.a, 'publish-article', dict(body=targets[0] * 23 + '\n\n' + targets[1], share_with_guild=True))
        text = search('mentions', scope='guild', targets=targets)
        q = self.call(self.a, 'register-question', dict(definitions=[text]))
        places = [address('D', book, 'article_id', ':' + n) for n in '12']
        original = address('D', book, 'article_id')
        page = self.read(self.b, 'answers', question_id=q['question_id'], role='原件')
        self.assertEqual(page['definition'], text)
        self.assertEqual(page['items'], [dict(bindings=pairs(原件=original), source=original, witnesses=places)])
        follow = search('ask', sql='SELECT * FROM 发表', bindings=pairs(文献=address('Q', q, 'question_id', ':原件')))
        row, = self.read(self.b, 'answers', questions=[follow], question_id=hex_id(questions.identity(follow)), role='作者')['items']
        self.assertEqual(row['witnesses'], places)

    def test_private_dependencies_are_not_registered(self):
        member = self.read(self.b, 'me')['member_id']
        letter = self.call(self.a, 'send', dict(member_id=member, body='quiet'))
        private = search('mentions', targets=[address('M', letter, 'message_id')], scope={'room_id': letter['room_id']})
        public = search('people', keyword='browser')
        self.reject('private_question', self.a, 'register-question', dict(definitions=[public, private]))
        self.reject('not_found', self.a, 'question', dict(question_id=hex_id(questions.identity(public))))
        for text in (search('send', body='test'), search('search', page_size=3), search('search', read_session=True)):
            self.reject('invalid_question', self.a, 'register-question', dict(definitions=[text]))
        self.call(self.c, 'join', self.invitation())
        data = dict(question_id=hex_id(questions.identity(private)), questions=[private])
        self.reject('not_found', self.c, 'answers', data)
        self.assertFalse(self.read(self.b, 'answers', **data)['items'])
