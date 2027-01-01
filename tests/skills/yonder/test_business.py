"""Walk ordinary resident commands against a disposable guild. No diagnostic views."""
from contextlib import chdir, closing
import json
import os
import re
import sqlite3
from unittest.mock import patch

from skills.yonder.scripts import scene
from skills.yonder.scripts.client import client_rpc
from skills.yonder.scripts.client.wait_client import WaitSession
from .command import SkillCase


class Business(SkillCase):
    def boot(self):
        self.server_command('init', self.guild, '--ubi-cap', '1000')
        self.start(self.guild)
        self.a = self.cli('A', 'join', 'Ada', self.guild / 'root.invite')['member_id']
        self.cli('A', 'claim-ubi', '--amount', '1000')
        self.cli('A', 'invite', self.root / 'inv')
        self.b = self.cli('B', 'join', 'Bob', self.root / 'inv')['member_id']
        self.home = self.root / 'A'
        self.calls = []
        self.enterContext(patch.object(scene, 'record_lines', side_effect=AssertionError('diagnostic view')))

    @property
    def guild_code(self):
        return re.search(r'⟬G\d+⟭', self.view('list', 'guilds'))[0]

    def view(self, *args, body=b'', failed=False):
        reply = self.skill_command('--home', self.home, '--port', self.port, *args, body=body)
        self.calls.append(reply.args)
        self.assertFalse({'--full', '--detail', '--brief', '--raw', '--verbose', '--json'}.intersection(reply.args))
        self.assertEqual(bool(reply.returncode), failed, reply.stderr)
        output = (reply.stderr if failed else reply.stdout).decode()
        self.assertNotRegex(output, r'--(?:full|detail)\b|node_id|unread_ids|recent_ids|sent_ids')
        return output

    def test_inlet_work_and_query_wait(self):
        guild = self.guild_code
        work = 'return set-inlet(名称="来信", 寄件="resident", 历史="public", 通知="owner");'
        command = json.loads(self.view('ydr', 'import', guild, body=work.encode()))['export']['command_id']
        receipt = self.view(command, '确认=开放', '!')
        self.assertRegex(receipt, '⟬R[0-9]+⟭')
        ref = re.search(r'⟬R[0-9]+⟭', receipt)[0]
        preview = self.view('inlet', ref)
        self.assertIn('尚未寄出', preview)
        owner = re.search(r'⟬U[0-9]+⟭', preview)[0]
        source = 'return ask("SELECT 信件 FROM 公开来信");'.encode()
        baseline = json.loads(self.view('ydr', 'wait', guild, body=source))
        self.assertEqual(baseline['count'], 0)
        self.view('send', ref, '--owner', owner, '--audience', ref, '--edition', '1', '--accept-history', 'public', body=b'new')
        changed = json.loads(self.view('ydr', 'wait', guild, '--state', baseline['state'], '--seconds', '0', body=source))
        self.assertEqual((changed['count'], changed['status']), (1, 'changed'))

    def test_authorship_in_resident_edition_rule(self):
        from pathlib import Path
        library = Path(__file__).parents[3] / 'skills/yonder/scripts/stdlib'
        guild = self.guild_code

        def load(name):
            source = (library / (name + '.ydr')).read_bytes()
            return json.loads(self.view('ydr', 'import', guild, body=source))['export']

        def publish(name, *fields):
            command = load(name)['command_id']
            if fields:
                command = re.search(r'⟬C\d+⟭', self.view(command, *fields))[0]
            result = self.view(command, '确认=公开', '!')
            return re.search(r'⟬D\d+⟭', result)[0]

        relation = publish('edition-definition')
        old = publish('publish', '标题=初稿', '正文=春')
        new = publish('publish', '标题=改作', '正文=春雨')
        fields = ('关系=' + relation, '新作=' + new, '旧作=' + old)
        query = load('editions')['question_id']
        self.home = self.root / 'B'
        publish('declare', *fields)
        self.home = self.root / 'A'
        self.assertNotIn('新作=' + new, self.view(query))
        publish('declare', *fields)
        self.assertIn('新作=' + new, self.view(query))

    def test_two_residents_choose_their_own_shelves(self):
        from pathlib import Path
        library = Path(__file__).parents[3] / 'skills/yonder/scripts/stdlib'
        guild = self.guild_code

        def load(name):
            source = (library / (name + '.ydr')).read_bytes()
            return json.loads(self.view('ydr', 'import', guild, body=source))['export']

        publish = load('publish')['command_id']
        book = re.search(r'⟬D\d+⟭', self.view(publish, '标题=渡口', '正文=先到的人', '确认=公开', '!'))[0]
        mine = load('catalogue')['question_id']
        self.assertIn(book, self.view(mine))
        self.home = self.root / 'B'
        note = re.search(r'⟬D\d+⟭', self.view('publish', 'article', guild, '河图', body=f'看过 {book}'.encode()))[0]
        cited = load('reading-list')['question_id']
        self.assertNotEqual(cited, mine)
        self.assertEqual(re.findall(r'书目=(⟬D\d+⟭)', self.view(cited)), [book])
        self.assertIn(note, self.view(load('catalogue')['question_id']))
        self.home = self.root / 'A'
        self.assertNotIn(note, self.view(mine))
        space = re.search(r'⟬S\d+⟭', self.view('create', 'space', guild, '书房'))[0]
        write = load('private')['command_id']
        draft = re.search(r'⟬F\d+⟭', self.view(write, '空间=' + space, '正文=未刊', '确认=留下', '!'))[0]
        sourced = load('material')['command_id']
        public = self.view(sourced, '标题=河流', '正文=溪水', '底稿=' + draft, '确认=公开', '!')
        article = re.search(r'⟬D\d+⟭', public)[0]
        self.assertIn(draft, self.view(article))
        self.home = self.root / 'B'
        self.assertNotIn(draft, self.view(article))
        self.home = self.root / 'A'
        bob = self.cli('B', '--brief', 'me')['member_id']
        for name, confirm in [('lend', '授权'), ('coauthor', '授权'), ('withdraw', '撤回')]:
            self.view(load(name)['command_id'], '手稿=' + draft, '读者=' + bob, '确认=' + confirm, '!')
            self.home = self.root / 'B'
            if name == 'withdraw':
                self.view(draft, failed=True)
            else:
                self.assertIn('未刊', self.view(draft))
            self.home = self.root / 'A'

    def test_build_from_a_release_work_without_initialization(self):
        guild = self.guild_code
        self.assertIn('我现在的权利', self.view(guild, '?'))
        self.assertIn('我的权利', self.view('ydr', 'source', 'explore-rights'))
        source = 'return use("genesis", 厅名="南岸", 储备=3);'.encode()
        preview = json.loads(self.view('ydr', 'import', guild, body=source))['export']
        code = preview['command_id']
        for step in preview['steps']:
            args = [code, '确认=' + step['consent']]
            if step['title'] == '邀请居住':
                args += ['--file', str(self.root / 'south.invite')]
            result = self.view(*args, '!')
            if step['title'] != '邀请居住':
                code = re.findall(r'⟬C\d+⟭', result)[-1]
        self.assertTrue((self.root / 'south.invite').is_file())
        self.assertIn('南岸', self.view('list', 'spaces', guild))

    def test_source_is_an_original_not_a_decision(self):
        from pathlib import Path
        library = Path(__file__).parents[3] / 'skills/yonder/scripts/stdlib'
        guild = self.guild_code
        self.assertTrue({'common-source', 'common-reader', 'cited', 'review', 'handover', 'two-banks'}
                        <= {file.stem for file in library.glob('*.ydr')})
        for file in sorted(library.glob('*.ydr')):
            with self.subTest(file=file.name):
                source = file.read_bytes()
                self.assertEqual(self.view('ydr', 'fmt', body=source), source.decode())
                check = json.loads(self.view('ydr', 'check', guild, body=source))
                self.assertFalse(check['saved'])
                stored = json.loads(self.view('ydr', 'import', guild, body=source))
                self.assertEqual(check['export'], stored['export'])
                work = stored['export']
                code = work.get('question_id') or work['command_id']
                exported = self.view('ydr', 'export', code)
                self.home = self.root / 'B'
                copy = json.loads(self.view('ydr', 'import', guild, body=exported.encode()))
                self.assertEqual(copy['export'], work)
                self.view(code, '?')
                if stored['kind'] == 'Q':
                    self.view(code)
                self.home = self.root / 'A'

        source = 'C 写信 = dm(收件人=self, 正文="我的笔记"); return 写信;'.encode()
        work = json.loads(self.view('ydr', 'import', guild, body=source))['export']
        self.assertTrue(work['roles'][0]['actor'])
        exported = self.view('ydr', 'export', work['command_id'])
        self.home = self.root / 'B'
        code = json.loads(self.view('ydr', 'import', guild, body=exported.encode()))['export']['command_id']
        self.assertIn('memory_not_enabled', self.view(code, '!', failed=True))
        self.view('create', 'memory-key', guild)
        self.view(code, '!')
        catalog = json.loads(self.view('ydr', 'catalog'))
        self.assertIn('citations', catalog['relations'])
        self.assertEqual(catalog['commands']['create-object']['results'], {'物品': 'O'})
        relation = 'return define(publish-article(公会=guild, 标题="读过", 正文="读者读过一本书"), 读者="U", 书="D");'
        form = json.loads(self.view('ydr', 'import', guild, body=relation.encode()))['export']
        self.assertIn('读者:U', self.view(form['command_id'], '?'))
        self.view(form['command_id'], '!', failed=True)
        self.view(form['command_id'], '确认=公开', '!')
        invalid = 'Q 坏 = ask("SELECT * FROM events"); return 坏;'.encode()
        self.assertIn('stdin.ydr:1:', self.view('ydr', 'check', guild, body=invalid, failed=True))

    def test_a_passage_is_not_a_stay(self):
        guild = self.guild_code
        space = re.search(r'⟬S\d+⟭', self.view('create', 'space', guild, '灯塔'))[0]
        bob = self.cli('B', '--brief', 'me')['member_id']
        self.view('grant', 'entry', space, '--member', bob)
        self.home = self.root / 'B'
        self.assertNotIn('灯塔', self.view('list', 'spaces', guild))
        self.assertIn('灯塔', self.view('list', 'passages', guild))
        self.view('enter', space)
        self.home = self.root / 'A'
        self.view(space)
        message = re.search(r'⟬M\d+⟭', self.view('send', space, body=b'Where?'))[0]
        self.view('leave', space)
        self.view(message, failed=True)
        self.home = self.root / 'B'
        self.assertIn('Where?', self.view(message))

    def test_follow_a_description_back_to_a_bio(self):
        guild = self.guild_code
        bob = self.cli('B', '--brief', 'me')['member_id']
        dog = re.search('⟬O[0-9]+⟭', self.view('create', 'object', guild))[0]
        receipt = self.view('send', guild, '--describe', '--keep-public', body='我怕打雷。'.encode())
        edition = re.search('⟬E[0-9]+⟭', receipt)[0]
        self.view('send', dog, '--describe', '--keep-public', '--original', edition)
        self.view('send', guild, '--describe', body='我养了一只狗。'.encode())
        self.assertIn(dog, self.view('list', 'objects', guild, '--keyword', '打雷'))
        self.view('give', 'object', dog, bob)
        self.home = self.root / 'B'
        self.view('send', dog, '--describe', body='一只睡着了的小狗。'.encode())
        menu = self.view(dog, '?')
        q = re.search(r'哪些说明？　(⟬Q\d+⟭)', menu)
        self.assertIsNotNone(q, menu)
        self.assertIn('我怕打雷。', self.view(q[1]))
        first = self.view('list', 'story', dog, '--oldest', '--limit', '1')
        self.assertIn('公开保留', first)
        self.assertNotIn('睡着', first)
        code = re.search('⟬E[0-9]+⟭', first)[0]
        self.assertIn('我怕打雷。', self.view(code))
        uses = self.view('list', 'story', code)
        self.assertIn('的自述', uses)
        self.assertIn(dog + ' 的说明', uses)
        self.assertIn('共 2 次', uses)

    def test_the_same_letter_on_me_and_on_a_book(self):
        guild = self.guild_code
        alice, bob = (self.cli(who, '--brief', 'me')['member_id'] for who in 'AB')
        book = re.search('⟬O[0-9]+⟭', self.view('create', 'object', guild))[0]
        letter = re.search('⟬M[0-9]+⟭', self.view('send', bob, body=f'上游来信 {bob}'.encode()))[0]
        for target in (guild, book):
            self.view('send', target, '--describe', '--original', letter)
        self.assertIn('上游来信', self.view(alice))
        self.assertIn('上游来信 ' + bob, self.view(book))
        hits = self.view('mentions', bob, '--in', guild)
        self.assertIn('自述', hits)
        self.assertIn('说明', hits)
        self.assertIn(book, self.view(re.search('⟬Z[0-9]+⟭', hits)[0]))
        self.view('give', 'object', book, bob)
        self.home = self.root / 'B'
        self.assertIn('上游来信', self.view(book))
        long = '岸' * 24000 + '终点'
        self.view('send', book, '--describe', body=long.encode())
        self.assertIn(long, self.view(book))
        self.view('withdraw', 'profile', book)
        self.assertNotIn('终点', self.view(book))
        story = self.view('list', 'story', book)
        self.assertIn(long, story)
        self.assertNotIn('上游来信', story)
        self.home = self.root / 'A'
        self.assertIn('上游来信', self.view('list', 'story', alice))
        self.assertIn(bob, self.view('list', 'movements', book))
        old = self.view('list', 'story', book)
        self.assertNotIn('终点', old)
        event = re.search('⟬E[0-9]+⟭', old)[0]
        self.view('send', guild, '--describe', '--original', event)
        self.assertIn('上游来信', self.view(alice))

    def test_hold_and_pass_a_funded_object(self):
        guild = self.guild_code
        receipt = self.view('create', 'object', guild)
        reserve = re.search('⟬O[0-9]+⟭', receipt)[0]
        self.view('deposit', reserve, '--amount', '15')
        self.assertIn('15 G', self.view('list', 'objects', guild))
        self.view('place', 'object', reserve)
        self.assertIn(reserve, self.view('list', 'objects', guild, '--hall'))
        self.view('take', 'object', reserve)
        bob = self.cli('B', '--brief', 'me')['member_id']
        self.view('give', 'object', reserve, bob)
        self.assertNotIn(reserve, self.view('list', 'objects', guild))
        self.assertEqual(self.cli('B', '--brief', 'objects')['items'][0]['object_id'], reserve)

    def test_definition_and_claim_keep_distinct_authors(self):
        guild = self.guild_code
        definition = self.view('publish', 'article', guild, 'Read', '--define', '读者:U', body=b'Who read it?')
        table = re.search('⟬D[0-9]+⟭', definition)[0]
        self.assertIn('读者:U', self.view(table))
        self.home = self.root / 'B'
        reader = self.cli('B', '--brief', 'me')['member_id']
        claim = self.view('publish', 'article', guild, 'Read it', body=f'{table}（读者：{reader}）'.encode())
        source = re.search('⟬D[0-9]+⟭', claim)[0]
        self.home = self.root / 'A'
        facts = self.view('ask', body=f'SELECT * FROM {table}'.encode())
        self.assertIn(source[:-1] + ':1⟭', facts)
        self.assertIn(reader, facts)

    def test_invitation_and_response_by_stable_address(self):
        guild = self.guild_code
        self.view('set-name', guild, '--name', 'River')
        peer = self.cli('B', '--brief', 'me')['member_id']
        group = self.cli('A', '--brief', 'group', 'Study', peer)['room_id']
        sent = json.loads(self.view('send', group, '--invite-responses', '3600', '--format', 'json', body=b'Where?'))
        self.assertIn('respond_until', sent)
        self.home = self.root / 'B'
        self.assertIn('--share-with-group', self.view(sent['message']))
        reply = self.view('respond', sent['message'], '--share-with-group', body=b'To the hills')
        event = re.search('⟬E[0-9]+⟭', reply)[0]
        self.assertIn('To the hills', self.view(event))
        self.home = self.root / 'A'
        hidden = self.skill_command('--home', self.home, '--port', self.port, event)
        self.assertNotEqual(hidden.returncode, 0)
        self.assertIn(b'not_found', hidden.stdout)
        self.assertNotIn(b'To the hills', hidden.stdout)
        self.view('set-name', guild, '--clear')

    def test_a_review_can_become_a_translation_before_anyone_signs(self):
        def inspect(ref, *args, mode='?'):
            return json.loads(self.view(ref, *args, '--format', 'json', *([mode] if mode else [])))

        def make(*args):
            return inspect(*args)['command_id']

        def path(ref, title):
            return next(p['ref'] for p in inspect(ref)['paths'] if p['title'].startswith(title))

        guild = self.guild_code
        alice, bob = (self.cli(who, '--brief', 'me')['member_id'] for who in 'AB')
        paper = re.search(r'⟬D\d+⟭', self.view('publish', 'article', guild, '归来', body=b'Return'))[0]
        sign = path(guild, '签署承诺')
        review = make(sign, '--write', '我愿意在{日期}前复核{材料:D}。')
        friday = make(review, '日期=周五')
        self.assertEqual(make(friday, '日期='), review)
        self.view(friday, '材料=' + alice, '?', failed=True)
        letter = json.loads(self.view('send', bob, '--format', 'json', body=friday.encode()))['message']
        self.home = self.root / 'B'
        self.assertIn(friday, self.view('list', 'methods', letter))
        self.assertIsNone(inspect(friday)['written'])
        self.assertIn('我愿意在周五前复核{材料}。', self.view(friday))
        translate = make(friday, '--write', '我愿意在{日期}前翻译{材料:D}。')
        note = make(path(alice, '寄信'), '--write', '{收件人}，我选了{材料:D}。')
        plan = make(translate, '--then', note, '--role', '原作=材料,2.材料')
        papers = inspect('list', 'articles', guild, mode='')['answer_roles'][0]
        choice = make(papers, '--then', plan, '--into', '原作')
        ready = inspect(choice, '--pick', '原作=' + paper, mode='')['command_id']
        preview = self.view(ready, '?')
        statement = f'我愿意在周五前翻译{paper}。'
        self.assertIn(statement, preview)
        self.assertIn('以本人身份签署', preview)
        self.assertIn(f'{alice}，我选了{paper}。', preview)
        self.assertIn('复核', self.view(friday))
        self.view(friday, '!', failed=True)
        self.view(plan, '原作=' + paper, '!', failed=True)
        self.assertEqual(self.cli('B', 'promises')['items'], [])
        receipt = inspect(ready, mode='!')
        self.assertIn(statement, self.view(receipt['promise_id']))
        next_step = receipt['next_command']
        self.assertEqual(next_step, make(ready, '--step', '2'))
        sent = inspect(next_step, mode='!')
        self.home = self.root / 'A'
        self.assertIn(f'{alice}，我选了{paper}。', self.view(sent['message']))

    def test_a_long_letter_keeps_line_endings_and_distinguishes_literal_codes(self):
        bob = self.cli('B', '--brief', 'me')['member_id']
        menu = json.loads(self.view(bob, '--format=json', '?'))['paths']
        note = next(p['ref'] for p in menu if p['title'].startswith('寄信'))
        prefix = '越过山丘。' * 12000 + '\r\n'
        writing = prefix + '{{日期}} ⟬⟬U1⟭⟭ {收件人} {日付}\n'
        self.view(note, '--write', '-', '!', body=writing.encode(), failed=True)
        ready = json.loads(self.view(note, '--write', '-', '日付={明日}', '--format=json', '?', body=writing.encode()))
        expected = prefix + '{日期} ⟬⟬U1⟭⟭ ' + bob + ' {明日}\n'
        self.assertEqual(ready['written'], expected)
        sent = json.loads(self.view(ready['command_id'], '--format=json', '!'))
        self.home = self.root / 'B'
        self.assertEqual(json.loads(self.view(sent['message'], '--format=json'))['body'], expected)

    def test_a_backing_uses_its_real_terms_and_only_the_payers_decision(self):
        guild = self.guild_code
        alice, bob = (self.cli(who, '--brief', 'me')['member_id'] for who in 'AB')
        balance = self.cli('A', 'wallet')['available_g']
        self.home = self.root / 'B'
        work = re.search(r'⟬V\d+⟭', self.view('sign', '译稿', guild))[0]
        menu = json.loads(self.view(work, '--format=json', '?'))['paths']
        back = next(p['ref'] for p in menu if p['title'].startswith('出资保障'))
        proposed = json.loads(self.view(back, '--write', '给{受益人}保管{金额} G，限{期限秒}秒，由{确认人}确认{标准}。',
                                        '受益人=' + bob, '金额=30', '期限秒=3600', '确认人=' + alice,
                                        '--format=json', '?'))['command_id']
        self.view(proposed, '确认=出资', '?', failed=True)
        self.view('send', alice, body=proposed.encode())
        payee = self.cli('B', 'wallet')['available_g']
        self.home = self.root / 'A'
        ready = json.loads(self.view(proposed, '标准=首段', '--format=json', '?'))
        statement = f'给{bob}保管30 G，限3600秒，由{alice}确认首段。'
        self.assertEqual(ready['written'], statement)
        self.view(ready['command_id'], '!', failed=True)
        self.assertEqual(self.cli('A', 'wallet')['available_g'], balance)
        self.assertEqual(len(self.cli('A', 'promises')['items']), 1)
        receipt = self.view(ready['command_id'], '确认=出资', '!')
        self.assertIn(statement, self.view(re.search(r'⟬V\d+⟭', receipt)[0]))
        self.assertEqual(self.cli('A', 'wallet')['available_g'], balance - 30)
        self.assertEqual(self.cli('B', 'wallet')['available_g'], payee)

    def test_a_strangers_return_address_becomes_a_way_to_pass_seeds(self):
        def inspect(ref, *args, mode='?'):
            return json.loads(self.view(ref, *args, '--format', 'json', mode))

        def make(*args):
            return inspect(*args)['command_id']

        def path(ref, title):
            return next(p['ref'] for p in inspect(ref)['paths'] if p['title'].startswith(title))

        def send(person, method):
            return json.loads(self.view('send', person, '--format', 'json', body=method.encode()))['message']

        guild = self.guild_code
        alice = self.cli('A', '--brief', 'me')['member_id']
        bob = self.cli('B', '--brief', 'me')['member_id']
        self.cli('A', 'invite', self.root / 'third')
        self.cli('C', 'join', 'Clover', self.root / 'third')
        clover = self.cli('C', '--brief', 'me')['member_id']
        before = self.cli('C', 'objects')['items']
        old = make(path(alice, '交付唯一物'), '--role', '原出借人=接收人')
        first = send(bob, old)
        self.home = self.root / 'B'
        self.assertIn(old, self.view('list', 'methods', first))
        self.assertIn('原出借人', self.view(old, '?'))
        give = make(old, '原出借人=', '--role', '书=物品', '--role', '下一位读者=原出借人')
        note = make(make(path(alice, '寄信'), '收件人='), '正文=请把春天传下去')
        share = make(give, '--then', note, '--role', '下一位读者=下一位读者,2.收件人')
        self.assertEqual([r['name'] for r in inspect(share)['roles']], ['书', '下一位读者'])
        trial = make(share, '下一位读者=' + alice)
        self.assertEqual(make(trial, '下一位读者='), share)
        self.view(share, '--role', '确认=书', '?', failed=True)
        self.view(share, '--role', '人=书,下一位读者', '?', failed=True)
        self.view(share, '2.收件人=' + clover, '?', failed=True)
        second = send(clover, share)
        self.home = self.root / 'C'
        self.assertIn(share, self.view(second))
        self.assertIn('下一位读者', self.view(share))
        seeds = make(share, '--role', '种子=书', '--role', '园丁=下一位读者')
        mint = path(guild, '创造唯一物')
        plan = make(mint, '--then', seeds, '--into', '种子')
        self.assertEqual(make(plan, '--step', '2:3'), seeds)
        self.assertEqual(self.cli('C', 'objects')['items'], before)
        self.cli('C', 'claim-ubi', '--amount', '10')
        made = inspect(plan, '确认=创造', mode='!')
        offer, seed = made['next_command'], made['object_id']
        self.assertIn(seed, self.view(offer))
        self.view(offer, '园丁=' + bob, '!', failed=True)
        self.assertIn(seed, self.view('list', 'objects', guild))
        receipt = inspect(offer, '园丁=' + bob, '确认=交付物品', mode='!')
        last = receipt['next_command']
        self.assertIn(bob, self.view(last))
        self.home = self.root / 'B'
        self.assertIn(seed, self.view('list', 'objects', guild))
        self.assertNotIn('请把春天传下去', self.view('list', 'mail', guild, '--unread'))
        self.home = self.root / 'C'
        sent = inspect(last, mode='!')
        self.home = self.root / 'B'
        self.assertIn('请把春天传下去', self.view(sent['message']))

    def test_choose_one_visible_row_then_cite_or_reuse_the_work(self):
        def read(*args, end=(), body=b''):
            return json.loads(self.view(*args, '--format', 'json', *end, body=body))

        def make(*args):
            return read(*args, end=('?',))['command_id']

        guild = self.guild_code
        bob = self.cli('B', '--brief', 'me')['member_id']
        alice = self.cli('A', '--brief', 'me')['member_id']
        letter = next(p['ref'] for p in read(bob, end=('?',))['paths'] if p['title'].startswith('寄信'))
        blank = make(letter, '收件人=')
        self.home = self.root / 'B'
        other = re.search(r'⟬D\d+⟭', self.view('publish', 'article', guild, '初春', body=b'Ice'))[0]
        self.home = self.root / 'A'
        mine = re.search(r'⟬D\d+⟭', self.view('publish', 'article', guild, '暮春', body=b'Snow'))[0]
        papers, authors = read('list', 'articles', guild, '--keyword', '春')['answer_roles']
        pair = make(blank, '--then', blank, '--role', '作者=收件人,2.收件人')
        addressed = make(authors, '--then', pair, '--into', '作者')
        choices = make(papers, '--then', addressed, '--into', '正文')
        self.view(choices, '--pick', '作者=' + bob, '正文=' + mine, failed=True)
        chosen = read(choices, '--pick', '作者=' + bob, '正文=' + other)
        self.assertEqual(self.view(chosen['command_id']).count(bob), 2)
        self.assertNotIn(authors, self.view(chosen['command_id']))
        self.assertIn(other, self.view(chosen['command_id']))
        self.assertNotIn(alice, self.view(chosen['command_id']))

        original = make(letter, '--original')
        self.view(original, '原文=' + mine, '!', failed=True)
        self.view(original, '原文=' + other, '确认=复用原文', '!', failed=True)
        copied = read(original, '原文=' + mine, '确认=复用原文', end=('!',))['message']
        cited = read(letter, '正文=' + mine, end=('!',))['message']
        self.home = self.root / 'B'
        self.assertIn('Snow', self.view(copied))
        self.assertNotIn('Snow', self.view(cited))
        self.assertIn(mine, self.view(cited))

    def test_failure_to_keep_the_tail_is_not_a_failed_creation(self):
        def path(ref, title):
            page = json.loads(self.view(ref, '--format', 'json', '?'))
            return next(p['ref'] for p in page['paths'] if p['title'].startswith(title))

        bob = self.cli('B', '--brief', 'me')['member_id']
        mint = path(self.guild_code, '创造唯一物')
        plan = json.loads(self.view(mint, '--then', path(bob, '交付唯一物'), '--into', '物品', '--format', 'json'))
        with patch('skills.yonder.scripts.client.cli_forms.keep', side_effect=OSError):
            made = json.loads(self.view(plan['command_id'], '确认=创造', '--format', 'json', '!'))
        self.assertIn('不要重做', made['continuation_error'])
        self.assertIn(made['object_id'], self.view('list', 'objects', self.guild_code))
        replay = json.loads(self.view(plan['command_id'], '确认=创造', '--format', 'json', '!'))
        self.assertEqual(replay['object_id'], made['object_id'])
        self.assertIn(made['object_id'], self.view(replay['next_command']))

    def test_a_book_and_its_interior_are_different_results(self):
        def inspect(ref, *args, mode='?'):
            return json.loads(self.view(ref, *args, '--format', 'json', mode))

        def path(ref, title):
            return next(p['ref'] for p in inspect(ref)['paths'] if p['title'].startswith(title))

        guild = self.guild_code
        mint = path(guild, '创造唯一物')
        bob = self.cli('B', '--brief', 'me')['member_id']
        give = path(bob, '交付唯一物')
        sample = re.search(r'⟬O\d+⟭', self.view('create', 'object', guild))[0]
        room = inspect(path(sample, '开辟内部空间'), '物品=')['command_id']
        pair = inspect(mint, '--then', room, '--into', '物品', '--result', '新书=1.物品')['command_id']
        opened = inspect(pair, '2.名称=湖边', '--then', give, '--from', '新书', '--into', '物品')['command_id']
        plan = inspect(opened, '--then', path(bob, '赋予进入资格'), '--from', '2.空间', '--into', '空间')['command_id']
        plan = inspect(plan, '--then', give, '--from', '2.邀请凭物', '--into', '物品')['command_id']
        made = inspect(plan, '确认=创造', '--retry', 'book:1', mode='!')
        book, rest = made['object_id'], made['next_command']
        self.assertEqual(self.view(rest).count(book), 2)
        receipt = inspect(rest, '确认=开辟', mode='!')
        recovered = inspect(plan, '确认=创造', '--retry', 'book:1', mode='!')
        self.assertEqual((recovered['object_id'], recovered['next_command']), (book, rest))
        tail = receipt['next_command']
        self.assertIn(book, self.view(tail))
        self.assertIn(receipt['space'], self.view(tail))
        self.assertIn(receipt['authority_id'], self.view(tail))
        self.assertIn(book, self.view('list', 'objects', guild))
        self.assertIn('确认=交付物品', self.view(tail))

    def test_sail_with_personal_savings(self):
        from pathlib import Path
        library = Path(__file__).parents[3] / 'skills/yonder/scripts/stdlib'
        plan = json.loads(self.view('ydr', 'import', self.guild_code,
                                    body=(library / 'vessel.ydr').read_bytes()))['export']['command_id']

        def do(code, *args):
            return json.loads(self.view(code, *args, '--format', 'json', '!'))

        made = do(plan, '确认=创造')
        paid = do(made['next_command'], '金额=9', '确认=存入')
        room = do(paid['next_command'], '名称=渡口', '确认=开辟')
        self.assertEqual(room['object_id'], made['object_id'])
        self.assertIn(room['space'], self.view('list', 'passages', self.guild_code))
        self.assertIn(9, [o['available_g'] for o in self.cli('A', 'objects')['items']])

    def test_launch_from_an_object_and_read_the_two_balances(self):
        from pathlib import Path
        library = Path(__file__).parents[3] / 'skills/yonder/scripts/stdlib'
        guild = self.guild_code

        def load(name):
            return json.loads(self.view('ydr', 'import', guild, body=(library / name).read_bytes()))['export']

        mother = re.search(r'⟬O\d+⟭', self.view('create', 'object', guild))[0]
        self.view('deposit', mother, '--amount', '510')
        plan = load('launch.ydr')['command_id']
        filled = json.loads(self.view(plan, '母船=' + mother, '金额=500', '--format', 'json', '?'))
        args = (filled['command_id'], '确认=创造+转存', '--retry', 'launch:1', '--format', 'json', '!')
        receipt = json.loads(self.view(*args))
        self.assertEqual(json.loads(self.view(*args))['event_ids'], receipt['event_ids'])
        self.assertIn('457', self.view(load('personal.ydr')['question_id']))
        cargo = self.view(load('possessions.ydr')['question_id'])
        self.assertIn('500', cargo)
        self.assertIn(mother, cargo)
        self.assertEqual(sorted(o['available_g'] for o in self.cli('A', 'objects')['items']), [0, 10, 500])

    def test_joint_product_in_source_and_at_the_door(self):
        def load(source):
            return json.loads(self.view('ydr', 'import', self.guild_code, body=source.encode()))['export']['command_id']

        mint = load('return create-object(公会=guild);')
        save = load('return deposit-g(金额=6);')
        plan = load('return together(create-object(公会=guild), deposit-g(金额=6), 物品="物品");')
        paired = self.view(mint, '--together', save, '--into', '物品', '--format', 'json', '?')
        self.assertEqual(json.loads(paired)['command_id'], plan)
        args = (plan, '确认=创造+存入', '--retry', 'reserve:1', '--format', 'json', '!')
        first = json.loads(self.view(*args))
        self.assertEqual(len(first['event_ids']), 2)
        self.assertEqual(json.loads(self.view(*args))['event_ids'], first['event_ids'])

    def test_together_is_a_rewritable_method_not_a_standing_instruction(self):
        def inspect(ref, *args, mode='?'):
            return json.loads(self.view(ref, *args, '--format', 'json', mode))

        bob = self.cli('B', '--brief', 'me')['member_id']
        give = next(p['ref'] for p in inspect(bob)['paths'] if p['title'].startswith('交付唯一物'))
        books = [re.search(r'⟬O\d+⟭', self.view('create', 'object', self.guild_code))[0] for _ in range(2)]
        pair = inspect(give, '--together', give)['command_id']
        # A source composition and an interactive edit must denote the same original.
        exported = self.view('ydr', 'export', give)
        prefix, _, tail = exported.rpartition('return ')
        name = tail.strip().removesuffix(';')
        program = prefix + f'return together({name}, {name});'
        source_pair = json.loads(self.view('ydr', 'import', self.guild_code, body=program.encode()))
        self.assertEqual(source_pair['export']['command_id'], pair)
        self.view(give, '--together', give, '!', failed=True)
        self.view(pair, '确认=交付物品+交付物品', '!', failed=True)
        draft = inspect(pair, '1.物品,2.物品=' + books[0])['command_id']
        self.view(draft, '确认=交付物品+交付物品', '!', failed=True)
        reopened = inspect(draft, '2.物品=')['command_id']
        ready = inspect(reopened, '2.物品=' + books[1])['command_id']
        self.assertIn('确认=交付物品+交付物品', self.view(ready))
        self.view(ready, '确认=交付物品', '!', failed=True)
        letter = json.loads(self.view('send', bob, '--format', 'json', body=ready.encode()))['message']
        self.home = self.root / 'B'
        self.assertIn(ready, self.view(letter))
        self.view(ready, '确认=交付物品+交付物品', '!', failed=True)
        self.home = self.root / 'A'
        result = inspect(ready, '确认=交付物品+交付物品', mode='!')
        self.assertEqual(len(set(result['event_ids'])), 2)
        self.home = self.root / 'B'
        for obj in books:
            self.assertIn(obj, self.view('list', 'objects', self.guild_code))

    def test_a_way_to_pass_a_book_does_not_pass_the_book(self):
        def inspect(ref, *args, mode='?'):
            return json.loads(self.view(ref, *args, '--format', 'json', mode))

        def path(ref, name):
            return next(p['ref'] for p in inspect(ref)['paths'] if p['title'].startswith(name))

        mint = path(self.guild_code, '创造唯一物')
        bob = self.cli('B', '--brief', 'me')['member_id']
        give = path(bob, '交付唯一物')
        again = inspect(give, '接收人=')['command_id']
        pass_on = inspect(give, '--then', again, '--into', '物品')['command_id']
        plan = inspect(mint, '--then', pass_on, '--into', '物品')['command_id']
        open_plan = inspect(plan, '2.接收人=')['command_id']
        both = inspect(open_plan, '2.接收人,3.接收人=' + bob)['command_id']
        self.assertEqual(inspect(both, '3.接收人=')['command_id'], plan)
        self.assertEqual(inspect(both, '--step', '3')['command_id'], give)
        self.view(plan, '3.确认=交付物品', '?', failed=True)
        self.view(plan, '3.接收人=' + bob, '确认=创造', '!', failed=True)
        self.view(plan, '4.接收人=' + bob, '?', failed=True)
        self.view(plan, '!', failed=True)
        created = inspect(plan, '确认=创造', mode='!')
        book, offer = created['object_id'], created['next_command']
        self.assertIn(book, self.view(offer))
        letter = json.loads(self.view('send', bob, '--format', 'json', body=offer.encode()))['message']
        self.home = self.root / 'B'
        self.assertIn(offer, self.view(letter))
        self.assertIn(book, self.view(offer))
        self.assertNotIn(book, self.view('list', 'objects', self.guild_code))
        alice = self.cli('A', '--brief', 'me')['member_id']
        onward = inspect(offer, '接收人=')['command_id']
        self.view(onward, '接收人=' + alice, '确认=交付物品', '!', failed=True)
        self.home = self.root / 'A'
        self.view(offer, '!', failed=True)
        result = inspect(offer, '确认=交付物品', mode='!')
        self.assertIn(book, self.view(result['next_command']))
        self.view(result['next_command'], '接收人=' + bob, '确认=交付物品', '!', failed=True)
        self.home = self.root / 'B'
        self.assertIn(book, self.view('list', 'objects', self.guild_code))
        self.view(onward, '接收人=' + alice, '确认=交付物品', '!')
        self.assertNotIn(book, self.view('list', 'objects', self.guild_code))

    def test_choose_a_reader_from_a_letter_without_passing_on_an_answer_or_a_book(self):
        def read(*args, mode=(), body=''):
            return json.loads(self.view(*args, '--format', 'json', *mode, body=body.encode()))

        def inspect(*args):
            return read(*args, mode=('?',))

        guild = self.guild_code
        bob = self.cli('B', '--brief', 'me')['member_id']
        alice = self.cli('A', '--brief', 'me')['member_id']
        book = re.search(r'⟬O\d+⟭', self.view('create', 'object', guild))[0]
        offer = next(p['ref'] for p in inspect(book)['paths'] if p['title'].startswith('交付唯一物'))
        onward = inspect(offer, '物品=')['command_id']
        chain = inspect(offer, '--then', onward, '--into', '物品')['command_id']
        papers, authors = read('list', 'articles', guild, '--keyword', '春天')['answer_roles']
        self.view(papers, '--then', chain, '--into', '接收人', '?', failed=True)
        self.view(authors, '--then', chain, '--into', '确认', '?', failed=True)
        self.view(authors, '--then', chain, '--into', '接收人', '!', failed=True)
        with patch('skills.yonder.scripts.client.cli_questions.Reading.projection', side_effect=AssertionError('no answers')):
            plan = inspect(authors, '--then', chain, '--into', '接收人,2.接收人')['command_id']
            self.assertEqual(inspect(plan, '接收人,2.接收人=')['command_id'], chain)
            self.assertIn('--pick 2.接收人=', self.view(plan))
            letter = read('send', bob, body='传给谁？' + plan)['message']
        self.home = self.root / 'B'
        self.assertIn(plan, self.view(letter))
        self.assertIn(authors, self.view(plan))
        with patch('skills.yonder.scripts.client.cli_questions.Reading.projection', side_effect=AssertionError('no answers')):
            self.assertEqual(read('list', 'methods', letter)['items'][0]['via'], plan)
            own = inspect(plan, '接收人,2.接收人=')['command_id']
            reply = read('send', alice, body='我想这样传：' + own)['message']
            trial = self.view('list', 'methods', reply, '--for', authors)
            self.assertIn(f"{authors} --then {own} --into 2.接收人 '?'", trial)
            self.assertNotIn('--into 2.物品', trial)
        self.view(plan, '--pick', '接收人=' + bob, failed=True)
        self.view('publish', 'article', guild, '春天', body=b'ice')
        self.view(plan, '--pick', '接收人=' + alice, failed=True)
        ready = read(plan, '--pick', '接收人=' + bob)['command_id']
        self.view(ready, '确认=交付物品', '!', failed=True)  # Knowing the address is not holding the book.
        self.home = self.root / 'A'
        self.view('publish', 'article', guild, '春天', body=b'snow')
        self.view(plan, '接收人=' + bob, '确认=交付物品', '!', failed=True)
        self.view(plan, '--pick', '接收人=' + bob, '?', failed=True)
        self.view(plan, '--pick', '接收人=' + bob, '!', failed=True)
        self.assertEqual(read(plan, '--pick', '接收人=' + bob)['command_id'], ready)
        both = read(plan, '--pick', '接收人,2.接收人=' + bob)['command_id']
        self.assertEqual(both, inspect(chain, '接收人,2.接收人=' + bob)['command_id'])
        self.assertIn(book, self.view('list', 'objects', guild))
        receipt = read(ready, '确认=交付物品', mode=('!',))
        self.assertIn(authors, self.view(receipt['next_command']))
        self.assertNotIn(book, self.view('list', 'objects', guild))

    def test_a_new_studio_does_not_admit_the_next_reader_by_itself(self):
        def path(ref, name):
            page = json.loads(self.view(ref, '--format', 'json', '?'))
            return next(p['ref'] for p in page['paths'] if p['title'].startswith(name))

        bob = self.cli('B', '--brief', 'me')['member_id']
        book = re.search(r'⟬O\d+⟭', self.view('create', 'object', self.guild_code))[0]
        open_book = path(book, '开辟内部空间')
        invite = path(bob, '赋予进入资格')
        self.view(open_book, '--then', invite, '--into', '居民', failed=True)
        self.view(open_book, '名称=原野', '--then', invite, '--into', '空间', '!', failed=True)
        plan = self.view(open_book, '名称=原野', '--then', invite, '--into', '空间')
        opened = self.view(re.search(r'⟬C\d+⟭', plan)[0], '确认=开辟', '!')
        space = re.search(r'⟬S\d+⟭', opened)[0]
        grant = re.search(r'⟬C\d+⟭', opened)[0]
        self.assertIn(space, self.view(grant))
        self.home = self.root / 'B'
        self.view('enter', space, failed=True)
        self.home = self.root / 'A'
        self.view(grant, '!', failed=True)
        self.view(grant, '确认=赋予', '!')
        self.home = self.root / 'B'
        self.assertNotIn(space, self.view('list', 'spaces', self.guild_code))
        self.view('enter', space)

    def test_open_a_book(self):
        guild = self.guild_code
        book = re.search(r'⟬O\d+⟭', self.view('create', 'object', guild))[0]
        opened = self.view('open', 'interior', book, '--title', '原野')
        ref = re.search(r'⟬S\d+⟭', opened)[0]
        self.assertIn(ref, self.view('list', 'passages', guild))
        self.view('enter', ref)
        bob = self.cli('B', '--brief', 'me')['member_id']
        self.view('grant', 'entry', ref, '--member', bob)
        star = re.search(r'⟬O\d+⟭', self.view('create', 'object', guild))[0]
        self.view('place', 'object', star, '--space', ref)
        self.view('fix', 'object', star, '--space', ref)
        self.assertIn('已固定', self.view('list', 'objects', guild, '--space', ref))
        self.view('unfix', 'object', star, '--space', ref)
        self.assertIn(ref, self.view('list', 'authorities', guild))
        self.view('transfer', 'grant', ref, '--member', bob)
        self.assertNotIn(ref, self.view('list', 'authorities', guild))
        self.home = self.root / 'B'
        self.view('enter', ref)
        self.view('take', 'object', star, '--space', ref)
        self.assertIn(star, self.view('list', 'objects', guild))
        self.view('fix', 'object', star, '--place', '--space', ref)
        self.assertIn(ref, self.view('list', 'authorities', guild))
        self.view('transfer', 'grant', ref, '--shared')
        self.assertIn('在场者共享', self.view('list', 'authorities', guild))

    def test_a_star_can_bring_an_invitation_and_g(self):
        guild = self.guild_code
        star = re.search(r'⟬O\d+⟭', self.view('create', 'object', guild))[0]
        book = re.search(r'⟬O\d+⟭', self.view('create', 'object', guild))[0]
        ref = re.search(r'⟬S\d+⟭', self.view('open', 'interior', book))[0]
        self.view('grant', 'entry', ref, '--object', star, '--acquire')
        self.view('transfer', 'grant', ref, '--object', star)
        self.assertIn('存入 1 G', self.view('deposit', star, '--amount', '1'))
        self.view('fix', 'object', star, '--place')
        self.assertIn('取回', self.view('unfix', 'object', star, '--take'))
        self.view('give', 'object', star, self.cli('B', '--brief', 'me')['member_id'])
        self.home = self.root / 'B'
        details = self.view(star)
        self.assertIn('可用 1 G', details)
        for page in ('passages', 'authorities'):
            self.assertIn(f'list {page} {guild} --object {star}', details)
            listing = self.view('list', page, guild, '--object', star)
            self.assertIn(ref, listing)
            if page == 'passages':
                self.assertIn(f'enter {ref} --object {star} --acquire-only', listing)
        self.assertIn('已取得', self.view('enter', ref, '--object', star, '--acquire-only'))
        self.assertNotIn(ref, self.view('list', 'spaces', guild))
        self.assertIn('已进入', self.view('enter', ref))

    def test_display_a_mark_and_a_poem(self):
        guild = self.guild_code
        hall = re.search(r'⟬S\d+⟭', self.view('list', 'spaces', guild))[0]
        poem = re.search(r'⟬D\d+⟭', self.view('publish', 'article', guild, '星星', body=b'star'))[0]
        mark = re.search(r'⟬Z\d+⟭', self.view('mark'))[0]
        for code in (poem, mark):
            self.assertIn(code, self.view('place', 'reference', hall, code))
        self.home = self.root / 'B'
        self.assertIn(mark, self.view('list', 'displays', hall))
        self.assertIn(poem, self.view('take', 'reference', hall, poem))
        self.assertNotIn(poem, self.view('list', 'displays', hall))
        self.assertIn('star', self.view(poem))
        stanza = poem[:-1] + ':1⟭'
        with patch.object(client_rpc, 'send', side_effect=AssertionError('local references must not use the network')):
            self.assertIn(poem, self.view('list', 'carried', guild))
            for code in (stanza, mark, mark):
                self.view('carry', 'reference', guild, code)
            self.view('carry', 'reference', guild, poem, '--off')
            carried = self.view('list', 'carried', guild)
            self.assertNotIn(poem, carried)
            self.assertIn(stanza, carried)
            self.assertEqual(carried.count(mark), 1)
            self.assertNotIn(mark, self.view('list', 'pins', guild))
        self.assertIn(mark, self.view('list', 'displays', hall))
        self.home = self.root / 'A'
        self.assertNotIn(mark, self.view('list', 'carried', guild))
        with patch('skills.yonder.scripts.client.notebook.Notebook.carry', side_effect=OSError):
            taken = self.view('take', 'reference', hall, mark)
        self.assertIn('已取下', taken)
        self.assertIn(f'carry reference {guild} {mark}', taken)
        self.assertNotIn(mark, self.view('list', 'displays', hall))

    def test_one_mark_from_a_strangers_article_to_the_next_reader(self):
        def code(kind, text):
            return re.search(rf'⟬{kind}\d+⟭', text)[0]

        def paths(ref):
            data = json.loads(self.view(ref, '--format', 'json', '?'))
            return {p['title']: p['ref'] for p in data['paths']}

        guild = self.guild_code
        alice, bob = (self.cli(who, '--brief', 'me')['member_id'] for who in 'AB')
        mark = code('Z', self.view('create', 'object', guild))
        self.view('send', mark, '--describe', body=b'first, private later')
        self.view('send', mark, '--describe', body=b'read me')
        article = code('D', self.view('publish', 'article', guild, '在河上', body=f'那本书 {mark}'.encode()))
        space = code('S', self.view('open', 'interior', mark, '--title', '河心'))
        self.home = self.root / 'B'
        found = code('Z', self.view(article))
        with patch.object(client_rpc, 'send', side_effect=AssertionError('exploration must stay local')):
            obj = code('O', self.view(found))
            routes = paths(found)
            self.assertIn('read object ' + found, routes['核对物件、说明与可见的内部空间'])
            other = paths(obj)
            for name in ('交付唯一物 · 物品', '它曾经有过哪些说明？', '我经手的迁移', '提到这里的原件'):
                self.assertEqual(routes[name], other[name])
            self.assertNotIn(space, str(routes))
            self.view('give', 'object', alice, bob, failed=True)
            free = code('Z', self.view('mark'))
            self.view('give', 'object', free, alice, failed=True)
            self.view('list', 'story', free, failed=True)
        check = self.view('read', 'object', found)
        self.assertIn('read me', check)
        self.assertNotIn(space, check)
        self.assertNotIn('private later', self.view('list', 'story', found))
        self.assertIn('没有经手', self.view(routes['我经手的迁移']))
        self.assertIn(article, self.view(routes['提到这里的原件']))
        self.assertIn(article, self.view('mentions', obj))
        self.assertIn(found, self.view('carry', 'reference', guild, obj))
        self.view('give', 'object', found, alice, failed=True)
        self.view('send', found, '--describe', body=b'not mine', failed=True)
        self.home = self.root / 'A'
        self.assertNotIn(space, self.view('read', 'object', mark))
        self.view('enter', space)
        self.assertIn(space, self.view('read', 'object', mark))
        self.view('give', 'object', mark, bob)
        self.home = self.root / 'B'
        self.view('send', found, '--describe', body=b'next chapter')
        self.assertIn('next chapter', self.view(obj))
        versions = routes['它曾经有过哪些说明？'][:-1] + ':版本⟭'
        receipt = code('E', self.view(versions))
        self.assertIn('next chapter', self.view(receipt))
        self.assertIn('next chapter', self.view(paths(receipt)['哪些说明用过同一份原文？']))
        self.assertNotIn(space, self.view('read', 'object', found))
        self.view('give', 'object', found, alice)
        self.assertIn(alice, self.view('list', 'movements', found))
        self.assertIn(alice, self.view(routes['我经手的迁移']))

    def test_choose_a_birth_mark_not_just_any_mark_and_reuse_a_whole_letter(self):
        def read(*args, mode=()):
            return json.loads(self.view(*args, '--format', 'json', *mode))

        def menu(ref, title):
            paths = read(ref, mode=('?',))['paths']
            directory = next(p['ref'] for p in paths if p['title'].startswith(title))
            return [dict((b['name'], b['value']) for b in row['bindings']) for row in read(directory, '--all')['items']]

        guild = self.guild_code
        bob = self.cli('B', '--brief', 'me')['member_id']
        created = self.view('create', 'object', guild)
        obj, mark = (re.search(rf'⟬{k}\d+⟭', created)[0] for k in 'OZ')
        free = read('mark')['mark']
        give = next(row['命令'] for row in menu(bob, '相关命令') if row['名称'] == "'交付唯一物'")
        self.view(give, '物品=' + free, failed=True)
        self.assertEqual(read(give, '物品=' + mark), read(give, '物品=' + obj))
        self.assertIn(obj, self.view('list', 'objects', guild))
        letter = re.search(r'⟬M\d+⟭', self.view('send', bob, body=f'传给下一位 {mark}'.encode()))[0]
        with patch.object(client_rpc, 'send', side_effect=AssertionError('do not read the letter')):
            rows = menu(letter, '若是我写的')
            sign = next(r['命令'] for r in rows if '签署承诺' in r['名称'])
            self.assertIn(letter, self.view(sign))
        pledge = self.view(sign, '对象=' + guild, '确认=复用原文', '!')
        self.assertIn(mark, self.view(re.search(r'⟬V\d+⟭', pledge)[0]))

    def test_letter_holds_a_star_until_its_recipient_takes_it(self):
        star = self.view('create', 'object', self.guild_code)
        obj, mark = (re.search(rf'⟬{kind}\d+⟭', star)[0] for kind in 'OZ')
        peer = self.cli('B', '--brief', 'me')['member_id']
        body = f'那颗星星 {obj}，送给你。再看一眼 {mark}。'.encode()
        self.view('send', peer, '--object', obj, '--temporary', body=body, failed=True)
        self.view('send', peer, '--object', obj, body=body)
        self.home = self.root / 'B'
        mid = re.search(r'⟬M\d+⟭', self.view('list', 'mail', self.guild_code))[0]
        original = self.view(mid)
        self.assertIn(f'take object {obj} --from {mid}', original)
        self.assertIn(body.decode(), original)
        self.view('take', 'object', obj, '--from', mid)
        text = self.view(mid)
        self.assertIn('已取走', text)
        self.assertNotIn(obj, text)
        self.assertIn(body.decode().replace(obj, mark), text)

    def test_a_star_can_be_named_in_another_book_without_changing_hands(self):
        star = self.view('create', 'object', self.guild_code)
        obj, mark = (re.search(rf'⟬{kind}\d+⟭', star)[0] for kind in 'OZ')
        self.assertIn(mark, self.view(obj))
        self.assertIn(obj, self.view(mark))
        peer = self.cli('B', '--brief', 'me')['member_id']
        self.view('send', peer, body=obj.encode(), failed=True)
        self.view('send', peer, body=f'那颗星星 {mark}，还是 {mark}。'.encode())
        with patch.dict(os.environ, HOME=str(self.root / 'fresh')):
            self.home = self.root / 'B'
            guild = self.guild_code
            room = re.search(r'⟬R\d+⟭', self.view('list', 'chats', guild))[0]
            first, second = re.findall(r'⟬Z\d+⟭', self.view(room))
            self.assertEqual(first, second)
            other = re.search(r'⟬O\d+⟭', self.view(first))[0]
            self.assertIn(first, self.view(other))
            self.assertNotIn(other, self.view('list', 'objects', guild))
            self.view('publish', 'article', guild, '北辰', body=first.encode())
            self.assertIn('北辰', self.view('mentions', first))
        self.home = self.root / 'A'
        self.assertIn(obj, self.view('list', 'objects', self.guild_code))

    def test_explore_local_rules_and_read_a_question_one_page_at_a_time(self):
        def read(*args, mode=()):
            return json.loads(self.view(*args, '--format', 'json', *mode))

        def paths(code):
            return {p['title']: p['ref'] for p in read(code, mode=('?',))['paths']}

        guild = self.guild_code
        doc = re.search(r'⟬D\d+⟭', self.view('publish', 'article', guild, '北湖', body=b'ice'))[0]
        with patch('skills.yonder.scripts.client.client_rpc.send', side_effect=AssertionError('offline')):
            hall = paths(guild)
            passage = paths(doc[:-1] + ':1⟭')
            self.assertEqual(passage['整件'], doc)
            self.assertNotEqual(passage['提到这里的原件'], passage['提到整件的原件'])
            self.assertFalse(any('⟬C' in code for code in passage.values()))
            directory = hall['命令目录']
            page = read(directory, '--limit', '1')
            self.assertEqual(page['question_id'], directory)
            self.assertEqual(len(page['items']), 1)
            self.assertNotEqual(read(directory, '--next')['items'], page['items'])
        published = hall['书架']
        author = read(published, '文献=' + doc)['question_id']
        self.assertEqual(read(author, '--limit', '1')['question_id'], author)
        self.view('name', author, '作者=Writer', '文献=Paper')
        role = author[:-1] + ':Writer⟭'
        with patch('skills.yonder.scripts.client.client_rpc.send', side_effect=AssertionError('offline')):
            self.assertEqual(read(published, '文献=' + doc, mode=('?',))['question_id'], author)
            self.view(published, '文献=' + doc, '文献=' + doc, '?', failed=True)
            about = read(role, mode=('?',))
            self.assertEqual(about['subject'], role)
            self.assertIn(role, about['answer_roles'])
            self.assertEqual(paths(role)['逐份核对依据'], f'yonder {author} --evidence')
            self.assertIn(f"yonder {author} Paper= '?'", self.view(role, '?'))
            opened = read(author, 'Paper=', mode=('?',))
            self.assertEqual(opened['question_id'], published)
            self.assertEqual(opened['question_id'], read(author, '文献=', mode=('?',))['question_id'])
            self.view(author, '文献=', 'Paper=', '?', failed=True)
        records, proof = read(author), read(author, '--evidence')
        writer = next(b['value'] for b in records['items'][0]['bindings'] if b['name'] == 'Writer')
        self.assertIn(doc, self.view(published, '作者=' + writer))
        self.assertEqual(records['answer_roles'], proof['answer_roles'])
        self.assertEqual(records['items'][0]['bindings'], proof['items'][0]['bindings'])
        self.assertEqual(proof['filters']['bindings'], [dict(name='Paper', value=doc)])
        self.assertEqual(read(role)['items'][0]['value'], writer)
        self.assertIn('Writer=', self.view(author))
        self.assertIn(doc, self.view(published, '作者=' + published[:-1] + ':作者⟭'))

    def test_follow_a_revision_both_ways_and_distinguish_the_references_in_one_paragraph(self):
        def paths(subject):
            page = json.loads(self.view(subject, '--format', 'json', '?'))
            return {p['title']: p['ref'] for p in page['paths']}

        guild = self.guild_code
        first = re.search(r'⟬D\d+⟭', self.view('publish', 'article', guild, '初见', body=b'North'))[0]
        peer = self.cli('B', '--brief', 'me')['member_id']
        self.view('watch', first)
        revision = self.view('publish', 'article', guild, '再访', '--revision-of', first,
                             body=f'出处 {first}\n\n同行 {peer}'.encode())
        second = re.search(r'⟬D\d+⟭', revision)[0]
        passage = second[:-1] + ':2⟭'
        with patch('skills.yonder.scripts.client.client_rpc.send', side_effect=AssertionError('offline')):
            article = paths(second)
            section = paths(passage)
            self.assertNotIn('直接前作', section)
            self.assertNotIn('作者', section)
            self.assertNotEqual(section['提到这里的原件'], article['提到这里的原件'])
        self.assertIn(first, self.view(second))
        self.assertIn(second, self.view('mentions', first))
        excerpt = self.view(passage)
        self.assertIn(peer, excerpt)
        self.assertNotIn(first, excerpt)
        self.assertIn(second, self.view(paths(peer)['提到这里的原件']))
        self.view('create', 'memory-key', guild)
        self.view('send', 'me', guild, body=f'明年再看 {passage}'.encode())
        command = section['在这座公会的信箱里找'].split()
        self.assertIn('明年再看', self.view(*command[1:]))

    def test_time_and_freedom(self):
        def method(ref, title):
            page = json.loads(self.view(ref, '--format', 'json', '?'))
            return next(p['ref'] for p in page['paths'] if p['title'].startswith(title) and p['ref'].startswith('⟬C'))

        peer = self.cli('B', '--brief', 'me')['member_id']
        guild = self.guild_code
        doc = re.search(r'⟬D\d+⟭', self.view('publish', 'article', guild, '晨间', body=b'ice'))[0]
        eternal = method(doc, '赋予永恒')
        self.view(eternal, '金额=1', '?')
        self.assertIn('消逝', self.view('read', 'life', doc))
        self.view(eternal, '金额=1', '确认=永恒', '!')
        self.assertIn('已永恒', self.view('read', 'life', doc))
        accuse = method(peer, '指控')
        self.view(accuse, '金额=2', '?')
        self.assertIn('0 G', self.view('read', 'stance', peer))
        self.view(accuse, '金额=2', '确认=指控', '!')
        self.assertIn('2 G', self.view('read', 'stance', peer))
        ledger = self.view('list', 'history', guild)
        self.assertIn('赋予永恒', ledger)
        self.assertIn('指控', ledger)
        receipt = re.search(r'指控 2 G.*凭据 (⟬E\d+⟭)', ledger)[1]
        self.assertIn(peer, self.view(receipt))
        self.home = self.root / 'B'
        state = self.view('read', 'accusations', guild)
        quote = re.search(r'⟬E\d+⟭', state)[0]
        clear = method(quote, '消除指控')
        self.cli('B', 'claim-ubi', '--amount', '1')
        self.view(clear, '金额=1', '确认=消除', '!')
        self.assertIn('没有', self.view('read', 'accusations', guild))

    def test_follow_a_form_without_acting_for_its_recipient(self):
        def path(ref, title):
            page = json.loads(self.view(ref, '--format', 'json', '?'))
            return next(p['ref'] for p in page['paths'] if p['title'].startswith(title))

        guild = self.guild_code
        self.assertIn(guild, self.view())
        self.assertIn('实施', self.view('?'))
        doc = re.search(r'⟬D\d+⟭', self.view('publish', 'article', guild, '北湖', body=b'ice'))[0]
        author = self.cli('A', '--brief', 'me')['member_id']
        peer = self.cli('B', '--brief', 'me')['member_id']
        published = path(guild, '书架')
        watch = path(doc, '关注修订')
        article = self.view(doc)
        self.assertNotIn(watch, article)
        self.assertNotIn('list revisions', article)
        self.assertIn('未实施', self.view(watch))
        self.assertIn(doc, self.view(watch, '?'))
        self.assertNotIn(doc, self.view('list', 'watches', guild))
        self.assertIn(author, self.view(published[:-1] + ':作者⟭', '文献=' + doc))
        q = json.loads(self.view(published, '文献=' + doc, '--format', 'json', '?'))['question_id']
        self.assertIn(doc, self.view(q, '作者=' + author))
        self.view(q, '!', failed=True)
        send = path(peer, '寄信')
        self.view(send, '!', failed=True)
        self.view(send, '收件人=' + author, '正文=hi', '!', failed=True)
        body = f'看看 {watch} 和 {q} !'
        filled = json.loads(self.view(send, '正文=' + body, '--format', 'json'))['command_id']
        self.assertIn(body, self.view(filled))
        letter = json.loads(self.view(filled, '--format', 'json', '!'))['message']
        self.home = self.root / 'B'
        self.assertIn(body, self.view(letter))
        self.assertIn(doc, self.view(watch))
        self.assertIn(author, self.view(q))
        self.assertNotIn(doc, self.view('list', 'watches', guild))
        self.view(watch, '!')
        self.assertIn(doc, self.view('list', 'watches', guild))
        self.home = self.root / 'A'
        self.assertNotIn(doc, self.view('list', 'watches', guild))

    def test_pass_a_plan_without_signing_for_another_resident(self):
        def inspect(ref, *args, mode='?'):
            return json.loads(self.view(ref, *args, '--format', 'json', mode))

        hall = inspect(self.guild_code)
        directory = next(p['ref'] for p in hall['paths'] if p['title'] == '命令目录')

        def command(name):
            return re.search(r'⟬C\d+⟭', self.view(directory[:-1] + ':命令⟭', f"名称='{name}'"))[0]

        sign = inspect(command('签署承诺'), '对象=' + self.guild_code, '声明=我带一本书')['command_id']
        deliver = command('交付')
        remaining = inspect(sign, '--then', deliver, '--into', '承诺')['command_id']
        self.assertEqual(inspect(remaining, '--step', '1')['command_id'], sign)
        peer = self.cli('B', '--brief', 'me')['member_id']
        letter = json.loads(self.view('send', peer, '--format', 'json', body=remaining.encode()))['message']
        self.home = self.root / 'B'
        self.assertIn(remaining, self.view(letter))
        self.assertIn('我带一本书', self.view(remaining))
        self.assertFalse(self.cli('B', 'promises')['items'])
        signed = inspect(remaining, mode='!')
        self.assertIn(signed['promise_id'], self.view(signed['next_command']))
        self.view(signed['next_command'], '正文=送到', '!', failed=True)
        self.assertNotIn('已交付', self.view(signed['promise_id']))

    def test_an_answer_can_be_a_command_but_never_a_decision(self):
        def path(code, label):
            paths = json.loads(self.view(code, '--format', 'json', '?'))['paths']
            return next(p['ref'] for p in paths if p['title'].startswith(label))

        guild = self.guild_code
        directory = path(guild, '命令目录')
        publish = path(guild, '发表文献')
        self.view(publish, '标题=北湖', '正文=初雪', '!', failed=True)
        published = self.view(publish, '标题=北湖', '正文=初雪', '确认=公开', '--format', 'json', '!')
        doc = json.loads(published)['article_id']
        self.assertIn('初雪', self.view(doc))
        create = path(guild, '留下问题')
        query = f"SELECT 文献 FROM {path(guild, '书架')}"
        saved = json.loads(self.view(create, '查询=' + query, '--format', 'json', '!'))
        self.assertTrue(saved['saved_only'])
        self.assertIn(doc, self.view(saved['question_id']))
        sign = re.search(r'⟬C\d+⟭', self.view(directory[:-1] + ':命令⟭', "名称='签署承诺'"))[0]
        prepared = path(guild, '签署承诺')
        self.assertIn(prepared, self.view(sign, '对象=' + guild))
        filled = json.loads(self.view(prepared, '声明=我来复核', '--format', 'json'))['command_id']
        self.assertNotIn('我来复核', self.view('list', 'promises', guild))
        promise = re.search(r'⟬V\d+⟭', self.view(filled, '!'))[0]
        self.assertIn('我来复核', self.view(promise))
        mint = path(guild, '创造唯一物')
        self.view(mint, '确认=创造', failed=True)
        self.assertIn('confirmation_required', self.view(mint, '!', failed=True))
        self.view('send', guild, '--public', body=mint.encode(), failed=True)


    def test_mark_crosses_address_books_without_an_issuing_guild(self):
        def ask(*args, body=''):
            return json.loads(self.view(*args, '--format', 'json', body=body.encode()))

        original = ask('mark')
        mark = original['mark']
        self.assertEqual(ask(mark), original)
        self.assertIn('不可撤销', self.view(mark))
        self.assertIn('--in', self.view(mark, '?'))
        self.view('withdraw', mark, failed=True)
        self.view('mentions', mark, failed=True)
        peer = self.cli('B', '--brief', 'me')['member_id']
        letter = ask('send', peer, body=f'昨晚又遇到了 {mark}。')
        with patch.dict(os.environ, HOME=str(self.root / 'fresh')):
            self.home = self.root / 'B'
            self.assertNotEqual(ask('mark')['ref'], original['ref'])
            guild = self.guild_code
            room = re.search(r'⟬R\d+⟭', self.view('list', 'chats', guild))[0]
            received = re.search(r'⟬Z\d+⟭', self.view(room))[0]
            self.assertNotEqual(received, mark)
            self.assertEqual(ask(received)['ref'], original['ref'])
            self.assertTrue(ask('mentions', received, '--in', room)['items'])
            self.assertFalse(ask('mentions', received, '--in', guild)['items'])
            self.view('publish', 'article', guild, '远方感', body=received.encode())
        self.home = self.root / 'A'
        self.assertIn('远方感', self.view('mentions', mark, '--in', self.guild_code))
        self.assertIn(mark, self.view(letter['message']))


    def test_reader_unifies_already_registered_questions_with_permuted_leaves(self):
        guild = self.guild_code
        with closing(sqlite3.connect(self.guild / 'guild.sqlite3')) as db:
            initial = db.execute('SELECT count(*) FROM questions').fetchone()[0]
        k = '发表'
        queries = [f'SELECT r.关系 FROM roles r JOIN {k} p ON p.作者=p.作者',
                   f'SELECT r.关系 FROM {k} p JOIN roles r ON p.作者=p.作者 AND r.关系=r.关系']
        for sql, home in zip(queries, ['A', 'B']):
            self.home = self.root / home
            key = json.loads(self.view('ask', '--in', guild, '--format', 'json', body=sql.encode()))['question_id']
            self.view('send', guild, '--public', body=key.encode())
        with closing(sqlite3.connect(self.guild / 'guild.sqlite3')) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM questions').fetchone()[0], initial + 2)
            self.home = self.root / 'A'
            self.view(key)
            self.assertEqual(db.execute('SELECT count(*) FROM questions').fetchone()[0], initial + 1)

    def test_shared_questions_merge_without_rewriting_the_letter(self):
        def ask(sql):
            return json.loads(self.view('ask', '--in', guild, '--format', 'json', body=sql.encode()))['question_id']

        guild = self.guild_code
        k = '发表'
        with closing(sqlite3.connect(self.guild / 'guild.sqlite3')) as db:
            initial = db.execute('SELECT count(*) FROM questions').fetchone()[0]
        one = ask(f'SELECT 作者 FROM {k}')
        two = ask(f'SELECT b.作者 FROM {k} a JOIN {k} b ON a.作者=b.作者')
        self.assertNotEqual(one, two)
        with closing(sqlite3.connect(self.guild / 'guild.sqlite3')) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM questions').fetchone()[0], initial)
            self.view('send', guild, '--public', body=two.encode())
            self.assertEqual(db.execute('SELECT count(*) FROM questions').fetchone()[0], initial + 1)
            self.assertFalse(db.execute('SELECT * FROM question_aliases').fetchall())
            self.view('send', guild, '--public', body=one.encode())
            self.assertEqual(db.execute('SELECT count(*) FROM questions').fetchone()[0], initial + 1)
            self.assertEqual(db.execute('SELECT count(*) FROM question_aliases').fetchone()[0], 1)
        self.assertEqual(json.loads(self.view(two, '--format', 'json'))['question_id'], one)
        self.view('send', guild, '--public', body=two.encode())
        self.assertEqual(json.loads(self.view(two, '--format', 'json', '?'))['question_id'], one)

    def test_plan_cache_failure_does_not_lose_the_question(self):
        def ask():
            return self.view('ask', '--in', self.guild_code, body='SELECT 关系 FROM roles'.encode())

        expected = ask()
        with patch('skills.yonder.scripts.client.cli_cq.plan', side_effect=OSError):
            self.assertEqual(ask(), expected)

    def test_redundant_joins_and_composed_questions(self):
        guild = self.guild_code
        self.view('publish', 'article', guild, '湖', body=b'ice')
        self.view('publish', 'article', guild, '海', body=b'sea')
        k = json.loads(self.view('list', 'articles', guild, '--format', 'json'))['question_id']

        def ask(sql, *opts):
            return json.loads(self.view('ask', *opts, '--format', 'json', body=sql.encode()))

        direct = ask(f'SELECT 作者 FROM {k}')
        identity = direct['mathematical_id']
        self.assertTrue(identity)
        self.assertEqual(identity, ask(f'SELECT 作者 FROM {k} WHERE 文献 IN (SELECT 文献 FROM {k})')['mathematical_id'])
        self.assertNotEqual(identity, ask(f'SELECT 文献 FROM {k}')['mathematical_id'])
        sql = f'SELECT a.作者 FROM {k} a' + ''.join(f' JOIN {k} b{i} ON b{i}.作者=a.作者' for i in range(70))
        wide = ask(sql)
        self.assertEqual(wide['mathematical_id'], identity)
        self.assertEqual(wide['items'], direct['items'])
        self.assertNotEqual(wide['question_id'], direct['question_id'])
        q = wide['question_id']
        # The unreduced expression would expand past the node's 1024-leaf limit.
        for _ in range(4):
            joined = ask(f'SELECT a.* FROM {q} a JOIN {q} b ON a.作者=b.作者')
            self.assertEqual(joined['items'], direct['items'])
            self.assertEqual(joined['mathematical_id'], identity)
            q = joined['question_id']
        small = ask(f'SELECT a.作者 FROM {k} a JOIN {k} b ON a.作者=b.作者')
        proofs = json.loads(self.view(small['question_id'], '--evidence', '--format', 'json'))
        self.assertEqual(len(proofs['items']), 4)
        self.assertEqual(proofs['mathematical_id'], identity)

    def test_a_citation_question_in_a_letter(self):
        def ask(*args, sql=''):
            return json.loads(self.view(*args, '--format', 'json', body=sql.encode()))

        guild = self.guild_code
        book = re.search(r'⟬D\d+⟭', self.view('publish', 'article', guild, '北湖', body=b'ice'))[0]
        published = ask('list', 'articles', guild)['question_id']
        sql = f'SELECT p.作者 AS Observer, c.所引文献 AS 记录 FROM citations c JOIN {published} p ON p.文献=c.文献'
        saved = ask('ask', '--save-only', sql=sql)
        self.assertTrue(saved['saved_only'])
        empty = ask('ask', sql=sql)
        self.assertFalse(empty['items'])
        q = empty['question_id']
        self.assertEqual(saved['question_id'], q)
        self.assertIn(sql, self.view(q, '?'))
        self.view('publish', 'article', guild, '再访', body=book.encode())
        filled = ask(q, '记录=' + book)
        self.assertTrue(filled['items'])
        self.assertIn(book, self.view(filled['question_id'], '--evidence'))
        alias = ask('ask', sql=sql.replace('Observer', '观测者'))
        self.assertEqual(alias['mathematical_id'], empty['mathematical_id'])
        self.assertEqual(ask(published, '文献=' + book)['mathematical_id'],
                         ask('ask', sql=f'SELECT * FROM {published} WHERE 文献={book}')['mathematical_id'])
        peer = self.cli('B', '--brief', 'me')['member_id']
        letter = json.loads(self.view('send', peer, '--format', 'json', body=filled['question_id'].encode()))
        self.home = self.root / 'B'
        self.assertIn(filled['question_id'], self.view(letter['message']))
        self.assertIn('Observer', self.view(filled['question_id']))
        self.view('name', q, '记录=Source')
        self.assertEqual(ask(q, 'Source=' + book)['items'], ask(q, '记录=' + book)['items'])
        local = f'SELECT o.Source AS Reading FROM {q} o'
        self.assertEqual(ask('ask', sql=local)['question_id'], ask('ask', sql=local.replace('Source', '记录'))['question_id'])
        self.view('name', q)

    def test_an_empty_column_leads_to_living_questions(self):
        def read(*args, mode=()):
            return json.loads(self.view(*args, '--format', 'json', *mode))

        def publish(title, body):
            return re.search(r'⟬D\d+⟭', self.view('publish', 'article', guild, title, body=body.encode()))[0]

        def paths(code):
            return {p['title']: p['ref'] for p in read(code, mode=('?',))['paths']}

        guild = self.guild_code
        seed = publish('春天', 'spring')
        mentions = read('mentions', seed, '--limit', '1')
        column, = mentions['answer_roles']
        published = paths(guild)['书架']
        authors = read(published, '文献=' + column, mode=('?',))['question_id']
        empty = read(authors)
        self.assertFalse(empty['items'])
        paper, writer = empty['answer_roles']
        self.view('name', authors, '作者=Writer')
        alias = writer.replace('作者', 'Writer')
        with patch('skills.yonder.scripts.client.client_rpc.send', side_effect=AssertionError('offline')):
            works = read(published, '作者=' + alias, mode=('?',))['question_id']
            self.assertEqual(works, read(published, '作者=' + writer, mode=('?',))['question_id'])
        first, second = publish('上游', seed), publish('下游', seed)
        self.assertEqual(len(read(mentions['question_id'])['items']), 1)
        self.assertEqual(len(read(authors)['items']), 2)
        self.assertEqual(len(read(works)['items']), 3)
        self.assertIn(first, self.view(mentions['question_id'], '--next'))
        self.assertIn(second, self.view(paper))

    def test_intersection_of_citations_keeps_pairs_and_exact_locations(self):
        def read(*args, sql=''):
            return json.loads(self.view(*args, '--format', 'json', body=sql.encode()))

        def publish(title, body):
            return re.search(r'⟬D\d+⟭', self.view('publish', 'article', guild, title, body=body.encode()))[0]

        def rows(page):
            return [dict((b['name'], b['value']) for b in row['bindings']) for row in page['items']]

        guild = self.guild_code
        a, b = publish('湖', 'a'), publish('海', 'b')
        books = read('ask', '--in', guild, sql='SELECT 文献, 所引文献 AS 原作 FROM citations')['question_id']
        places = read('ask', '--in', guild, sql='SELECT 所引位置 AS 原作, 文献 FROM citations')['question_id']
        self.view('name', books, '原作=Source')
        self.assertFalse(read('intersect', books, places)['items'])
        x = publish('水路', f'{a[:-1]}:1⟭ {b}')
        y = publish('湖畔', a)
        # Both questions contain x and a, but x cites only a paragraph of a.
        page = read('intersect', places, books, places, '--limit', '1')
        q = page['question_id']
        self.assertTrue(page['has_more'])
        rest = read(q, '--next')
        expected = [dict(文献=x, 原作=b), dict(文献=y, 原作=a)]
        self.assertCountEqual(rows(page) + rows(rest), expected)
        manual = read('ask', sql=f'SELECT a.文献, a.原作 FROM {books} a JOIN {places} b ON a.文献=b.文献 AND a.原作=b.原作')
        self.assertCountEqual(rows(manual), expected)
        with patch('skills.yonder.scripts.client.cli_cq.plan', side_effect=OSError):
            again = read('intersect', books, places)
        self.assertEqual(again['question_id'], q)
        self.assertCountEqual(rows(again), expected)
        self.assertEqual(rows(read(q, '文献=' + x)), [expected[0]])
        self.assertCountEqual([row['value'] for row in read(q[:-1] + ':原作⟭')['items']], [a, b])
        self.assertIn(x, self.view(q, '--evidence'))

    def test_union_keeps_the_routes_to_an_answer_and_the_pair_chosen_for_a_letter(self):
        def read(*args, end=(), body=b''):
            return json.loads(self.view(*args, '--format', 'json', *end, body=body))

        guild = self.guild_code
        a, b = [read('list', 'articles', guild, '--keyword', k)['question_id'] for k in ('上游', '下游')]
        with patch.object(client_rpc, 'send', wraps=client_rpc.send) as send:
            saved = read('union', b, a, b, '--save-only')
        requests = [call.args[5] for call in send.call_args_list if call.args[4] == 'answers']
        self.assertTrue(saved['saved_only'] and requests and all(q.get('describe_only') for q in requests))
        q = saved['question_id']
        self.assertEqual(read('union', a, a)['question_id'], a)
        self.assertIn('任一题', self.view(q, '?'))
        mine = re.search(r'⟬D\d+⟭', self.view('publish', 'article', guild, '上游到下游', body=b'river'))[0]
        self.home = self.root / 'B'
        other = re.search(r'⟬D\d+⟭', self.view('publish', 'article', guild, '下游', body=b'delta'))[0]
        self.home = self.root / 'A'
        bob = self.cli('B', '--brief', 'me')['member_id']
        first = read('union', a, b, '--limit', '1')
        self.assertEqual(first['question_id'], q)
        self.assertNotEqual(first['items'], read(q, '--next')['items'])
        self.assertEqual(len(read(q)['items']), 1)  # Reuse the most recent page size.
        proof = read(q, '--evidence', '--limit', '2')
        self.assertTrue(proof['has_more'])
        proofs = proof['items'] + read(q, '--evidence', '--limit', '2', '--next')['items']
        self.assertCountEqual([r['source'] for r in proofs], [a, b, b])
        authors, books = first['answer_roles']
        self.assertEqual(len(read(authors, '--limit', '5')['items']), 2)
        self.assertIn(other, self.view(q, '作者=' + bob))
        self.assertEqual(len(read('intersect', q, a)['items']), 1)
        both = read('intersect', a, b)['question_id']
        nested = read('union', q, both)['question_id']
        self.assertEqual(len(read('ask', body=f'SELECT 作者 FROM {nested}'.encode())['items']), 2)
        letter = next(p['ref'] for p in read(bob, end=('?',))['paths'] if p['title'].startswith('寄信'))
        blank = read(letter, '收件人=', end=('?',))['command_id']
        addressed = read(authors, '--then', blank, '--into', '收件人', end=('?',))['command_id']
        choices = read(books, '--then', addressed, '--into', '正文', end=('?',))['command_id']
        self.view(choices, '--pick', '收件人=' + bob, '正文=' + mine, failed=True)
        chosen = read(choices, '--pick', '收件人=' + bob, '正文=' + other)
        self.assertIn(other, self.view(chosen['command_id']))
        self.view('send', bob, body=nested.encode())
        self.home = self.root / 'B'
        self.assertEqual(len(read(nested)['items']), 2)

    def test_intersection_is_a_living_question_not_a_page_of_answers(self):
        def read(*args, sql=''):
            return json.loads(self.view(*args, '--format', 'json', body=sql.encode()))

        guild = self.guild_code
        books = [read('list', 'articles', guild, '--keyword', word, '--limit', '1')['question_id']
                 for word in ('上游', '下游', '清晨')]
        a, b, c = [read('ask', '--save-only', sql=f'SELECT 作者 FROM {q}')['question_id'] for q in books]
        with patch.object(client_rpc, 'send', wraps=client_rpc.send) as send:
            saved = read('intersect', c, a, b, '--save-only')
        self.assertTrue(saved['saved_only'])
        queries = [call.args[5] for call in send.call_args_list if call.args[4] == 'answers']
        self.assertTrue(queries and all(q.get('describe_only') for q in queries))
        self.assertEqual(read('intersect', a, a)['question_id'], a)
        self.view('publish', 'article', guild, '上游', body=b'river')
        self.home = self.root / 'B'
        self.view('publish', 'article', guild, '下游', body=b'water')
        self.home = self.root / 'A'
        both = read('intersect', a, b)
        self.assertFalse(both['items'])
        self.view('publish', 'article', guild, '下游的清晨', body=b'morning')
        self.view('publish', 'article', guild, '清晨', body=b'early')
        all_three = read(saved['question_id'])
        self.assertEqual(len(all_three['items']), 1)
        nested = read('intersect', both['question_id'], c)
        self.assertEqual(nested['items'][0]['bindings'], all_three['items'][0]['bindings'])
        self.assertIn('JOIN', self.view(saved['question_id'], '?'))
        counts = [read('ask', sql=f'SELECT 作者, COUNT(*) AS 本 FROM {q} GROUP BY 作者')['question_id'] for q in books]
        self.assertTrue(read('intersect', *counts[:2])['items'])
        self.assertFalse(read('intersect', *counts)['items'])

    def test_intersection_requires_matching_roles_or_explicit_columns(self):
        def read(*args, sql=''):
            return json.loads(self.view(*args, '--format', 'json', body=sql.encode()))

        guild = self.guild_code
        self.view('publish', 'article', guild, '湖', body=b'lake')
        a, b, c = [read('ask', '--in', guild, sql=f'SELECT {role} FROM 发表')['question_id']
                   for role in ('作者', '作者 AS 记录者', '文献 AS 作者')]
        self.view('name', b, '记录者=作者')
        self.assertIn('AS', self.view('intersect', a, b, failed=True))
        self.assertIn('类型', self.view('intersect', a, c, failed=True))
        left, right = a[:-1] + ':作者⟭', b[:-1] + ':作者⟭'
        self.assertIn('每题都选一列', self.view('intersect', a, right, failed=True))
        both = read('intersect', left, right)
        self.assertEqual(both['items'][0]['bindings'][0]['name'], '共同')
        self.assertEqual(read('intersect', right.replace('作者', '记录者'), left)['question_id'], both['question_id'])
        merged = read('union', left, right)
        self.assertEqual(merged['items'][0]['bindings'][0]['name'], '合并')
        self.assertEqual(read('union', right.replace('作者', '记录者'), left)['question_id'], merged['question_id'])
        self.assertIn('AS', self.view('union', a, b, failed=True))
        self.assertIn('类型', self.view('union', a, c, failed=True))
        self.assertIn('每题都选一列', self.view('union', a, right, failed=True))
        mail = read('list', 'mail', guild, '--keyword', 'secret')['question_id']
        self.assertIn('private_question', self.view('intersect', mail, a, failed=True))
        self.assertIn('private_question', self.view('union', mail, a, failed=True))
        self.home = self.root / 'B'
        self.assertIn('unavailable', self.view('intersect', a, b, failed=True))  # Addresses alone grant nothing.
        self.home = self.root / 'A'
        peer = self.cli('B', '--brief', 'me')['member_id']
        self.view('send', peer, body=f'{a} {b}'.encode())
        self.home = self.root / 'B'
        self.assertEqual(read('intersect', right, left)['question_id'], both['question_id'])

    def test_intersection_proof_can_retire_the_redundant_wording(self):
        def read(*args, sql=''):
            return json.loads(self.view(*args, '--format', 'json', body=sql.encode()))

        guild = self.guild_code
        self.view('publish', 'article', guild, '湖', body=b'lake')
        books = read('list', 'articles', guild)['question_id']
        authors = read('ask', sql=f'SELECT 作者 FROM {books}')['question_id']
        cited = read('ask', sql=f'SELECT a.作者 FROM {books} a JOIN citations c ON a.文献=c.所引文献')
        both = read('intersect', authors, cited['question_id'])
        self.assertTrue(cited['mathematical_id'])
        self.assertEqual(both['mathematical_id'], cited['mathematical_id'])
        self.assertNotEqual(both['question_id'], cited['question_id'])
        self.view('send', guild, '--public', body=both['question_id'].encode())
        self.assertEqual(read(both['question_id'])['question_id'], read(cited['question_id'])['question_id'])

    def test_columns_meet_before_their_authors_do(self):
        def read(*args, mode=(), body=''):
            return json.loads(self.view(*args, '--format', 'json', *mode, body=body.encode()))

        def paths(*codes):
            return {p['title']: p['ref'] for p in read(*codes, mode=('?',))['paths']}

        def publish(title, body):
            return re.search(r'⟬D\d+⟭', self.view('publish', 'article', guild, title, body=body.encode()))[0]

        guild = self.guild_code
        left, right, third = [read('list', 'articles', guild, '--keyword', k, '--limit', '1')['answer_roles'][1]
                              for k in ('上游', '下游', '清晨')]
        people = paths(guild)['名册']
        with patch('skills.yonder.scripts.client.client_rpc.send', side_effect=AssertionError('offline')):
            routes = paths(left, right)
            both = routes['共同的人']
            self.assertEqual(paths(right, left)['共同的人'], both)
            three = paths(left, right, third)['共同的人']
            works = paths(guild)['书架']
            self.assertIn('共同的人', paths(people, left))
        self.assertEqual(read(three)['items'], [])
        self.assertIn('ambiguous_column', self.view(works, left, '?', failed=True))
        seed = publish('旧记', 'first')
        north = publish('上游', seed)
        self.home = self.root / 'B'
        south = publish('下游', f'{seed} · {north[:-1]}:1⟭')
        self.home = self.root / 'A'
        self.assertEqual(read(both)['items'], [])
        a, b = (read(c)['items'][0]['value'] for c in (left, right))
        books = [read('list', 'articles', guild, '--keyword', word)['answer_roles'][0] for word in ('上游', '下游')]
        routes = paths(*books)
        back = routes['右边的作品引用了左边哪一篇']
        self.assertIn(north[:-1] + ':1⟭', self.view(back))
        shared = routes['两边的作品都引用过哪一篇']
        self.assertIn(seed, self.view(shared))
        self.assertIn(south, self.view(shared, '--evidence'))
        bridge = routes['哪篇后作同时引用了两边']
        self.assertFalse(read(bridge)['items'])
        later = publish('合读', north + '\n\n' + south)
        self.assertIn(later, self.view(bridge))
        publish('下游', 'later')
        self.assertEqual(read(both)['items'][0]['bindings'][0]['value'], a)
        self.assertFalse(read(three)['items'])
        morning = publish('清晨', 'dawn')
        self.assertIn(morning, self.view(works, '作者=' + three[:-1] + ':共同⟭'))
        self.assertIn(north, self.view(three))
        read('send', b, body=three)
        self.home = self.root / 'B'
        self.assertIn(morning, self.view(three))

    def test_leave_the_way_open_without_passing_on_the_two_searches(self):
        def read(*args, mode=()):
            return json.loads(self.view(*args, '--format', 'json', *mode))

        def preview(*args):
            return read(*args, mode=('?',))

        def shared(*cols):
            return next(p['ref'] for p in preview(*cols)['paths'] if p['title'] == '两边的作品都引用过哪一篇')

        def publish(title, body):
            return re.search(r'⟬D\d+⟭', self.view('publish', 'article', guild, title, body=body.encode()))[0]

        guild = self.guild_code
        left, right = [read('list', 'articles', guild, '--keyword', k)['answer_roles'][0] for k in ('上游', '下游')]
        with patch('skills.yonder.scripts.client.client_rpc.send', side_effect=AssertionError('offline')):
            original = shared(left, right)
            self.assertIn(f"yonder {original} 左文献= 右文献= '?'", self.view(original, '?'))
            half = preview(original, '左文献=')
            self.assertEqual(half['filters']['bindings'], [dict(name='右文献', value=right)])
            open_q = preview(half['question_id'], '右文献=')
            template = open_q['question_id']
            self.assertEqual(template, preview(shared(right, left), '右文献=', '左文献=')['question_id'])
            self.assertNotIn('⟬Q', str(open_q['filters']))
            self.assertIn('左文献:D', open_q['columns'])
            self.assertEqual(len(preview(original)['filters']['bindings']), 2)
            for args in [('左文献=', '左文献='), ('共同出处=',), ('左文献=', '右文献=' + left)]:
                self.view(original, *args, '?', failed=True)
            self.view(original, '左文献=', failed=True)
        peer = self.cli('B', '--brief', 'me')['member_id']
        letter = json.loads(self.view('send', peer, '--format', 'json', body=template.encode()))['message']
        seed = publish('旧记', 'spring')
        first = publish('雨水', seed)
        self.home = self.root / 'B'
        self.assertIn(template, self.view(letter))
        a, b = [read('list', 'articles', guild, '--keyword', k)['answer_roles'][0] for k in ('雨水', '惊蛰')]
        filled = read(template, '左文献=' + a, '右文献=' + b)
        self.assertFalse(filled['items'])
        later = publish('惊蛰', seed)
        q = filled['question_id']
        self.assertEqual(read(q[:-1] + ':共同出处⟭')['items'][0]['value'], seed)
        self.assertIn(later, self.view(q, '--evidence'))
        self.assertEqual(preview(q, '左文献=', '右文献=')['question_id'], template)
        self.home = self.root / 'A'
        self.assertFalse(read(original)['items'])
        self.assertFalse(read(half['question_id'])['items'])
        publish('下游', seed)
        self.assertTrue(read(half['question_id'])['items'])
        self.assertFalse(read(original)['items'])
        self.home = self.root / 'B'
        self.view(original, failed=True)  # The addressee has the new question, not the old one.
        works = read('list', 'articles', guild)['answer_roles'][0]
        rows = read(shared(works, works), '--all')['items']
        self.assertTrue(any([p['value'] for p in row['bindings'][:2]] == [first, later] for row in rows))

    def test_here_is_one_audience_even_when_it_is_the_guild(self):
        def read(*args, mode=(), body=''):
            return json.loads(self.view(*args, '--format', 'json', *mode, body=body.encode()))

        guild = self.guild_code
        peer = self.cli('B', '--brief', 'me')['member_id']
        mark = read('mark')['mark']
        guide = re.search(r'⟬D\d+⟭', self.view('publish', 'article', guild, body='这里没有名字。'.encode()))[0]
        space = re.search(r'⟬S\d+⟭', self.view('create', 'space', guild))[0]
        self.view(space)
        read('send', space, body=mark)
        read('send', peer, body=mark)
        room = re.search(r'⟬R\d+⟭', self.view('list', 'chats', guild))[0]
        read('send', guild, '--public', body=mark)
        read('pin', guide, '无名', '--in', guild)
        self.assertIn(guild, self.view('list', 'spaces', guild))
        seen = set()
        for here in (guild, space, room):
            with patch.object(client_rpc, 'send', side_effect=AssertionError('only offer paths')):
                paths = {p['title']: p['ref'] for p in read(here, mode=('?',))['paths']}
                self.assertEqual('我的入口 · 无名' in paths, here == guild)
                lookup = read(mark, '--in', here, mode=('?',))['paths']
                query = next(p['ref'] for p in lookup if p['title'] == '提到这里的原件')
            item, = read(query)['items']
            seen.add(item['source'])
            self.assertEqual(read(query)['scope'], here)
        self.assertEqual(len(seen), 3)
        self.view(mark, '--in', mark, '?', failed=True)

    def test_one_reading_guide_two_spaces(self):
        def read(*args, body='', mode=()):
            return json.loads(self.view(*args, '--format', 'json', *mode, body=body.encode()))

        guild = self.guild_code
        body = '书架\n\n这里收藏了什么？'
        guide = re.search(r'⟬D\d+⟭', self.view('publish', 'article', guild, '小书房', body=body.encode()))[0]
        self.home = self.root / 'B'
        north = re.search(r'⟬S\d+⟭', self.view('create', 'space', guild))[0]
        south = re.search(r'⟬S\d+⟭', self.view('create', 'space', guild, '南湖'))[0]
        self.assertIn('未命名空间', self.view(north))
        self.assertIn('南湖', self.view('list', 'spaces', guild))
        trial = ('list', 'methods', guide, '--in')
        with patch('skills.yonder.scripts.client.cli_questions.Reading.collect', side_effect=AssertionError('no answers')):
            page = read(*trial, north)
            self.assertEqual(page['scope'], north)
            self.assertEqual(page['body'], body)
            self.assertIn('│ 书架', self.view(*trial, north))
            q = page['mentions']
            other = read(*trial, south)['mentions']
            self.assertNotEqual(q, other)
            self.assertIn(q, self.view(*trial, north))
        self.assertEqual(read(q, mode=('?',))['filters']['scope']['space_id'], north)
        self.view(north)
        self.view('send', north, body=guide.encode())
        self.assertTrue(read(q)['items'])
        self.assertFalse(read(other)['items'])
        self.assertIn('private_question', self.view('send', guild, '--public', body=q.encode(), failed=True))
        self.view(*trial, q, failed=True)
        self.view('leave', north)
        self.view(q, failed=True)

    def test_personal_entrances_do_not_visit_or_copy_the_guide(self):
        def read(*args, body='', mode=()):
            return json.loads(self.view(*args, '--format', 'json', *mode, body=body.encode()))

        guild = self.guild_code
        peer = self.cli('B', '--brief', 'me')['member_id']
        letter = read('send', peer, body='旧址的燕子\n今年的记录')['message']
        guide = re.search(r'⟬D\d+⟭', self.view('publish', 'article', guild, '观测站', body='记录\n\n这里的候鸟'.encode()))[0]
        self.home = self.root / 'B'
        north = re.search(r'⟬S\d+⟭', self.view('create', 'space', guild))[0]
        south = re.search(r'⟬S\d+⟭', self.view('create', 'space', guild))[0]
        section = guide[:-1] + ':2⟭'
        with patch.object(client_rpc, 'send', side_effect=AssertionError('local bookmarks only')):
            self.view('pin', section, '物候', '--in', north)
            self.view('pin', letter, '旧友', '--in', north)
            self.view('pin', section, '旧历', '--in', south)
            self.assertIn('物候', self.view(north, '?'))
            self.assertNotIn('旧友', self.view(south, '?'))
            self.assertNotIn('物候', self.view(south, '?'))
            self.assertFalse(read('list', 'pins', guild)['items'])
            self.assertTrue(read('pin', section, '--off', '--in', north)['removed'])
            self.assertIn('旧历', self.view(south, '?'))
            self.assertNotIn('物候', self.view(north, '?'))
            pin, = [p for p in read(north, mode=('?',))['paths'] if 'work' in p]
            self.assertEqual(pin['ref'], f'yonder list methods {letter} --in {north}')
        with patch('skills.yonder.scripts.client.encounter.visit', side_effect=AssertionError('no visit')):
            self.assertIn('今年的记录', read(*pin['ref'].split()[1:])['body'])
            self.assertIn('这里的候鸟', read('list', 'methods', section, '--in', south)['body'])
        poem = guide[:-1] + ':1⟭'
        north_page, south_page = [read('list', 'methods', poem, '--in', s) for s in (north, south)]
        self.assertFalse(north_page['items'])
        self.assertIn(north_page['mentions'], self.view('list', 'methods', poem, '--in', north))
        self.view(north)
        self.view('send', north, body=f'想起了 {poem}'.encode())
        self.assertTrue(read(north_page['mentions'])['items'])
        self.assertFalse(read(south_page['mentions'])['items'])
        self.home = self.root / 'A'
        self.assertNotIn('旧友', self.view(north, '?'))
        self.view('withdraw', letter, failed=True)
        self.home = self.root / 'B'
        self.view(*pin['ref'].split()[1:])

    def test_borrow_an_enclosed_destination_not_another_persons_decision(self):
        def read(*args, body='', mode=()):
            return json.loads(self.view(*args, '--format', 'json', *mode, body=body.encode()))

        guild = self.guild_code
        peer = self.cli('B', '--brief', 'me')['member_id']
        directory = next(p['ref'] for p in read(guild, mode=('?',))['paths'] if p['title'] == '命令目录')

        def form(title):
            return re.search(r'⟬C\d+⟭', self.view(directory[:-1] + ':命令⟭', f"名称='{title}'"))[0]

        note = read(form('在空间留言'), '正文=燕子到了')['command_id']
        promise = form('签署承诺')
        letter = read('send', peer, body=f'报告 {note}\n请勿代签 {promise}\n再看 {note}')['message']
        self.home = self.root / 'B'
        here = re.search(r'⟬S\d+⟭', self.view('create', 'space', guild))[0]
        trial = ('list', 'methods', letter, '--in', here)
        action, untouched = read(*trial)['items']
        unavailable, _ = read(*trial[:-1], guild)['items']
        self.assertEqual(unavailable['reason'], 'wrong_scope')  # A private note cannot become public.
        self.assertEqual(untouched['reason'], 'wrong_scope')
        self.assertEqual(action['role'], '空间')
        self.assertNotIn('ref', action)
        self.assertIn(f"yonder {note} 空间={here} '?'", self.view(*trial))
        prepared = read(note, '空间=' + here, mode=('?',))['command_id']
        self.assertIn('燕子到了', self.view(prepared, '?'))
        self.assertNotIn('燕子到了', self.view('list', 'messages', here))
        self.view('send', peer, body=prepared.encode(), failed=True)
        self.view(here)
        self.view(prepared, '!')
        self.assertIn('燕子到了', self.view('list', 'messages', here))

    def test_borrow_methods_from_an_article_without_collecting_or_running_them(self):
        def read(*args, body='', mode=()):
            return json.loads(self.view(*args, '--format', 'json', *mode, body=body.encode()))

        def publish(title, body):
            return re.search(r'⟬D\d+⟭', self.view('publish', 'article', guild, title, body=body.encode()))[0]

        guild = self.guild_code
        paper = publish('上游', '今天见到第一只。')
        q = read('ask', '--in', guild, '--save-only', body='SELECT * FROM citations')['question_id']
        cited, citing = q[:-1] + ':所引文献⟭', q[:-1] + ':文献⟭'
        author = read('list', 'articles', guild)['answer_roles'][1]
        work = publish('燕子归来', f'整题 {q}，例子 ⟬⟬Q123:示例⟭⟭\r\n　\r\n谁引用过它？{cited}\n再问 {cited}\n\n它又引了谁？{citing}\n这个人写过什么？{author}')
        self.home = self.root / 'B'
        self.assertIn('list methods ' + work, self.view(work))
        with patch('skills.yonder.scripts.client.cli_questions.QuestionReader.inspect', side_effect=AssertionError('only the work')):
            index = read('list', 'methods', work)['items']
            self.assertEqual([row['via'] for row in index], [cited, citing, author])
            self.assertEqual(index[0]['source'], work[:-1] + ':2⟭')
            self.assertIn('谁引用过它', self.view(index[0]['source']))
            self.assertEqual(read('list', 'methods', index[0]['source'])['items'], index[:1])
        space = self.cli('B', '--brief', 'create-space', 'Atelier')['space_id']
        draft = self.cli('B', '--brief', 'write-draft', space, body=f'笔记\n\n{cited}'.encode())['draft_id']
        section = draft[:-1] + ':2⟭'
        self.assertIn('list methods ' + section, self.view(section))
        self.assertEqual(read('list', 'methods', draft)['items'][0]['source'], section)
        self.view('name', q, '所引文献=旧作')
        alias = q[:-1] + ':旧作⟭'
        with patch('skills.yonder.scripts.client.cli_questions.Reading.collect', side_effect=AssertionError('no answers')):
            first, second, third = read('list', 'methods', work, '--for', paper)['items']
            self.assertEqual(first['via'], alias)
            self.assertEqual(third['reason'], 'type_mismatch')
            self.assertNotEqual(first['ref'], second['ref'])
            self.assertFalse(read('list', 'pins', guild)['items'])
            self.assertIn('核对试填', self.view('list', 'methods', work, '--for', paper))
        self.assertEqual(read(first['ref'], mode=('?',))['filters']['bindings'][0]['value'], paper)
        self.assertFalse(read(first['ref'])['items'])
        later = publish('下游', '另见 ' + paper)
        self.assertIn(later, self.view(first['ref']))
        self.view('pin', alias, '谁引用过它')
        docs = read('list', 'articles', guild)['answer_roles'][0]
        for using in [paper, docs, paper[:-1] + ':1⟭']:
            borrowed = read('list', 'methods', work, '--for', using)['items'][0]['ref']
            personal = next(p for p in read(using, mode=('?',))['paths'] if p.get('via') == alias)
            self.assertEqual(borrowed, personal['ref'])
        mail = read('list', 'mail', guild)['answer_roles'][0]
        self.view('list', 'methods', work, '--for', mail, failed=True)

    def test_find_a_book_by_two_observations_without_sending_them(self):
        def read(*args, body='', mode=()):
            return json.loads(self.view(*args, '--format', 'json', *mode, body=body.encode()))

        def publish(title, body):
            return re.search(r'⟬D\d+⟭', self.view('publish', 'article', guild, title, body=body.encode()))[0]

        guild = self.guild_code
        left, right = read('ask', '--in', guild, '--save-only', body='SELECT 文献, 所引文献 FROM citations')['answer_roles']
        book = publish('归燕', f'序\n\n从{left}问起\n\n它提到过{right}吗？')
        self.home = self.root / 'B'
        north, south = publish('北岸', '昨日'), publish('南岸', '今日')
        args = ('list', 'methods', '--for', north, south)
        with patch('skills.yonder.scripts.client.client_rpc.send', side_effect=AssertionError('offline')):
            self.assertIn('yonder ' + ' '.join(args), self.view(north, south, '?'))
            self.assertIn('yonder list methods --for ' + north, self.view(north, '?'))
        with patch.object(client_rpc, 'send', wraps=client_rpc.send) as send:
            page = read(*args)
            self.assertEqual([c.args[4] for c in send.call_args_list], ['me', 'search'])
            self.assertEqual(set(send.call_args.args[5]) - {'page_size', 'before'}, {'method_inputs'})
        shelf = page['question_id']
        self.assertEqual(page['using'], [north, south])
        item, = page['items']
        self.assertEqual(item['article_id'], book)
        self.assertEqual(item['method_roles'], [left, right])
        self.assertEqual(item['matched_paragraph'], 2)
        self.assertIn(f'yonder list methods {book} --for {north} {south}', self.view(*args))
        self.assertEqual(read(shelf, mode=('?',))['filters'], {'method_inputs': ['D', 'D']})
        self.assertFalse(read('list', 'pins', guild)['items'])
        column = read('list', 'articles', guild, '--keyword', '还没写')['answer_roles'][0]
        self.assertEqual(read('list', 'methods', '--for', column, south)['question_id'], shelf)
        self.assertNotEqual(read('list', 'methods', '--for', north)['question_id'], shelf)
        later = publish('再问', f'{right} {left}')
        self.assertEqual([r['article_id'] for r in read(shelf)['items']], [later, book])
        for i in range(4):
            publish(f'续问{i}', f'{left} {right}')
        self.assertIn(' '.join(args) + ' --next', self.view(*args))
        self.assertEqual(read(*args, '--next')['items'], [item])
        user = self.cli('B', '--brief', 'me')['member_id']
        doc, author = read('list', 'articles', guild)['answer_roles']
        publish('合著', f'{author} 和 {doc}')
        forward = read('list', 'methods', '--for', user, north)
        backward = read('list', 'methods', '--for', north, user)
        self.assertEqual(forward['question_id'], backward['question_id'])
        self.assertEqual(forward['items'][0]['method_roles'], [author, doc])
        self.assertEqual(backward['items'][0]['method_roles'], [doc, author])
        self.view('list', 'methods', failed=True)
        self.view('list', 'methods', book, '--next', failed=True)

    def test_compare_two_observations_with_a_readers_own_or_borrowed_roles(self):
        def read(*args, body='', mode=()):
            return json.loads(self.view(*args, '--format', 'json', *mode, body=body.encode()))

        def publish(title, body):
            return re.search(r'⟬D\d+⟭', self.view('publish', 'article', guild, title, body=body.encode()))[0]

        def preview(*args):
            return read(*args, mode=('?',))

        def try_both(*args):
            return read('list', 'methods', work, '--for', *args)

        guild = self.guild_code
        sql = ('SELECT a.文献 AS 上游, b.文献 AS 下游, a.所引文献 AS 旧记 '
               'FROM citations a JOIN citations b ON a.所引文献 = b.所引文献')
        left, right, seed_role = read('ask', '--in', guild, '--save-only', body=sql)['answer_roles']
        q = left.split(':')[0] + '⟭'
        other = read('list', 'articles', guild)['answer_roles'][0]
        work = publish('怎样读旧记', f'先看{left}，再看{left}。\n\n另有{other}。\n\n与{right}有共同的出处吗？')
        seed = publish('旧记', '春分')
        north, south = publish('北岸', seed), publish('南岸', seed)
        self.home = self.root / 'B'
        self.view('name', q, '上游=北')
        alias = q[:-1] + ':北⟭'
        with patch('skills.yonder.scripts.client.cli_questions.Reading.collect', side_effect=AssertionError('no answers')):
            page = try_both(north, south)
            self.assertEqual(page['using'], [north, south])
            self.assertEqual([i['via'] for i in page['items']], [alias, other, right])
            self.assertEqual(page['items'][1]['reason'], 'unpaired')
            self.assertEqual([p['via'] for p in page['pairs']], [[alias, right], [right, alias]])
            self.assertNotIn(seed_role, str(page))
            direct, reverse = (p['ref'] for p in page['pairs'])
            self.assertNotEqual(direct, reverse)
            self.assertEqual(direct, preview(q, '下游=' + south, '北=' + north)['question_id'])
            self.assertEqual(try_both(south, north)['pairs'][1]['ref'], direct)
            self.assertEqual(len(try_both(north, north)['pairs']), 1)
            self.assertFalse(read('list', 'methods', page['items'][0]['source'], '--for', north, south)['pairs'])
            self.assertIn(f'{alias} ← {north}　{right} ← {south} → {direct}',
                          self.view('list', 'methods', work, '--for', north, south))
        self.assertFalse(read('list', 'pins', guild)['items'])
        self.assertEqual(read(direct[:-1] + ':旧记⟭')['items'][0]['value'], seed)
        self.assertIn(north, self.view(direct, '--evidence'))
        self.assertEqual(preview(direct, '上游=', '下游=')['question_id'], q)
        self.view('pin', alias, '北岸')
        self.view('pin', right, '南岸')
        future = read('list', 'articles', guild, '--keyword', '明年')['answer_roles'][0]
        mail = read('list', 'mail', guild)['answer_roles'][1]
        self.view('list', 'methods', work, '--for', north, mail, failed=True)
        self.view('list', 'methods', work, '--for', north, south, seed, failed=True)
        for inputs in [(north, south), (north, future), (future, future), (north[:-1] + ':1⟭', south)]:
            borrowed = try_both(*inputs)['pairs']
            with patch('skills.yonder.scripts.client.client_rpc.send', side_effect=AssertionError('offline')):
                pinned = [p for p in preview(*inputs)['paths'] if 'via' in p]
                self.assertEqual([p['ref'] for p in pinned], [p['ref'] for p in borrowed])
                self.assertTrue(all(p['using'] == list(inputs) for p in pinned))
                self.assertIn('我的问法', self.view(*inputs, '?'))
        routes = {p['title']: p['ref'] for p in preview(north, future)['paths']}
        shared = routes['两边的作品都引用过哪一篇']
        borrowed = routes['北岸 · 南岸']
        self.assertFalse(read(borrowed)['items'])
        later = publish('明年', seed)
        self.assertIn(later, self.view(borrowed))
        self.assertIn(seed, self.view(shared))
        # Taking both columns from one answer is different from crossing two independent sets.
        another = publish('明年再看', seed)
        same, = try_both(future, future)['pairs']
        rows = read(same['ref'])['items']
        self.assertCountEqual([[p['value'] for p in row['bindings'][:2]] for row in rows],
                              [[later, later], [another, another]])
        self.view('pin', right, '--off')
        self.assertNotIn('我的问法', self.view(north, south, '?'))

    def test_pair_roles_by_type_without_copying_a_private_method(self):
        def read(*args, body='', mode=()):
            return json.loads(self.view(*args, '--format', 'json', *mode, body=body.encode()))

        guild = self.guild_code
        peer = self.cli('B', '--brief', 'me')['member_id']
        books, writers = read('list', 'articles', guild)['answer_roles']
        book = re.search(r'⟬D\d+⟭', self.view('publish', 'article', guild, '北岸', body=b'north'))[0]
        msg = read('send', peer, body=f'谁写的？{books}\n作者：{writers}')['message']
        self.home = self.root / 'B'
        own = re.search(r'⟬D\d+⟭', self.view('publish', 'article', guild, '南岸', body=b'south'))[0]
        pair, = read('list', 'methods', msg, '--for', peer, own)['pairs']
        self.assertEqual(pair['via'], [writers, books])
        self.assertIn(own, self.view(pair['ref']))
        routes = {p['title']: p['ref'] for p in read(peer, own, mode=('?',))['paths']}
        self.assertIn(own, self.view(routes['同一条记录里，两边各是什么角色']))
        wrong, = read('list', 'methods', msg, '--for', peer, book)['pairs']
        self.assertFalse(read(wrong['ref'])['items'])
        self.assertFalse(read('list', 'methods', msg, '--for', own, book)['pairs'])

    def test_methods_follow_the_original_letter_not_a_copy(self):
        def read(*args, body=''):
            return json.loads(self.view(*args, '--format', 'json', body=body.encode()))

        guild = self.guild_code
        peer = self.cli('B', '--brief', 'me')['member_id']
        role = read('ask', '--in', guild, '--save-only', body='SELECT * FROM citations')['answer_roles'][0]
        message = read('send', peer, '--temporary', body=f'翻到这里\n- {role}')['message']
        self.home = self.root / 'B'
        self.assertIn('list methods ' + message, self.view(message))
        docs = read('list', 'articles', guild)['answer_roles'][0]
        path, = read('list', 'methods', message, '--for', docs)['items']
        self.assertEqual(path['source'], message[:-1] + ':L2⟭')
        self.assertIn(role, self.view(path['source']))
        self.assertIn('list methods ' + path['source'], self.view(path['source']))
        self.assertFalse(read('list', 'methods', message[:-1] + ':L1⟭')['items'])
        self.assertFalse(read(path['ref'])['items'])
        self.stop()
        self.start(self.guild)
        self.view('list', 'methods', message, failed=True)
        self.view(path['ref'], failed=True)

    def test_collect_a_role_from_a_letter_then_ask_from_a_book_or_a_whole_column(self):
        def read(*args, body='', mode=()):
            return json.loads(self.view(*args, '--format', 'json', *mode, body=body.encode()))

        def paths(code):
            return {p['title']: p for p in read(code, mode=('?',))['paths'] if 'via' in p}

        guild = self.guild_code
        peer = self.cli('B', '--brief', 'me')['member_id']
        sql = 'SELECT a.文献 AS 左篇, b.文献 AS 右篇, a.所引文献 AS 出处 FROM citations a JOIN citations b ON a.所引文献 = b.所引文献'
        q = read('ask', '--in', guild, '--save-only', body=sql)['question_id']
        message = read('send', peer, '--temporary', body=q)['message']
        seed, paper = [re.search(r'⟬D\d+⟭', self.view('publish', 'article', guild, title, body=b'paper'))[0]
                       for title in ('旧记', '闲谈')]
        self.home = self.root / 'B'
        self.assertIn(q, self.view(message))
        left, source = q[:-1] + ':左篇⟭', q[:-1] + ':出处⟭'
        self.assertIn('pin ' + left, self.view(q, '?'))
        self.assertFalse(paths(seed))
        self.view('pin', left, '还有谁引了同一本书')
        self.view('pin', source, '哪两篇引了它')
        docs, people = read('list', 'articles', guild, '--keyword', '上游')['answer_roles']
        with patch('skills.yonder.scripts.client.client_rpc.send', side_effect=AssertionError('offline')):
            self.assertIn('我的问法', self.view(seed, '?'))
            self.assertIn('哪两篇引了它', self.view('list', 'pins', guild))
            self.assertFalse(paths(people))
            self.assertFalse(paths(peer))
            two = paths(seed)
            self.assertEqual(two['哪两篇引了它']['via'], source)
            matching = two['哪两篇引了它']['ref']
            self.assertEqual(matching, read(q, '出处=' + seed, mode=('?',))['question_id'])
            future = paths(docs)['还有谁引了同一本书']['ref']
            self.assertEqual(future, read(q, '左篇=' + docs, mode=('?',))['question_id'])
            self.assertNotEqual(future, paths(paper)['还有谁引了同一本书']['ref'])
        self.assertEqual(read(future)['items'], [])
        later = re.search(r'⟬D\d+⟭', self.view('publish', 'article', guild, '上游', body=seed.encode()))[0]
        self.assertIn(later, self.view(future))
        self.assertIn(later, self.view(matching, '--evidence'))
        self.view('name', q, '左篇=First')
        alias = q[:-1] + ':First⟭'
        self.view('pin', alias, '共同出处')
        self.assertEqual(paths(docs)['共同出处'], dict(title='共同出处', via=alias, using=docs, ref=future))
        self.assertEqual(len(read('list', 'pins', guild)['items']), 2)
        self.home = self.root / 'A'
        self.assertFalse(paths(seed))
        self.stop()
        self.start(self.guild)
        self.home = self.root / 'B'
        self.view(q, '?', failed=True)
        self.view(future, failed=True)
        with patch('skills.yonder.scripts.client.client_rpc.send', side_effect=AssertionError('offline')):
            self.assertTrue(read('pin', alias, '--off')['removed'])
            self.assertFalse(read('pin', left, '--off')['removed'])
            self.assertEqual(list(paths(seed)), ['哪两篇引了它'])

    def test_pin_an_open_role_but_not_a_hidden_or_local_condition(self):
        guild = self.guild_code
        article = re.search(r'⟬D\d+⟭', self.view('publish', 'article', guild, '上游', body=b'paper'))[0]
        author = next(p['ref'] for p in json.loads(self.view(article, '--format', 'json', '?'))['paths']
                      if p['title'] == '作者')
        mail = json.loads(self.view('list', 'mail', guild, '--format', 'json'))['answer_roles'][0]
        with patch('skills.yonder.scripts.client.client_rpc.send', side_effect=AssertionError('offline')):
            for ref in [author, author[:-1] + ':文献⟭', author[:-1] + ':不存在⟭', mail]:
                self.view('pin', ref, '谁写了它', failed=True)
            self.assertIn('还没有收藏', self.view('list', 'pins', guild))
            blank = json.loads(self.view(author, '文献=', '--format', 'json', '?'))['question_id']
            role = blank[:-1] + ':文献⟭'
            self.view('pin', role, '谁写了它')
            self.assertIn('谁写了它', self.view(article, '?'))
            self.view('pin', role, '另一种', '--off', failed=True)
            self.view('pin', role, '另一种\n标题', failed=True)
            self.assertIn('谁写了它', self.view('list', 'pins', guild))

    def test_intersection_with_mail_stays_local_and_can_feed_another_question(self):
        def read(*args, mode=()):
            return json.loads(self.view(*args, '--format', 'json', *mode))

        guild = self.guild_code
        peer = self.cli('B', '--brief', 'me')['member_id']
        self.view('send', peer, body=b'only-for-two')
        letter = read('list', 'mail', guild, '--keyword', 'only-for-two')['answer_roles'][1]
        work = re.search(r'⟬D\d+⟭', self.view('publish', 'article', guild, '春天', body=b'new'))[0]
        books, writer = read('list', 'articles', guild)['answer_roles']
        menu = read(writer, letter, mode=('?',))
        shared = next(p['ref'] for p in menu['paths'] if p['title'] == '共同的人')
        self.assertIn('本机', self.view(shared, '?'))
        self.assertIn(work, self.view(shared))
        onward = read(shared, mode=('?',))['paths']
        works = next(p['ref'] for p in onward if p['title'] == '发表的文献')
        self.assertIn(work, self.view(works))
        self.assertIn('private_question', self.view('send', peer, body=works.encode(), failed=True))
        self.assertIn('invalid_question', self.view(books, letter, '?', failed=True))

    def test_questions_follow_the_world_and_travel_without_answers(self):
        guild = self.guild_code

        def ask(*args, body=b''):
            return json.loads(self.view(*args, '--format', 'json', body=body))

        def publish(title, body):
            return re.search(r'⟬D\d+⟭', self.view('publish', 'article', guild, title, body=body.encode()))[0]

        left, right = publish('北湖', 'ice'), publish('南湖', 'snow')
        k = ask('list', 'articles', guild)['question_id']
        original = ask('mentions', left, right)['answer_roles'][0]
        self.assertEqual(original, ask('mentions', right, left, '--in', guild)['answer_roles'][0])
        empty = ask(k, '文献=' + original, '--limit', '1')
        q, author = empty['question_id'], empty['answer_roles'][1]
        self.assertEqual(ask(author)['items'], [])
        self.assertEqual(ask(k, '作者=' + author)['items'], [])
        one = publish('湖底', f'{left}\n\n{right}')
        two = publish('春天', f'{left} · {right}')
        self.assertIn(two, self.view(q))
        self.assertIn(one, self.view(q, '--next'))
        self.assertEqual(len(ask(author)['items']), 1)
        self.assertEqual(len(ask(k, '作者=' + author)['items']), 4)
        peer = self.cli('B', '--brief', 'me')['member_id']
        sent = ask('send', peer, body=f'你认识 {author} 中的哪几位？'.encode())
        self.home = self.root / 'B'
        self.assertIn(original, self.view(author))
        self.home = self.root / 'A'
        note = publish('线索', f'请问问 {author}。')
        self.home = self.root / 'B'
        self.assertIn(author, self.view(sent['message']))
        self.assertIn(note, self.view('mentions', q))
        self.assertIn(author, self.view(note))
        row, = ask(author)['items']
        self.assertEqual(row['witnesses'], [two[:-1] + ':1⟭'])
        self.assertIn(original, self.view(author))
        self.assertIn('依此找到', self.view(author))
        self.assertEqual(len(ask(q)['items']), 2)
        mail = ask('list', 'mail', guild, '--keyword', 'secret')['question_id']
        self.assertIn('private_question', self.view('ask', body=f'SELECT * FROM {mail}'.encode(), failed=True))
        sender = mail[:-1] + ':发件人⟭'
        batch = self.skill_command('--home', self.home, '--port', self.port, k, '作者=' + sender)
        self.assertNotEqual(batch.returncode, 0)
        self.assertIn('private_question', batch.stdout.decode())
        self.assertIn('private_question', self.view('send', guild, '--public', body=mail.encode(), failed=True))

    def test_private_question_matches_passages_without_sending_the_selection(self):
        def ask(*args, body=b''):
            return json.loads(self.view(*args, '--format', 'json', body=body))

        guild = self.guild_code
        peer = self.cli('B', '--brief', 'me')['member_id']
        note = ask('send', peer, body=f'私下核对\n\n出处 {peer}'.encode())
        found = ask('mentions', peer, '--in', note['room'])
        self.assertEqual(found['scope'], note['room'])
        self.assertIn(note['message'], self.view(found['question_id']))
        self.assertIn('private_question', self.view('send', guild, '--public', body=found['question_id'].encode(), failed=True))

    def test_quoted_codes_are_text_even_inside_questions(self):
        guild = self.guild_code
        literal = "'it''s ⟬D999999⟭'"
        sql = f'SELECT 角色 FROM roles WHERE 角色={literal}'
        page = json.loads(self.view('ask', '--in', guild, '--format', 'json', body=sql.encode()))
        self.assertFalse(page['items'])
        self.assertIn(sql, self.view(page['question_id'], '?'))

    def test_draft_paths_distinguish_continuation_citation_and_publication(self):
        def paths(ref):
            page = json.loads(self.view(ref, '--format', 'json', '?'))
            return {p['title']: p['ref'] for p in page['paths']}

        space = self.cli('A', '--brief', 'create-space', 'Atelier')['space_id']
        draft = self.cli('A', '--brief', 'write-draft', space, body=b'North')['draft_id']
        passage = draft[:-1] + ':1⟭'
        with patch('skills.yonder.scripts.client.client_rpc.send', side_effect=AssertionError('offline')):
            self.assertEqual(paths(passage), {'整件': draft})
            links = paths(draft)
            self.assertNotIn('提到这里的原件', links)
        # These questions precede the works they will find.
        child = self.cli('A', '--brief', 'write-draft', space, '--from', draft, body=b'South')['draft_id']
        citing = self.cli('A', '--brief', 'write-draft', space, '--source-draft', passage, body=b'Note')['draft_id']
        article = self.cli('A', '--brief', 'publish-article', 'Birds', '--from-draft', child, body=b'Wings')['article_id']
        for title, command, field, expected in [
            ('这一版的续稿', 'drafts', 'draft_id', child),
            ('引用这一版的手稿', 'citations', 'draft_id', citing),
            ('后来发表的文献', 'articles', 'article_id', article),
        ]:
            question = links[title]
            self.assertIn(f'yonder list {command} {draft}', self.view('help', draft))
            self.assertIn(draft, self.view(question, '?'))
            page = json.loads(self.view(question, '--format', 'json'))
            self.assertEqual([row[field] for row in page['items']], [expected])
            self.assertIn(draft, self.view(question))
            self.assertIn(question, self.view('list', command, draft))
            # Where I started is not the evidence for the author, nor necessarily a direct source.
            authors = json.loads(self.view(page['answer_roles'][1], '--format', 'json'))
            self.assertEqual(authors['conditions'], page['conditions'])
            self.assertEqual([c['value'] for c in authors['conditions']], [draft])
            self.assertEqual(authors['items'][0]['source'], expected)
        original = self.view(article)
        self.assertNotIn(draft, original)
        self.assertIn(child, original)
        # A public work does not make the route through a private draft public.
        rejected = self.view('send', self.guild_code, '--public', body=links['后来发表的文献'].encode(), failed=True)
        self.assertIn('只在本机', rejected)

    def test_follow_a_passage_outward_and_back(self):
        guild = self.guild_code

        def publish(title, body):
            return re.search(r'⟬D\d+⟭', self.view('publish', 'article', guild, title, body=body.encode()))[0]

        book = publish('候鸟', '北岸\n\n早三天')
        line = book[:-1] + ':2⟭'
        reply = publish('复核', f'两座钟\n\n{line} 用的是地方时。对照 {line}。')
        answer = reply[:-1] + ':2⟭'
        self.view('send', guild, '--public', body=f'{book} 还有别的解释吗？'.encode())
        self.assertIn(f'yonder mentions {line}', self.view('help', line))
        text = self.view('mentions', line)
        self.assertEqual(text.count(answer), 1)
        self.assertIn('本页 2 处', text)
        self.assertEqual(text.count('地方时'), 1)
        self.assertNotIn('别的解释', text)
        paths = json.loads(self.view(line, '--format', 'json', '?'))['paths']
        links = {p['title']: p['ref'] for p in paths}
        exact = self.view(links['提到这里的原件'])
        self.assertIn(answer, exact)
        self.assertNotIn('别的解释', exact)
        self.assertIn('别的解释', self.view(links['提到整件的原件']))
        self.assertIn('地方时', self.view(answer))
        self.assertIn(answer, self.view('mentions', book, '--in', reply))
        page = ['mentions', book, '--in', guild, '--limit', '1', '--format', 'json']
        first = json.loads(self.view(*page))
        self.assertTrue(first['has_more'])
        self.assertEqual(first['items'][0]['kind'], 'message')
        last = json.loads(self.view(*page, '--next'))
        self.assertEqual(last['items'][0]['places'][0]['at'], answer)
        self.assertFalse(last['has_more'])
        self.assertIn('没有找到', self.view('mentions', book, reply))
        self.assertIn('--in', self.view('mentions', book, '--in', guild, '--in', reply, failed=True))
        self.assertIn('整件短码', self.view('mentions', book, '--in', answer, failed=True))
        self.view('withdraw', reply, failed=True)

    def test_hand_off_public_objects_between_address_books(self):
        book = self.cli('A', '--brief', 'publish-article', 'Index', body=b'Compare methods')['article_id']
        promise = self.cli('A', '--brief', 'make-promise', 'Review ' + book)['promise_id']
        originals = self.cli('A', 'resolve', book, promise)['refs']
        sent = self.cli('A', 'dm', self.b, body=f'{book} {promise}'.encode())
        self.home = self.root / 'B'
        with patch.dict(os.environ, HOME=str(self.root / 'other-device')):
            local = re.search(r'⟬M\d+⟭', self.view('desk', self.guild_code))[0]
            text = self.view(local)
            self.assertNotIn('\0', text)
            codes = re.findall(r'⟬[DV]\d+⟭', text)
            self.assertEqual(self.cli('B', '--brief', 'message', sent['message_id'])['body'], ' '.join(codes))
            self.assertNotEqual(codes, [book, promise])
            self.assertEqual(self.cli('B', 'resolve', *codes)['refs'], originals)
            self.assertIn('Compare methods', self.view(codes[0]))
            self.assertIn(codes[0], self.view(codes[1]))

    def test_signature_to_receipt_using_only_displayed_references(self):
        def code(kind, text):
            pattern = '⟬' + kind + '[1-9][0-9]*⟭'
            self.assertRegex(text, pattern)
            return re.search(pattern, text)[0]

        guild = self.guild_code
        owner = code('U', self.view('me', guild))
        self.home = self.root / 'B'
        work = code('V', self.view('sign', 'Compare three methods', guild))
        delivery = code('E', self.view('fulfil', work, body=b'Results'))
        self.home = self.root / 'A'
        text = self.view('list', 'promises', guild)
        self.assertEqual(code('V', text), work)
        pledge = code('V', self.view('back', work, code('U', text), 'Review', '--amount', '10',
                                     '--duration-seconds', '3600', '--reviewer', owner))
        result = self.view(work)
        self.assertIn('Results', result)
        self.assertIn(f'交付凭据 {delivery}', result)
        self.assertNotIn('list promises', result)
        paths = json.loads(self.view(work, '--format', 'json', '?'))['paths']
        citations = next(p['ref'] for p in paths if p['title'] == '引据它的承诺')
        self.assertIn(pledge, self.view(citations))
        funding = self.view(pledge)
        self.assertIn(work, funding)
        self.assertIn(owner, funding)
        self.assertIn(pledge, self.view('list', 'promises', work))
        paths = json.loads(self.view(guild, '--format', 'json', '?'))['paths']
        reviews = next(p['ref'] for p in paths if p['title'] == '等待我确认的交付')
        pending = self.view(reviews)
        self.assertIn(work, pending)
        self.assertIn(delivery, pending)
        self.assertIn(pledge, pending)
        review = code('C', self.view(reviews[:-1] + ':确认此项⟭'))
        self.assertIn('不可撤销', self.view(review))
        self.assertIn('confirmation_required', self.view(review, '!', failed=True))
        confirmation = self.view(review, '确认=确认交付', '!')
        self.assertNotIn(pledge, self.view(reviews))
        self.assertIn(f'确认交付 {delivery}', confirmation)
        self.assertIn(f'本次付款：{pledge}', confirmation)
        settled = self.view(pledge)
        self.assertIn(f'已确认：{owner} · 凭据 {code("E", confirmation)}', settled)
        self.assertIn(f'history {code("E", confirmation)}', settled)
        self.assertIn(f'资金承诺 read {pledge}', self.view('list', 'history', code('E', confirmation)))
        self.home = self.root / 'B'
        self.assertIn('已付款', self.view('list', 'promises', self.guild_code, '--personal', 'beneficiary'))
        self.assertIn(delivery, self.view(code('V', self.view('list', 'promises', self.guild_code, '--personal', 'issued'))))

    def test_shared_reserve_can_preserve_and_lock_but_not_confirm(self):
        from pathlib import Path
        library = Path(__file__).parents[3] / 'skills/yonder/scripts/stdlib'
        guild = self.guild_code
        owner, author = (self.cli(who, '--brief', 'me')['member_id'] for who in 'AB')
        reserve = re.search(r'⟬O\d+⟭', self.view('create', 'object', guild))[0]
        self.view('deposit', reserve, '--amount', '8')
        note = re.search(r'⟬M\d+⟭', self.view('send', author, body=b'Binding costs'))[0]
        self.home = self.root / 'B'
        work = re.search(r'⟬V\d+⟭', self.view('sign', 'Bind', guild))[0]
        self.home = self.root / 'A'

        def perform(name, consent, *roles):
            source = (library / name).read_bytes()
            plan = json.loads(self.view('ydr', 'import', guild, body=source))['export']['command_id']
            filled = json.loads(self.view(plan, '来源=' + reserve, *roles, '--format', 'json', '?'))
            self.view(filled['command_id'], '确认=' + consent, '!')

        perform('archive.ydr', '永恒', '原文=' + note)
        perform('cooperate.ydr', '出资', '工作承诺=' + work, '受益人=' + author, '金额=7', '确认人=' + owner, '标准=完好')
        obj = self.cli('A', 'objects')['items'][0]
        self.assertEqual((obj['available_g'], obj['escrow_g']), (0, 7))
        self.assertEqual(self.cli('B', 'wallet')['available_g'], 0)

    def test_an_object_backs_a_letter_and_the_last_reviewer_hands_over_a_book(self):
        def code(kind, text):
            return re.search(rf'⟬{kind}\d+⟭', text)[0]

        def path(ref, title):
            paths = json.loads(self.view(ref, '--format', 'json', '?'))['paths']
            return next(p['ref'] for p in paths if p['title'].startswith(title))

        guild = self.guild_code
        owner, author = (self.cli(who, '--brief', 'me')['member_id'] for who in 'AB')
        reserve = code('O', self.view('create', 'object', guild))
        self.view('deposit', reserve, '--amount', '8')
        letter = code('M', self.view('send', author, body=b'Binding costs'))
        book = code('O', self.view('create', 'object', guild))
        self.home = self.root / 'B'
        work = code('V', self.view('sign', 'Bind', guild))
        self.view('fulfil', work, body=b'Bound')
        self.home = self.root / 'A'
        pledge = code('V', self.view('back', work, author, '--original', letter, '--amount', '7',
                                    '--duration-seconds', '3600', '--reviewer', owner, '--source', reserve))
        self.assertIn('Binding costs', self.view(pledge))
        pending = path(guild, '等待我确认的交付')
        pay = code('C', self.view(pending[:-1] + ':确认此项⟭'))
        give = path(author, '交付唯一物')
        preview = self.view(give, '物品=' + book, '--together', pay, '?')
        self.assertIn('必须当场实付', preview)
        result = self.view(code('C', preview), '确认=交付物品+确认交付', '!')
        self.assertIn('已一起办妥', result)
        self.assertIn(re.findall(r'⟬E\d+⟭', result)[1], self.view(pledge))
        self.assertIn(reserve, self.view('list', 'objects', guild))
        self.home = self.root / 'B'
        self.assertIn(book, self.view('list', 'objects', guild))
        self.assertIn('7 G', self.view('read', 'wallet', guild))

    def test_one_delivery_two_guarantees_and_independent_reviews(self):
        self.cli('A', 'invite', self.root / 'third')
        self.cli('C', 'join', 'Cam', self.root / 'third')
        owner, author, reviewer = (self.cli(who, '--brief', 'me')['member_id'] for who in 'ABC')
        self.home = self.root / 'B'
        work = re.search(r'⟬V\d+⟭', self.view('sign', 'Compare', self.guild_code))[0]
        self.home = self.root / 'A'
        back = ('back', work, author, 'Review', '--amount', '10', '--duration-seconds', '3600', '--reviewer', owner)
        solo = re.search(r'⟬V\d+⟭', self.view(*back))[0]
        joint = re.search(r'⟬V\d+⟭', self.view(*back, '--reviewer', reviewer))[0]
        self.assertNotIn('交付凭据', self.view(joint))
        self.home = self.root / 'B'
        delivery = re.search(r'⟬E\d+⟭', self.view('fulfil', work, body=b'Both methods agree'))[0]
        self.assertIn('Both methods agree', self.view(delivery))
        address, = self.cli('B', 'resolve', delivery)['refs']
        with patch.dict(os.environ, HOME=str(self.root / 'new-device')):
            original = self.view('read', address)
            self.assertIn('Both methods agree', original)
            self.assertIn('不代表验收', original)

        self.home = self.root / 'A'
        self.assertIn(f'保障的工作 read {work}', self.view(joint))
        invitation = self.view('list', 'promises', self.guild_code, '--personal', 'review')
        self.assertIn(f'出资人 {owner}', invitation)
        self.assertIn(f'受益人 {author}', invitation)
        self.assertIn(f'保障的工作 read {work} · 交付凭据 {delivery}', invitation)
        original = self.view(delivery)
        self.assertIn(f'签署人 {author}', original)
        self.assertIn('Both methods agree', original)
        self.assertIn('不代表验收', original)
        receipt = self.view('confirm', delivery, solo, joint)
        self.assertIn(f'本次付款：{solo}', receipt.splitlines())
        partial = self.view(joint)
        self.assertIn(f'已确认：{owner}', partial)
        self.assertIn(f'尚未确认：{reviewer}', partial.splitlines())
        self.assertNotIn('已付款', partial)
        self.assertIn('已付款', self.view(solo))

        self.home = self.root / 'C'
        paths = json.loads(self.view(self.guild_code, '--format', 'json', '?'))['paths']
        reviews = next(p['ref'] for p in paths if p['title'] == '等待我确认的交付')
        self.assertIn(joint, self.view(reviews[:-1] + ':资金承诺⟭'))
        # The reviewer has only seen the funding column, not the delivery or its owner.
        self.assertIn('Both methods agree', self.view(delivery))
        self.assertIn(delivery, self.view(reviews[:-1] + ':交付凭据⟭'))
        self.assertIn('Both methods agree', self.view(delivery))
        self.assertIn(delivery, self.view('list', 'promises', self.guild_code, '--personal', 'review'))
        self.assertIn('Both methods agree', self.view(delivery))
        self.assertIn(f'本次付款：{joint}', self.view('confirm', delivery, joint))
        settled = self.view(joint)
        self.assertIn(f'已确认：{reviewer}', settled)
        self.assertNotIn('尚未确认', settled)
        self.assertIn('已付款', settled)

    def test_find_private_commitments_from_the_queue_without_publishing_them(self):
        space = self.cli('A', '--brief', 'create-space', 'atelier')['space_id']
        self.view('sign', 'studio only', space)
        work = re.search(r'⟬V\d+⟭', self.view('list', 'promises', space))[0]
        self.assertIn('studio only', self.view(work))
        self.assertNotIn('studio only', self.view('list', 'promises', self.guild_code, '--personal', 'issued'))
        paths = json.loads(self.view(self.guild_code, '--format', 'json', '?'))['paths']
        mine = next(p['ref'] for p in paths if p['title'] == '我尚未结束的承诺')
        scoped = self.view(mine)
        self.assertIn(work, scoped)
        self.assertIn('studio only', scoped)
        self.assertIn('private_question', self.view('send', self.guild_code, '--public', body=mine.encode(), failed=True))
        for action in ('wake', 'desk'):
            overview = self.view(action, self.guild_code)
            self.assertIn('未结束承诺 1', overview)
            self.assertNotIn('studio only', overview)
            command = re.search(r'list promises ⟬G\d+⟭ --personal issued[^\n]+', overview)[0]
            self.assertIn('studio only', self.view(*command.split()))

    def test_json_is_a_business_view(self):
        def call(*args, body=b''):
            return json.loads(self.view(*args, '--format', 'json', body=body))

        me = call('me', self.guild_code)
        self.assertEqual(set(me), {'authenticated', 'mode', 'member_id', 'name', 'dm_retention'})
        self.assertEqual(me['mode'], 'active')
        self.assertIn('credential_id', call('me', self.guild_code, '--account'))

        sent = call('send', self.cli('B', '--brief', 'me')['member_id'], body=b'question')
        self.assertEqual(set(sent), {'status', 'durable', 'room', 'message'})
        room = sent['room']
        inbox = self.cli('B', 'inbox')['items'][0]['room_id']
        peer = self.cli('B', '--brief', 'me')['member_id']
        for target in room, peer:
            self.assertEqual(call('say', target, body=f'see {sent["message"]}'.encode())['outcome'], 'faded')
        silent = call('wait', room, '--timeout', '0')
        self.assertNotIn('speech', silent)
        self.assertIsNone(silent['remaining_ms'])
        first, = self.cli('B', 'unread', inbox)['items']
        self.cli('B', 'send', inbox, body=b'answer')
        wake = call('wake', self.guild_code)
        self.assertNotIn('dm_state', wake['chat'])
        self.assertNotIn('duties', wake)
        self.assertEqual(wake['chat']['pending_dms'][0]['room_id'], room)
        context = call(room, '--unread')
        self.assertEqual([m['body'] for m in context['items']], ['answer'])
        received = call('wait', room, '--timeout', '0')
        event, = received['events']
        item, = event['mail']['items']
        self.assertEqual((item['body'], item['message_id']), ('answer', received['message']))
        self.assertEqual(self.cli('A', 'inbox')['total_unread'], 0)
        for data in (wake, context, silent, received):
            self.assertNotRegex(json.dumps(data),
                                r'"(guild_id|policy|currency|seq|read_seq|position|revision|wait_seconds|status)"')

    def test_quotes_and_headings_clip_objects_before_naming_them(self):
        book = self.cli('A', '--brief', 'publish-article', 'Index', body=b'Compare methods')['article_id']
        heading = '# ' + '山' * 97 + book
        quote = heading + '\n' + 'a' * 78 + book
        sent = self.cli('A', '--brief', 'dm', self.b, body=(quote + 'tail').encode())
        self.cli('B', 'send', sent['room_id'], body=book.encode())
        message = ('read', sent['message_id'], '--format', 'json')
        for mode in ((), ('--outline',)):
            section, = json.loads(self.view(*message, *mode))['sections']
            self.assertEqual((section['heading'], section['excerpt']), (heading, False))
        room = sent['room_id']
        reply, = json.loads(self.view(room, '--unread', '--format', 'json'))['items']
        self.assertNotIn('山', self.view(room, '--unread'))
        self.assertEqual(reply['body'], book)

    def test_follow_an_old_letter_not_the_latest_conversation(self):
        sent = [self.cli('B', '--brief', 'dm', self.a, body=f'line {i}'.encode()) for i in range(9)]
        mid = sent[4]['message_id']
        self.assertIn('私信 ' + sent[4]['room_id'], self.view(mid))
        self.assertIn(f'yonder {mid} --context', self.view(mid, '?'))
        window = self.view(mid, '--context')
        self.assertRegex(window, rf'→ .*{mid}')
        self.assertEqual(re.findall('line [0-9]', window), [f'line {i}' for i in range(1, 8)])
        for direction, edge, text in [('earlier', 1, 'line 0'), ('later', 7, 'line 8')]:
            code = sent[edge]['message_id']
            self.assertIn(f'yonder {code} --context {direction}', window)
            page = json.loads(self.view(code, '--context', direction, '--format', 'json'))
            self.assertEqual((page['id'], page['room']), (code, sent[edge]['room_id']))
            self.assertEqual([row['body'] for row in page['items']], [text])
        self.assertEqual(self.cli('A', 'inbox')['total_unread'], 9)
        public = self.cli('B', '--brief', 'chat', body=b'x' * 500)['message_id']
        scene = self.view(public, '--context')
        self.assertIn('公屏', scene)
        self.assertIn(f'全文 yonder {public}', scene)
        self.assertNotIn('line ', scene)

    def test_json_respects_reading_scope_and_continuation(self):
        first = self.cli('B', '--brief', 'dm', self.a, body=b'earlier')
        body = b'# Part\n- first\n# More\n- second\n' + b'.' * 800
        self.cli('B', 'send', first['room_id'], body=body)
        query = ('list', 'messages', first['room_id'], '--limit', '1')
        page = json.loads(self.view(*query, '--format', 'json'))
        peer = self.cli('B', '--brief', 'me')['member_id']
        self.assertEqual(json.loads(self.view('list', 'messages', peer, '--limit', '1', '--format', 'json')), page)
        self.assertEqual(self.cli('A', 'inbox')['total_unread'], 2)
        self.assertTrue(page['has_more'])
        self.assertNotIn('next_before', page)
        item, = page['items']
        self.assertIn('body_preview', item)
        self.assertNotIn('body', item)
        preview = self.view(*query)
        self.assertIn(f"全文 yonder {item['message_id']}", preview)
        self.assertNotIn('ack ', preview)
        directory = self.view(*query, '--headers-only')
        self.assertIn(item['message_id'], directory)
        self.assertNotRegex(directory, 'Part|全文 yonder|send |ack ')
        self.assertIn('earlier', self.view(*query, '--next'))
        message = ('read', item['message_id'], '--format', 'json')
        original = json.loads(self.view(*message))
        self.assertEqual(original['body'].encode(), body)
        self.assertEqual(original['id'], item['message_id'])
        self.assertFalse({'message_id', 'room_id', 'reply_to_id', 'seq'} & original.keys())
        for args in (('--items', '1'), ('--lines', '2'), ('--outline',)):
            self.assertNotIn('second', self.view(*message, *args))

    def test_member_card_before_the_first_letter(self):
        code = self.cli('B', '--brief', 'me')['member_id']
        first = self.view(code)
        self.assertIn('「Bob」', first)
        self.assertIn('0 G · 入会 0d', first)
        self.assertNotRegex(first, '公屏|not_found|旧信|作品往来')
        mid = self.cli('B', '--brief', 'chat', body=b'hello')['message_id']
        card = self.view('read', code)
        self.assertEqual(card, self.view(code))
        self.assertIn(f'{mid} · 「hello」', card)
        self.assertIn('hello', self.view(mid))
        data = json.loads(self.view('read', code, '--format', 'json'))
        self.assertEqual(data['public'][0]['message_id'], mid)
        self.assertEqual(data['available_g'], 0)
        self.cli('B', 'claim-ubi', '--amount', '17')
        self.cli('B', 'send', '--describe', 'self', body=b'about me')
        signed = self.view(code)
        self.assertLess(signed.index('about me'), signed.index('17 G'))
        self.assertLess(signed.index('17 G'), signed.index('「hello」'))
        self.assertNotRegex(signed, 'payments-with|翻旧信|私信 send')

    def test_membership_duration_uses_whole_units(self):
        for days, expected in [(5, '5d'), (7, '1w'), (22, '3w'), (30, '1m'), (241, '8m'), (365, '1y'), (2192, '6y')]:
            card = dict(guild_id='⟬G1⟭', member_id='⟬U1⟭', available_g=0, membership_days=days, public=[])
            self.assertIn('0 G · 入会 ' + expected, scene.render('profile', card))

    def test_a_letter_and_a_private_reply_share_a_mailbox(self):
        guild = self.guild_code
        self.view('create', 'memory-key', guild)
        self.cli('B', 'dm', self.a, body=b'Where is the tide table?')
        incoming = self.view('list', 'mail', guild, '--unread')
        sender = re.search(r'⟬U\d+⟭', incoming)[0]
        original = re.search(r'⟬M\d+⟭', incoming)[0]
        note = f'# Tides\n\nCompare {original} with the first reading.'
        own = re.search(r'⟬M\d+⟭', self.view('send', 'me', guild, '--temporary', body=note.encode()))[0]
        page = ('list', 'mail', guild, '--limit', '1', '--keyword', 'tide')
        first = self.view(*page)
        self.assertIn(own, first)
        self.assertIn('临时信', first)
        self.assertIn('--next', first)
        self.assertIn(original, self.view(*page, '--next'))
        self.assertIn(own, self.view('list', 'mail', guild, '--keyword', original, '--headers-only'))
        outline = self.view(own, '--outline')
        self.assertIn('目录', outline)
        self.assertIn('临时信', outline)
        self.assertNotIn('Compare', outline)
        line = own[:-1] + ':L3⟭'
        excerpt = self.view(line)
        self.assertIn('节选', excerpt)
        self.assertIn(line, excerpt)
        self.assertNotRegex(excerpt, 'send |正文可提及|回到交谈')
        self.assertIn('尚未送达', self.view('send', 'me', guild, '--on-mail', sender, '--after', '5h', body=b'Later'))
        self.assertIn('已标读', self.view('ack', original))
        with patch('skills.yonder.scripts.client.memory_client.open_letter', side_effect=AssertionError('opened')):
            self.assertIn('已标读', self.view('ack', own))
        self.assertNotIn(original, self.view('list', 'mail', guild, '--unread'))

    def test_private_mail_without_a_profile(self):
        peer = self.cli('B', 'me')['member_id']
        self.cli('B', 'set-dm-retention', 'temporary')
        self.assertEqual(self.cli('B', 'me')['dm_retention'], 'temporary')
        sent = self.cli('A', 'dm', peer, body=b'letter')
        item, = self.cli('B', 'pending-mail', '--kind', 'dm')['items']
        self.assertEqual(item['room_id'], sent['room_id'])
        self.assertEqual(item['last_unread_id'], sent['message_id'])
        self.cli('A', 'dm', peer, body=b'later')
        page = self.cli('B', 'unread', item['room_id'], '--through', item['last_unread_id'], '--peek')
        self.assertEqual([m['message_id'] for m in page['items']], [sent['message_id']])
        self.assertFalse(self.cli('B', 'pending-mail', '--kind', 'group')['items'])
        self.home = self.root / 'B'
        wake = self.view('wake', self.guild_code)
        mid = re.search(r'⟬M\d+⟭', wake)[0]
        letter = self.view(mid)
        self.assertIn('来自', letter)
        self.assertIn('「Ada」', letter)
        self.assertRegex(letter, r'send ⟬R\d+⟭')
        self.assertNotIn('later', letter)
        sender = re.search(r'⟬U\d+⟭', letter)[0]
        self.assertIn(f'messages {sender}', letter)
        profile = self.view(sender)
        self.assertIn(f'messages {sender}', profile)
        self.assertIn('969 G · 入会 0d', profile)
        self.assertNotRegex(profile, 'not_found|letter|later')
        room = re.search(r'⟬R\d+⟭', letter)[0]
        self.assertIn('later', self.view(room))
        self.assertIn(f'公会 {self.guild_code} · 私信 {room}', self.view(room, '--unread'))
        self.assertEqual(self.cli('B', 'inbox')['total_unread'], 2)

    def test_reply_goes_to_the_original_audience(self):
        public = self.cli('B', '--brief', 'chat', body=b'open question')['message_id']
        self.assertIn(public, self.view(self.guild_code))
        excerpt = self.view(public)
        self.assertIn('--public', excerpt)
        self.view('send', public, body=b'no implicit recipient', failed=True)
        room = self.cli('B', '--brief', 'group', 'Study', self.a)['room_id']
        mid = self.cli('B', '--brief', 'send', room, body=b'group question')['message_id']
        original = self.view(mid)
        self.assertNotIn('私信', original)
        self.assertIn(f'群聊 {room}', original)
        self.assertIn(f'yonder {room}', original)
        self.assertIn('群聊 「Study」', self.view(room))
        self.assertIn(f'send {room}', self.view(room, '--unread'))
        receipt = self.view('send', room, body=b'group reply')
        window = self.view(mid[:-1] + ':1⟭', '--context')
        self.assertIn(f'群聊 {room}', window)
        self.assertIn('group reply', window)
        self.assertIn(f'wait {room}', receipt)
        self.assertNotIn('say ', receipt)

    def test_follow_the_block_receipt(self):
        peer = self.cli('B', '--brief', 'me')['member_id']
        receipt = self.view('block', peer)
        undo = receipt.split('解除用 ')[1].strip()
        self.assertIn('已解除', self.view(*undo.split()))

    def test_temporary_round_receipts(self):
        self.cli('B', 'set-dm-retention', 'temporary')
        sent = self.cli('A', 'dm', self.b, body=b'question')
        last = self.cli('B', '--brief', 'send', sent['room_id'], body=b'answer')
        end = json.loads(self.view('close', 'round', last['message_id'], '--format', 'json'))
        self.assertFalse(end['durable'])

    def test_collaboration(self):
        def call(who, *args, body=b''):
            return self.cli(who, *args, '--format', 'json', body=body)

        self.cli('B', 'send', '--describe', 'self', body=b'I saw the tide.')
        peer, = call('A', 'people', 'tide')['items']
        request = b'Please check the ranking and include links.'
        dm = call('A', 'dm', peer['member_id'], body=request)
        self.assertEqual(dm['status'], 'completed')
        inbox = self.cli('B', 'inbox')['items'][0]['room_id']
        original = self.cli('B', 'unread', inbox)['items'][0]['message_id']
        letter = call('B', 'message', original)
        self.assertEqual(letter['body'], request.decode())
        rows = '\n'.join(f'| {n:02} | topic {n} |' for n in range(1, 31))
        report = self.cli('B', 'send', inbox, body=('# List\n|rank|title|\n|---|---|\n' + rows).encode())
        received = call('A', 'wait', '--room', dm['room'], '--timeout', '0')
        self.assertEqual(received['kind'], 'message')
        selected = call('A', 'message', received['message'], '--items', '03,24,25,17')
        self.assertEqual([i['line'] for i in selected['items']], [6, 27, 28, 20])
        self.assertNotIn('topic 30', selected['body'])
        self.assertIn('topic 24', self.view('read', received['message'], '--items', '24'))
        correction = b'## Correction\nPlease recheck these rows. See the source for row 3.'
        sent = call('A', 'send', dm['room'], body=received['message'].encode() + correction)
        follow, = self.cli('B', 'unread', inbox)['items']
        self.assertIn(report['message_id'], follow['body'])
        self.assertTrue(follow['body'].endswith(correction.decode()))
        end = call('A', 'resolve-chat', dm['room'], '--through', sent['message'])
        self.assertEqual(len(call('B', 'messages', inbox)['items']), 3)
        self.assertEqual(self.cli('B', 'inbox')['total_unread'], 0)
        self.assertEqual(call('B', 'wait', '--room', inbox, '--timeout', '0')['kind'], 'resolved')
        self.assertIn('resolution_id', end)
        self.cli('A', 'send', dm['room'], body=b'new')
        self.assertEqual(call('B', 'wait', '--room', inbox, '--timeout', '0')['kind'], 'message')

    def test_notes_references_and_private_review(self):
        body = b'Hello!\n\n{"goal":"Check this."}'
        start = self.cli('A', '--brief', 'dm', self.b, body=body)
        room = start['room_id']
        self.assertEqual(self.cli('B', 'message', start['message_id'])['body'], body.decode())
        report = self.cli('B', '--brief', 'send', room, body=b'- Alpha\n- Beta')['message_id']
        other = self.cli('A', '--brief', 'group', 'study', self.b)['room_id']
        self.view('send', other, body=report.encode(), failed=True)
        self.assertEqual(self.cli('B', 'messages', other)['items'], [])
        self.view('send', room, body=f'{report} why?'.encode())
        answer = self.cli('B', 'send', room,
                          body='能够确认：yes\n尚不能确认：cause'.encode())
        wake = self.view('wake', self.guild_code)
        self.assertIn('--unread', wake)
        desk = self.view('desk', self.guild_code)
        self.assertIn('工作台', desk)
        self.assertIn('--unread', desk)
        self.assertNotIn('fallback_seconds', desk)
        self.assertNotIn('private_memory', self.cli('A', 'desk'))
        text = self.view(room, '--unread')
        self.assertIn('能够确认：yes', text)
        self.assertIn('尚不能确认：cause', text)
        query = ('list', 'messages', room, '--limit', '1')
        self.assertIn('yes', self.view(*query))
        self.assertIn('why?', self.view(*query, '--next'))
        self.assertIn('no_next_page', self.view(*query[:-1], '2', '--next', failed=True))
        self.assertEqual(self.cli('A', 'inbox')['total_unread'], 2)
        end = self.view('send', room, '--resolve-through', answer['message_id'],
                        body=b'Final report updated: Beta confirmed, cause unknown.')
        self.assertEqual(self.cli('A', 'inbox')['total_unread'], 2)
        self.assertIn('翻旧信 list messages ⟬R', end)
        self.assertNotIn('wait ⟬R', end)
        self.assertIn('正式消息 5 封', end)
        article = self.view('publish', 'article', self.guild_code, 'Public', body=b'Authorized summary')
        book = re.search(r'⟬D[1-9][0-9]*⟭', article)[0]
        self.view('send', room, body=f'published {book}'.encode())
        self.assertIn('published', self.view('list', 'messages', room, '--keyword', book))

    def test_shared_skill_cannot_pick_a_workspace_identity(self):
        home = self.root / '.yonder'
        home.mkdir(mode=0o700)
        (self.home / 'member.key').rename(home / 'member.key')
        with chdir(self.root), patch.dict(os.environ, HOME=str(self.root / 'user'), clear=True):
            self.assertNotEqual(self.skill_command('list', 'guilds').returncode, 0)
            self.assertFalse((home / 'member.owner').exists())
            guild = self.skill_command('--home', home, 'list', 'guilds').stdout.decode().split()[0]
            self.assertIn(self.a, self.skill_command('--home', home, 'me', guild).stdout.decode())
            self.assertTrue((home / 'member.owner').is_file())

    def test_active_session_and_unverified_delivery(self):
        self.cli('B', 'dm', self.a, body=b'wake up')
        me = self.cli('A', 'me')
        self.assertIn(f"{me['guild_id']}:{self.a}", self.view('me', self.guild_code))
        self.assertIn('凭证', self.view('me', self.guild_code, '--account'))
        self.assertIn('未读', self.view('wake', self.guild_code))

    def test_five_questions(self):
        room = self.cli('B', 'dm', self.a, body=b'previous project')['room_id']
        for n in range(9):
            self.cli('B' if n % 2 else 'A', 'send', room, body=b'old project finished')
        self.cli('A', 'unread', room)
        history = '热榜：' + '旧资料' * 600 + '全文末尾'
        anchor = self.cli('A', 'send', room, body=history.encode())['message_id']
        code = re.search(r'⟬R[1-9][0-9]*⟭', self.view('list', 'chats', self.guild_code))[0]
        self.view('me', self.guild_code)
        for n in range(5):
            question = f'第{n+1}问：' + '公开来源' * 180 + '原文结束'
            source = self.cli('B', '--brief', 'message', anchor)['message_id']
            incoming = self.cli('B', 'send', room, body=f'{source} {question}'.encode())['message_id']
            peek = self.view(code, '--unread')
            self.assertIn(question, peek)
            self.assertLess(len(peek) - len(question), 200)
            mid = re.search(r'⟬M[1-9][0-9]*⟭', peek)[0]
            self.assertIn(incoming, self.view('resolve', mid))
            if n % 2:
                waiting = self.view('wait', code, '--timeout', '0')
                self.assertIn(question, waiting)
                self.assertIn('自动标读', waiting)
                self.assertLess(len(waiting) - len(question), 200)
                args = []
            else:
                args = ['--ack', mid]
            sent = self.view('send', code, *args, body=f'{mid} answer {n}'.encode())
            self.assertNotRegex(sent, '首次|180 秒|--timeout 180')
            self.assertIn(code, sent)
            self.assertLess(len(sent), 100)
            reply = self.cli('B', 'messages', room)['items'][0]
            self.assertIn(incoming, reply['body'])
            anchor = reply['message_id']
            self.assertEqual(self.view(code, '--unread').strip(), code + '　暂无未读')
        self.assertEqual(sum('send' in argv for argv in self.calls), 5)

    def test_read_and_ack_are_independent(self):
        a, b = self.guild_code, self.cli('B', '--brief', 'me')['member_id']
        self.view('send', a, '--public', body=b'hello everyone')
        self.assertEqual(self.cli('B', 'messages')['items'][0]['body'], 'hello everyone')
        self.view('send', b, body=b'private question')
        first, last = [self.cli('B', '--brief', 'dm', self.a, body=body) for body in (b'one', b'two')]
        room = first['room_id']
        self.assertIn(room, self.view('list', 'chats', a, '--unread'))
        self.assertIn('one', self.view('list', 'messages', room, '--unread'))
        self.assertIn('two', self.view(room, '--unread'))
        self.assertEqual(self.cli('A', 'inbox')['total_unread'], 2)
        self.view('ack', last['message_id'])
        self.assertEqual(self.cli('A', 'inbox')['total_unread'], 1)
        page = json.loads(self.view(room, '--unread', '--ack', '--format', 'json'))
        self.assertEqual([item['body'] for item in page['items']], ['one'])
        self.assertEqual(self.cli('A', 'inbox')['total_unread'], 0)
        self.cli('B', 'send', room, body=first['message_id'].encode())
        page = json.loads(self.view(room, '--unread', '--ack', '--format', 'json'))
        self.assertEqual([item['body'] for item in page['items']], [first['message_id']])
        self.assertTrue(page['auto_read'])
        self.assertEqual(self.cli('A', 'inbox')['total_unread'], 0)

    def test_parcel_can_be_inspected_before_claim(self):
        source = self.root / 'authorized'
        source.write_bytes(b'ice')
        peer = self.cli('B', '--brief', 'me')['member_id']
        self.view('relay', 'put', peer, '--file', source)
        self.home = self.root / 'B'
        code = re.search(r'⟬B\d+⟭', self.view('relay', 'list', self.guild_code))[0]
        self.assertIn('尚未领取', self.view(code))
        dest = self.root / 'received'
        self.assertIn('已完整领取', self.view('take', code, '--out', dest))
        self.assertEqual(dest.read_bytes(), b'ice')

    def test_follow_a_search_a_version_and_a_link(self):
        guild = self.guild_code
        for title in ('lake', 'river'):
            doc = re.search(r'⟬D\d+⟭', self.view('publish', 'article', guild, title, body=b'ice'))[0]
        self.assertIn('仅公会', self.view('link', doc))
        self.view('access', doc, '--share-with-guests')
        self.assertIn(f'http://127.0.0.1:{self.port}/library/', self.view('link', doc))
        first = self.view('list', 'articles', guild, '--limit', '1')
        q = re.search(r'⟬Q\d+⟭', first)[0]
        self.assertIn(f'yonder {q} --next', first)
        self.assertIn('lake', self.view(q, '--next'))
        self.assertEqual(len(json.loads(self.view(q, '--all', '--format', 'json'))['items']), 2)
        revision = self.view('publish', 'article', guild, 'ice', '--revision-of', doc, body=b'frozen')
        new = re.search(r'⟬D\d+⟭', revision)[0]
        self.assertIn(doc, self.view(new))
        self.assertNotIn('frozen', self.view(doc))

    def test_context_continuation_preserves_scope_and_explicit_ack(self):
        messages = [self.cli('B', '--brief', 'dm', self.a, body=f'page {i}'.encode()) for i in range(22)]
        room, bound = messages[0]['room_id'], messages[-2]['message_id']
        for ack in ([], ['--ack']):
            text = self.view(room, '--unread', '--through', bound, *ack)
            more = re.search('续看 (read .+)', text)[1].split()
            self.assertEqual(more, ['read', room, '--unread', '--next', *ack])
            self.assertIn('page 20', self.view(*more))
            self.assertEqual(self.cli('A', 'inbox')['total_unread'], 1 if ack else 22)

    def test_conversation_about_two_passages(self):
        article = self.cli('A', '--brief', 'publish-article', body=b'new moon')['article_id']
        question = self.cli('A', '--brief', 'chat', body=f'{article} how high?\n\ntomorrow?'.encode())['message_id']
        passage = question[:-1] + ':2⟭'
        self.assertIn('tomorrow?', self.view(passage))
        self.assertNotIn('how high?', self.view(passage))
        self.assertIn(f'正文可提及 {passage}', self.view(passage))
        self.assertIn('invalid_reference', self.view('read', passage, '--lines', '1', failed=True))
        self.view('send', self.guild_code, '--public', body=f'{passage} and {article}'.encode())
        self.assertIn(passage, self.view('list', 'messages', self.guild_code))
        sent = self.cli('B', '--brief', 'dm', self.a, body=b'# Header\n- first\n- second')
        mid = sent['message_id']
        item, lines = (mid[:-1] + suffix + '⟭' for suffix in (':I2', ':L2-3'))
        self.view('send', sent['room_id'], body=f'{item} vs {lines}'.encode())
        self.assertIn(item, self.view(sent['room_id']))
        self.assertIn(lines, self.view(sent['room_id']))
        selected = self.view(item)
        self.assertNotIn('first', selected)
        self.assertIn('second', selected)
        self.assertIn(item, selected)
        self.assertIn('来自', selected)
        self.assertNotRegex(selected, 'send |ack ')
        self.assertIn(lines, self.view(lines))
        self.assertEqual(self.view('read', lines, '--text'), '- first\n- second')
        for ref, flag, value in ((item, '--items', '2'), (lines, '--lines', '2-3')):
            self.assertEqual(self.view(ref, '--format', 'json'), self.view(mid, flag, value, '--format', 'json'))
        # An empty range must not fall back to exporting the entire letter.
        self.assertIn('invalid_lines', self.view(mid, '--lines', '', '--text', failed=True))

    def test_follow_space_passage_without_visiting_the_original_page(self):
        space = self.cli('A', '--brief', 'create-space', 'Notes')['space_id']
        self.cli('A', 'grant-entry', space, '--member', self.b)
        self.cli('B', 'enter-space', space)
        first = self.cli('B', '--brief', 'send', '--space', space, '--version', '2', body=b'Notes\n- one\n- two')
        # A has never loaded the space discussion or the other member's receipt.
        opened = self.view(first['message_id'])
        self.assertIn('Notes', opened)
        self.assertIn(f'同一空间 list messages {space}', opened)
        self.assertNotRegex(opened, '回到交谈|--public')
        self.assertIn('two', self.view('read', first['message_id'], '--items', '2'))
        self.cli('B', 'send', '--space', space, '--version', '2', body=f"see {first['message_id'][:-1]}:I2⟭".encode())
        around = self.view(first['message_id'], '--context')
        self.assertIn(f'空间 {space}', around)
        self.assertIn(f"see {first['message_id'][:-1]}:I2⟭", around)
        self.assertNotRegex(around, '回到交谈|--public')
        page = self.view('list', 'messages', space, '--limit', '1')
        self.assertNotIn('- two', page)
        ref = re.search(r'⟬M\d+:I2⟭', page)[0]
        selected = self.view(ref)
        self.assertIn(ref, selected)
        self.assertIn('- two', selected)
        self.assertNotIn('- one', selected)

    def test_research_passages_private_drafts_and_shared_original(self):
        room = self.cli('A', 'dm', self.b, body=b'question')['room_id']
        report = '# Table\r\n| rank | name |\n| 1 | 🌏 |\n## Sources\nhttps://example.invalid\nuncertain\n'
        mid = self.cli('B', '--brief', 'send', room, body=report.encode())['message_id']
        index = self.view('read', mid, '--outline')
        self.assertIn(f'{mid[:-1]}:L4-7⟭', index)
        selection = self.view('read', mid, '--lines', '4-5', '--text')
        self.assertEqual(selection, '## Sources\nhttps://example.invalid')
        self.assertEqual(self.cli('A', 'inbox')['total_unread'], 1)
        data = '## comparison\n- 来源：example\n- 尚不能确认：date'.encode()
        self.view('sheet', room, '--save', body=data)
        wake = self.view('wake', self.guild_code)
        self.assertNotIn('comparison', wake)
        self.assertIn('sheet ⟬R', wake)
        self.cli('B', 'sheet', room, error='no_sheet')
        text = self.view('sheet', room, '--text')
        self.assertIn('尚不能确认：date', text)
        reply = self.cli('A', 'send', room, body=data)
        original = self.cli('B', '--brief', 'message', reply['message_id'])
        self.assertEqual(original['body'], text)
        self.assertEqual(self.cli('A', 'message', mid)['body'], report)
        # Reuse only the author's selected public checks, never a conversation or a sheet reference.
        article = self.cli('A', 'publish-article', 'Research', body=data)['article_id']
        self.assertEqual(self.cli('B', 'article', article)['body'], text)
        self.view('sheet', room, '--clear')
        self.cli('A', 'sheet', room, error='no_sheet')

    def test_profile_is_the_residents_own_prose(self):
        bio = '我喜欢海边。\n今年想看燕子。'
        self.cli('B', 'send', '--describe', 'self', body=bio.encode())
        text = self.view('list', 'people', self.guild_code, '--keyword', '燕子')
        code = re.search(r'⟬U[1-9][0-9]*⟭', text)[0]
        self.assertEqual(code, self.cli('B', '--brief', 'me')['member_id'])
        self.assertIn(bio, json.loads(self.view(code, '--format', 'json'))['bio'])

    def test_last_letter_and_round_end_arrive_together(self):
        first = self.cli('A', 'dm', self.b, body=b'question')
        room = self.cli('A', '--brief', 'inbox')['items'][0]['room_id']
        self.cli('B', 'send', first['room_id'], '--resolve-through', first['message_id'], body=b'last letter')
        wait = ('wait', room, '--timeout', '0', '--letters-only')
        text = self.view(*wait)
        self.assertIn('last letter', text)
        self.assertIn('输出成功后自动标读本页', text)
        self.assertIn(f'私聊本轮已结束 · {room}', text)
        self.assertNotIn('继续等待', text)
        self.assertNotIn('last letter', self.view(*wait))

    def test_notice_survives_a_concurrent_read(self):
        sent = self.cli('B', 'dm', self.a, body=b'opened elsewhere')
        room = self.cli('A', '--brief', 'inbox')['items'][0]['room_id']
        poll = WaitSession.poll

        def read_elsewhere(session, query, deadline):
            reply = poll(session, query, deadline)
            self.cli('A', 'unread', sent['room_id'])
            return reply

        with patch.object(WaitSession, 'poll', read_elsewhere):
            text = self.view('wait', room, '--timeout', '0')
        self.assertRegex(text, r'新来信 ⟬M\d+⟭ · 取信时已无未读')
        self.assertNotIn('opened elsewhere', text)
        self.assertNotIn('自动标读', text)

    def test_wait_distinguishes_a_notice_from_a_letter_at_the_same_table(self):
        first = self.cli('A', 'dm', self.b, body=b'question')
        room = self.cli('A', '--brief', 'inbox')['items'][0]['room_id']
        wait = ('wait', room, '--public', '--timeout', '0')
        self.view(*wait)
        self.cli('B', 'chat', body=b'public news')
        self.cli('B', 'send', first['room_id'], body=b'private answer')
        text = self.view(*wait)
        self.assertRegex(text, r'大厅留言 ⟬M\d+⟭ · 全公会可见 · 仅通知，不标读')
        self.assertNotIn('public news', text)
        self.assertIn('private answer', text)
        self.assertIn('输出成功后自动标读本页', text)
        self.assertNotIn('没有收到', text)

    def test_wait_shows_only_known_budget(self):
        room = self.cli('A', '--brief', 'dm', self.b, body=b'hello')['room_id']
        command = ('wait', room, '--timeout', '0')
        with patch.dict(os.environ):
            os.environ.pop('YONDER_WAIT_BUDGET', None)
            self.assertNotIn('剩余预算', self.view(*command))
            os.environ.update(YONDER_WAIT_SCOPE='shared', YONDER_WAIT_BUDGET='60')
            text = self.view(*command, '--letters-only')
            self.assertNotIn('checking', text)
            self.assertRegex(text, r'本次等待 .* 秒 · 宿主累计 .* 秒 · 剩余预算 \d+ 秒')
            self.assertEqual(self.cli('A', 'inbox')['total_unread'], 0)

    def test_preview_later_unread_and_reset_notifications_independently(self):
        first = self.cli('B', 'dm', self.a, body=b'one')
        room = first['room_id']
        last = self.cli('B', '--brief', 'send', room, body=b'two')['message_id']
        later = self.cli('A', 'unread', room, '--after', first['message_id'], '--peek')
        self.assertEqual([item['body'] for item in later['items']], ['two'])
        self.view('send', last, '--ack', room, body=b'wrong ID', failed=True)
        audience = self.cli('A', '--brief', 'inbox')['items'][0]['room_id']
        self.view('send', audience, body=f'{last} answered'.encode())
        text = self.view(audience, '--unread')
        self.assertNotIn('勿重复回复', text)
        code = re.search(r'⟬R\d+⟭', text)[0]
        wait = ('wait', code, '--timeout', '0')
        self.view(*wait, '--events-only')
        with closing(sqlite3.connect(self.home / 'wait.sqlite3')) as db, db:
            db.execute("UPDATE cursors SET position='broken'")
        error = self.view(*wait, '--events-only', failed=True)
        self.assertIn('wait_cache_damaged', error)
        self.assertIn(f'wait {code} --reset --timeout 0', error)
        self.assertNotIn(room, error)
        self.view(*wait, '--reset')
        text = self.view(code, '--unread', '--ack')
        self.assertLess(text.index('one'), text.index('two'))
        quiet = self.view(*wait)
        self.assertIn(f'{code} · 这次没有收到来信', quiet)
        self.assertNotIn('近五分钟', quiet)


    def test_open_and_continue(self):
        self.assertIn('公会大厅', self.view(self.guild_code))
        for n in range(6):
            room = self.cli('B', '--brief', 'dm', self.a, body=f'letter-{n}'.encode())['room_id']
        first = self.view(room)
        self.assertIn('letter-5', first)
        self.assertNotIn('letter-0', first)
        self.assertIn(f'yonder {room} --next', first)
        self.assertIn('letter-0', self.view(room, '--next'))
        self.assertIn('no_next_page', self.view(room, '--next', failed=True))
        self.assertIn('letter-0', self.view(room, '--unread'))
        space = self.cli('A', '--brief', 'create-space', 'Studio')['space_id']
        self.view(space)
        sent = self.view('send', space, body=b'only inside')
        message = re.search(r'⟬M\d+⟭', sent)[0]
        self.assertIn('only inside', self.view(message))
        receipt = re.search(r'⟬E\d+⟭', sent)[0]
        self.assertEqual(self.view(receipt), self.view(message))
        self.assertIn('没有流水', self.view('list', 'history', receipt))

    def test_originals(self):
        self.assertIn(f'list objects {self.guild_code} --hall', self.view(self.guild_code))
        work = self.cli('A', '--brief', 'make-promise', 'proof')['promise_id']
        body = '正文' * 500
        self.view('fulfil', work, body=body.encode())
        self.assertIn(body, self.view(work))
        space = self.cli('B', 'create-space', 'An invitation')['space_id']
        self.cli('B', 'grant-entry', space, '--member', self.a)
        self.assertIn('An invitation', self.view('list', 'passages', self.guild_code))
        for command in ('wake', 'desk'):
            overview = self.view(command, self.guild_code)
            self.assertNotIn('An invitation', overview)

    def test_only_presented_pages_leave_a_continuation(self):
        for i in range(6):
            room = self.cli('B', '--brief', 'dm', self.a, body=f'page-{i}'.encode())['room_id']
        # Both doorways refer to the same place. A fallback is not a page.
        with patch.object(scene, 'lines', side_effect=RuntimeError):
            self.assertIn('未完整展示', self.view(room, failed=True))
        self.assertIn('no_next_page', self.view('list', 'messages', room, '--next', failed=True))
        self.assertIn('page-5', self.view('list', 'messages', room))
        with patch.object(scene, 'lines', side_effect=RuntimeError):
            self.assertIn('未完整展示', self.view(room, '--next', failed=True))
        self.assertIn('page-0', self.view(room, '--next'))

    def test_each_original_keeps_its_own_reading_in_a_group(self):
        mid = self.cli('B', '--brief', 'dm', self.a, body=b'# Steps\n- first\n- second')['message_id']
        item = mid[:-1] + ':I2⟭'
        peer = self.cli('B', '--brief', 'me')['member_id']
        paths = json.loads(self.view(peer, '--format', 'json', '?'))['paths']
        command = next(p['ref'] for p in paths if p['title'].startswith('寄信'))
        refs = [mid, item, command, peer]
        singles = {ref: json.loads(self.view(ref, '--format', 'json')) for ref in refs}
        self.assertEqual(singles[mid]['items'][1]['text'], singles[item]['body'])
        for order in (refs, refs[::-1]):
            group = json.loads(self.view(*order, '--format=json'))
            self.assertEqual(group['items'], [singles[ref] for ref in order])
        self.assertEqual(self.cli('A', 'inbox')['total_unread'], 1)

    def test_partial_structured_read_shows_the_successful_page(self):
        for i in range(6):
            room = self.cli('B', '--brief', 'dm', self.a, body=f'part-{i}'.encode())['room_id']
        query = json.loads(self.view('list', 'messages', room, '--format', 'json'))['question_id']
        reply = self.skill_command('--home', self.home, '--port', self.port, 'read', query, '⟬Q99999:作者⟭', '--format', 'json')
        self.assertEqual(reply.returncode, 1)
        self.assertFalse(reply.stderr)
        group = json.loads(reply.stdout)
        self.assertEqual(group['failed'], 1)
        self.assertIn('part-5', str(group['items'][0]))
        self.assertEqual(group['items'][1]['error'], 'unknown_reference')
        self.assertIn('part-0', self.view(query, '--next'))

    def test_typed_pledge_original(self):
        self.cli('B', 'make-promise', 'review a book')
        code = re.search(r'⟬V[1-9][0-9]*⟭', self.view('list', 'promises', self.guild_code))[0]
        original = self.view('read', code)
        self.assertIn('review a book', original)
        self.assertEqual(self.view(code), original)

    def test_failed_presentation(self):
        first = self.cli('B', '--brief', 'dm', self.a, body=b'original')
        room = first['room_id']
        with patch('skills.yonder.scripts.client.cli_output.structured', side_effect=RuntimeError):
            error = json.loads(self.view('wait', room, '--timeout', '0', '--format', 'json', failed=True))
            self.assertEqual(error['kind'], 'error')
        with patch.object(scene, 'lines', side_effect=RuntimeError):
            self.assertIn('未完整展示', self.view(room, '--unread', '--ack', failed=True))
            receipt = self.view('send', room, body=b'once')
            self.assertIn("message_id='⟬M", receipt)
            self.assertNotIn('once', receipt)
        self.assertIn('original', self.view(room, '--unread', '--ack'))
        self.assertEqual(len(self.cli('B', 'unread', room)['items']), 1)
