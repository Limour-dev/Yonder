"""Source is editable, not an authorization or a list of RPCs."""
from unittest import TestCase
from unittest.mock import Mock

from skills.yonder.scripts.client import decisions, ydr
from skills.yonder.scripts.client.addresses import Address
from skills.yonder.scripts.client.cli_request import InvalidRequest
from skills.yonder.scripts.client.common import hex_id


class Source(TestCase):
    def load(self, text, reader=None):
        return ydr.Module(text, '试读.ydr', (1, 2), reader).evaluate()

    def test_interiors(self):
        from pathlib import Path
        library = Path(ydr.__file__).parent.parent / 'stdlib'
        for name in ('home', 'neighbour', 'settle', 'commons', 'vessel', 'anchor', 'circle', 'personal-inlet', 'public-inlet',
                     'submissions', 'letter', 'reply', 'classroom', 'poll', 'discuss'):
            with self.subTest(name=name):
                work = self.load((library / f'{name}.ydr').read_text())
                self.assertEqual(ydr.original(work.origin, work.text()), work)

    def test_lexical_scope_forward_references_and_receipts(self):
        plan = self.load('''
            C 继续(书: C, 第二步: C) = then(书, 第二步, 物品="新书");
            C 盖章 = 继续(第一步, give-object());
            C 第一步 = result(create-object(公会=guild), 新书="物品");
            C 书 = dm();
            return 盖章;
        ''')
        self.assertEqual(plan.links[(1, '物品')], (0, '物品'))
        self.assertEqual(plan.forms[0].operation, 'create-object')
        self.assertEqual(plan.section(1, 2).vacant, {'物品', '接收人'})
        with self.assertRaisesRegex(InvalidRequest, '确认=创造'):
            decisions.now(plan, [])
        self.assertEqual(self.load('C 信 = dm(正文="甲"); return step(then(信, 信), 2);').fixed, {'正文': '甲'})

    def test_joint_object_link_survives_export(self):
        work = self.load('''C 物 = create-object(公会=guild);
            return together(物, deposit-g(金额=6), 物品="物品");''')
        self.assertEqual(ydr.original(work.origin, work.text()), work)
        self.assertEqual(decisions.now(work, ['确认=创造+存入'])['steps'], [
            dict(action='create-object'), dict(action='deposit-g', amount_g=6, object_step=1)])

    def test_joint_and_relation_are_preserved_in_originals(self):
        work = self.load('C 一起 = together(grant-entry(), give-object()); return 一起;')
        self.assertEqual(work.first_end, 2)
        with self.assertRaisesRegex(InvalidRequest, '确认=赋予\\+交付物品'):
            decisions.now(work, [])
        work = self.load('return define(publish-article(公会=guild, 标题="引文", 正文="引文定义"), 书="D", 数量="number");')
        self.assertEqual(ydr.original(work.origin, work.text()), work)
        self.assertEqual(work.relation, (('书', 'D'), ('数量', 'number')))
        with self.assertRaisesRegex(InvalidRequest, '确认=公开'):
            decisions.now(work, [])

    def test_no_answers_or_proofs_during_check(self):
        reader = Mock()
        reader.send.return_value = (200, dict(node_id=hex_id(1), guild_id=hex_id(2), columns=[dict(name='作者', kind='U')]))
        source = '''Q 书 = ask("SELECT 作者 FROM 发表");
                    Q 另一种 = ask(text("SELECT 作者 FROM ", 书));
                    Q 人 = union(另一种, 书);
                    return dm(收件人=人.作者, 正文="请教");'''
        letter = self.load(source, reader)
        self.assertEqual(reader.send.call_count, 3)
        for call in reader.send.call_args_list:
            _, op, data, key = call.args
            self.assertEqual((op, key), ('answers', ''))
            self.assertTrue(data['describe_only'])
        reader.notes.keep.assert_not_called()
        with self.assertRaisesRegex(InvalidRequest, '选'):
            decisions.now(letter, [])

    def test_diagnostics_and_limits(self):
        for bad in ('return open("secret");', 'return dm(确认="公开");', 'return dm(正文="x", 正文="y");',
                    'return together(dm(), dm());', 'return ["command",{"type":"dm","values":{"确认":"公开"}}];',
                    'C 甲 = 乙; C 乙 = 甲; return 甲;', 'Q 甲 = dm(); return 甲;', 'return 1 !;',
                    'return ["messages",{}];', 'return address("⟬D1⟭");'):
            with self.subTest(bad=bad), self.assertRaisesRegex(InvalidRequest, r'试读.ydr:2:\d+ \['):
                self.load('\n' + bad)
        self.assertEqual(self.load('return ' + 'text(' * 80 + '"x"' + ')' * 80 + ';'), 'x')
        for n in (512 * 1024 - 1, 512 * 1024, 1024 * 1024):
            body = '雨' * n
            self.assertEqual(self.load('#' + 'a' * n + '\nreturn "' + body + '";'), body)
        source = ['C a0 = dm();'] + [f'C a{i+1} = then(a{i}, a{i});' for i in range(8)]
        self.assertEqual(len(self.load('\n'.join(source + ['return a8;'])).forms), 256)
        with self.assertRaises(InvalidRequest) as error:
            module = ydr.Module('\n'.join(source + ['return a8;']), 'budget.ydr', (1, 2))
            module.budget[0] = 1024
            module.evaluate()
        self.assertEqual(error.exception.result['error'], 'resource_unavailable')

    def test_self_is_not_captured_in_a_continuation(self):
        plan = self.load('C 信 = dm(收件人=self); return then(信, 信);')
        for actor in (3, 4):
            visit = Mock(membership=(200, dict(member_id=hex_id(actor))))
            visit.current_origin.return_value = plan.origin
            part = decisions.bind_actor(plan.forms[0], visit)
            self.assertEqual(part.fixed['收件人'], Address(1, 2, 'U', actor).frame())
        self.assertEqual(plan.forms[1].fixed['收件人'], 'self')
