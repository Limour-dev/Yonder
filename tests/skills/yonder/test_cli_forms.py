"""An incoming command fixes content, not the reader's decision."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from skills.yonder.scripts import future
from skills.yonder.scripts.client import cli_forms, decisions, enclosures, question
from skills.yonder.scripts.client.addresses import Address, AddressBook, WrongOrigin, address_scope
from skills.yonder.scripts.client.cli_request import InvalidRequest


class CommandForms(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(address_scope(self.root))
        member = SimpleNamespace(connection={}, recipient=SimpleNamespace(private_bytes_raw=lambda: bytes(32)))
        self.reader = cli_forms.Reader(self.root, b'reader', member, Mock(), (1, 2))
        self.reader.owner = '0000000000000003'
        self.reader.notes.store = Mock()
        self.peer = Address(1, 2, 'U', 4)

    def test_only_the_writer_marks_holes_and_values_are_never_parsed_again(self):
        dm = cli_forms.CommandForm(self.reader.origin, 'dm', {'收件人': self.peer.frame()})
        peer = cli_forms.intern(self.peer)
        plain = cli_forms.fill(dm, ['正文={收件人}'])
        self.assertEqual(decisions.now(plain, [])['body'], '{收件人}')
        poem = cli_forms.write(plain, '🌙{{月}} {收件人} {λόγος}\n{λόγος} ⟬⟬U1⟭⟭ ' + peer)
        words = '  A=B, {收件人} ! $(exit) \\n\r\n'
        draft = cli_forms.fill(cli_forms.write(dm, '{甲} / {乙}'), ['甲={乙}' + peer])
        self.assertEqual(cli_forms.preview(draft)['draft'], '{{乙}}' + peer + ' / {乙}')
        ready = cli_forms.fill(poem, ['λόγος=' + words])
        self.assertEqual(cli_forms.preview(ready)['written'], f'🌙{{月}} {peer} {words}\n{words} ⟬⟬U1⟭⟭ {peer}')
        self.assertEqual(decisions.prepare(ready, [])[1]['body'], ready.written())
        self.assertEqual(cli_forms.write(ready, ''), dm)
        self.assertEqual(cli_forms.write(ready, '改成{别的}').fixed, dm.fixed)
        self.assertEqual(cli_forms.revise(ready, [], ['λόγος']), poem)
        with self.assertRaises(InvalidRequest):
            cli_forms.write(ready, '{λόγος:D}')
        self.assertEqual(cli_forms.write(poem, '{λόγος:D}').definition.roles['λόγος'][0], 'D')
        with self.assertRaises(WrongOrigin):
            decisions.Delegation(ready, {}, draft=False)
        for bad in ('{确认}', '{复用}', '{取_甲}', '{正文}', '{x}{x:U}', '{收件人:text}', '{x!r}', '{}', '{a.b}', '}', '{'):
            with self.subTest(bad=bad), self.assertRaises(InvalidRequest):
                cli_forms.write(dm, bad)
        with self.assertRaises(InvalidRequest):
            cli_forms.fill(poem, ['λόγος=  '])
        with self.assertRaises(InvalidRequest):
            cli_forms.write(cli_forms.reuse_text(dm), '{谁}')
        for kind in 'MFS':
            cli_forms.write(dm, cli_forms.intern(Address(1, 2, kind, 10)) + ' {谁}').enclosed_questions()
        grant = cli_forms.CommandForm((1, 2), 'grant-entry', {
            '空间': Address(1, 2, 'S', 10).frame(), '居民': Address(1, 2, 'U', 11).frame()})
        self.assertFalse(grant.enclosed_questions())

    def test_another_notebook_can_rewrite_without_retargeting_a_citation(self):
        dm = cli_forms.CommandForm(self.reader.origin, 'dm', {})
        book = Address(1, 2, 'D', 7)
        here = cli_forms.intern(book)
        note = cli_forms.write(dm, f'{here} · {{摘录}} · ⟬⟬D1⟭⟭')
        note = cli_forms.fill(note, ['摘录=' + here[:-1] + ':2⟭'])
        self.reader.send.return_value = 200, dict(definition=note.text())
        with TemporaryDirectory() as other, address_scope(Path(other)):
            cli_forms.intern(Address(1, 2, 'D', 8))
            there = cli_forms.intern(book)
            self.assertNotEqual(there, here)
            received = self.reader.command(note.address)
            view = cli_forms.preview(received)
            self.assertEqual(view['written'], there + ' · ' + there[:-1] + ':2⟭ · ⟬⟬D1⟭⟭')
            self.assertEqual(cli_forms.write(received, view['writing']).address, note.address)

    def test_receipt_and_whole_roles_are_inputs_not_extra_request_fields(self):
        publish = cli_forms.CommandForm(self.reader.origin, 'publish-article', {})
        dm = cli_forms.CommandForm(self.reader.origin, 'dm', {})
        note = cli_forms.name_roles(cli_forms.write(dm, '{谁:U}，请读{书}。'), ['读者=谁,收件人'], [])
        pair = cli_forms.compose(note, note, '')
        self.assertEqual(set(pair.roles.values()), {'读者', '读者_2'})
        person = cli_forms.intern(self.peer)
        first = cli_forms.revise(pair, ['读者=' + person], None)
        self.assertEqual(first.forms[1], note.forms[0])
        with self.assertRaises(InvalidRequest):
            cli_forms.compose(publish, note, '读者')
        plan = cli_forms.compose(publish, first.section(0, 1), '书')
        self.reader.send.return_value = 200, dict(definition=plan.text())
        received = self.reader.command(plan.address)
        self.assertEqual(received.section(1, 2), first.section(0, 1))
        tail = received.rest(dict(node_id='0000000000000001', guild_id='0000000000000002',
                                  event_id='0000000000000005', article_id='0000000000000006'))
        book = cli_forms.intern(Address(1, 2, 'D', 6))
        self.assertEqual(decisions.prepare(tail, [])[1], dict(action='dm', key=None, member_id=person,
                                                              body=f'{person}，请读{book}。'))

    def test_a_question_keeps_its_subject_when_a_reader_reuses_a_name(self):
        k = Address(1, 2, 'Q', 1)
        code = cli_forms.intern(k)
        book = AddressBook()
        book.names(k, adopt={'文献': 'Work'})
        form = cli_forms.CommandForm(self.reader.origin, 'ask', {'公会': Address(1, 2, 'G', 2).frame()})
        sql = f"SELECT p.Work AS Work FROM {code} p WHERE p.Work='Work ⟬D999⟭'"
        filled = cli_forms.fill(form, ['查询=' + sql])
        self.assertEqual(filled, cli_forms.fill(form, ['查询=' + sql.replace('p.Work', 'p.文献')]))
        self.reader.send.return_value = 200, dict(definition=filled.text())
        with TemporaryDirectory() as other, address_scope(Path(other)):
            cli_forms.intern(self.peer)
            there = cli_forms.intern(k)
            book.names(k, adopt={'作者': 'Work', '文献': 'Paper'})
            received = self.reader.command(filled.address)
            shown = cli_forms.preview(received)['roles'][1]['value']
            self.assertEqual(shown, sql.replace(code, there).replace('p.Work', 'p.Paper'))
            self.assertEqual(cli_forms.fill(form, ['查询=' + shown]).address, filled.address)
            self.assertEqual(decisions.now(received, [])['sql'], sql.replace(code, k.frame()).replace('p.Work', 'p.文献'))

    def test_a_plan_can_be_prepared_from_an_answer_but_cannot_inherit_consent(self):
        give = cli_forms.CommandForm((1, 2), 'give-object', {})
        plan = cli_forms.compose(give, give, '物品')
        with self.assertRaises(WrongOrigin):
            decisions.Delegation(plan, {}, draft=False)
        prepare = decisions.Delegation(plan, {'接收人': '{这次.读者}'}, draft=True)
        ready, request = prepare.fulfil(self.reader.owner, {'读者': cli_forms.intern(self.peer)})
        self.assertIsNone(request)
        self.assertEqual(ready.forms[0].fixed, {'接收人': self.peer.frame()})
        self.assertEqual(ready.forms[1], give)
        recipe = cli_forms.Recipe(plan.origin, {'准备': ready, '名称': '传给下一位读者'})
        self.reader.send.return_value = 200, dict(definition=recipe.text())
        received = self.reader.command(recipe.address)
        self.assertEqual(received.enclosed, ready)
        self.assertEqual(received.preview(self.reader.notes)['enclosed'], cli_forms.preview(ready))
        with self.assertRaises(InvalidRequest):
            cli_forms.Recipe(plan.origin, {'便': ready})
        with self.assertRaises(InvalidRequest):
            cli_forms.compose(give, give, '确认')
        with self.assertRaises(InvalidRequest):
            cli_forms.compose(give, give, '接收人')
        with self.assertRaises(InvalidRequest):
            cli_forms.compose(give, cli_forms.CommandForm((1, 3), 'give-object', {}), '物品')
        with self.assertRaises(InvalidRequest):
            cli_forms.fill(give, ['物品=' + cli_forms.intern(Address(1, 2, 'Z', 4))])
        with self.assertRaises(WrongOrigin):
            plan.rest(dict(node_id='0000000000000001', guild_id='0000000000000003', object_id='0000000000000004'))

    def test_joint_decisions_stay_whole_when_they_are_only_part_of_a_method(self):
        dm = cli_forms.CommandForm(self.reader.origin, 'dm', {'收件人': self.peer.frame(), '正文': '看这里'})
        give = cli_forms.CommandForm(dm.origin, 'give-object', {})
        pair = cli_forms.name_roles(cli_forms.compose(give, give), ['读者=接收人,2.接收人'], [])
        pair = cli_forms.revise(pair, ['读者=' + cli_forms.intern(self.peer), *[
            f'{i}.物品=' + cli_forms.intern(Address(1, 2, 'O', i)) for i in (1, 2)]], None)
        plan = cli_forms.compose(cli_forms.compose(dm, pair, ''), dm, '')
        self.reader.send.return_value = 200, dict(definition=plan.text())
        self.assertEqual(self.reader.command(plan.address), plan)
        receipt = dict(node_id='0000000000000001', guild_id='0000000000000002', event_id='0000000000000005')
        tail = plan.rest(receipt)
        self.assertEqual(tail.first_end, 2)
        with self.assertRaises(InvalidRequest):
            decisions.now(tail, ['确认=交付物品'])
        self.assertEqual(decisions.now(tail, ['确认=交付物品+交付物品'])['action'], 'together')
        self.assertEqual(tail.rest(receipt), dm)
        with self.assertRaises(InvalidRequest):
            cli_forms.compose(tail, give)
        with self.assertRaises(InvalidRequest):
            cli_forms.compose(pair, give, '物品')

    def test_several_values_belong_to_one_request_and_all_must_be_valid(self):
        for op, name, kind, key in [('read-chat', '信件', 'M', 'message_ids'), ('back-promise', '确认人', 'U', 'reviewer_ids'),
                                    ('confirm-delivery', '资金承诺', 'V', 'promise_ids'), ('revise', '原文献', 'D', 'original')]:
            form = cli_forms.CommandForm(self.reader.origin, op, {})
            values = [cli_forms.intern(Address(1, 2, kind, i)) for i in (8, 9)]
            filled = cli_forms.fill(form, [name + '=' + ','.join(values)])
            self.reader.send.return_value = 200, dict(definition=filled.text())
            received = self.reader.command(filled.address)
            request = decisions._member_request(received)
            actual = [r['source_article_id'] for r in request['relations']] if key == 'original' else request[key]
            self.assertEqual(actual, values)
            with self.assertRaises(InvalidRequest):
                cli_forms.fill(form, [name + '=' + ','.join(values * 2)])
            with self.assertRaises(WrongOrigin):
                cli_forms.fill(form, [name + '=' + values[0] + ',' + cli_forms.intern(Address(1, 3, kind, 9))])

    def test_a_receipt_can_feed_several_later_roles_but_cannot_supply_a_decision(self):
        dm = cli_forms.CommandForm(self.reader.origin, 'dm', {'收件人': self.peer.frame()})
        article = cli_forms.CommandForm(dm.origin, 'publish-article', {})
        citation = cli_forms.compose(article, dm, '正文')
        plan = cli_forms.compose(citation, cli_forms.reuse_text(dm), '原文', '1.文献')
        receipt = dict(node_id='0000000000000001', guild_id='0000000000000002', event_id='0000000000000005',
                       article_id='0000000000000006')
        for update in [dict(article_id=None), dict(event_id=None), dict(queued=True), dict(outcome='unknown')]:
            with self.assertRaises(InvalidRequest):
                plan.rest(receipt | update)
        first, second = plan.rest(receipt).forms
        self.assertEqual(decisions.now(first, [])['body'], decisions.now(second, ['确认=复用原文'])['original_id'])
        with self.assertRaises(WrongOrigin):
            decisions.Delegation(second, {}, draft=False)
        with self.assertRaises(InvalidRequest):
            decisions.now(second, [])
        with self.assertRaises(InvalidRequest):
            cli_forms.compose(article, dm, '正文', '凭据')
        self.assertNotIn('event_id', plan.rest(receipt).text())

    def test_funding_and_confirmation_require_independent_decisions(self):
        def ref(tag, i):
            return cli_forms.intern(Address(1, 2, tag, i))

        work, recipient, reviewer = ref('V', 3), ref('U', 4), ref('U', 5)
        form = cli_forms.CommandForm(self.reader.origin, 'back-promise', {})
        draft = cli_forms.write(form, '为{受益人}保管{金额} G。')
        funded = cli_forms.fill(draft, ['工作承诺=' + work, '受益人=' + recipient, '确认人=' + reviewer,
                                       '永恒费用=2', '金额=12', '期限秒=600'])
        self.assertRaises(InvalidRequest, decisions.now, funded, [])
        request = decisions.now(funded, ['确认=出资'])
        self.assertEqual(request['statement'], f'为{recipient}保管12 G。')
        self.assertEqual((request['amount_g'], request['recipient_id'], request['reviewer_ids']), (12, recipient, [reviewer]))
        check = cli_forms.CommandForm(self.reader.origin, 'confirm-delivery', {})
        delivery, backing = ref('E', 6), ref('V', 7)
        check = cli_forms.fill(check, ['交付凭据=' + delivery, '资金承诺=' + backing])
        for args in ([], ['确认=出资']):
            self.assertRaises(InvalidRequest, decisions.now, check, args)
        result = decisions.now(check, ['确认=确认交付'])
        self.assertEqual((result['delivery_id'], result['promise_ids']), (delivery, [backing]))
        self.reader.send.assert_not_called()

    def test_confirmation_never_belongs_to_the_form(self):
        deposit = cli_forms.CommandForm(self.reader.origin, 'deposit-g', {'物品': Address(1, 2, 'O', 3).frame()})
        with self.assertRaises(InvalidRequest):
            decisions.now(deposit, ['金额=1', '确认=存入', '确认=存入'])
        with self.assertRaises(InvalidRequest):
            cli_forms.fill(deposit, ['金额=1', '确认=存入'])
        self.assertEqual(decisions.now(deposit, ['金额=1', '确认=存入'])['amount_g'], 1)
        self.assertEqual(deposit.vacant, {'金额'})
        filled = cli_forms.fill(deposit, ['金额=1'])
        self.assertNotIn('确认', filled.text())
        with self.assertRaises(InvalidRequest) as error:
            decisions.now(filled, [])
        self.assertEqual(error.exception.result['error'], 'confirmation_required')

    def test_only_the_new_copy_needs_a_notebook(self):
        text = '["command",{"type":"dm","values":{}}]'
        original = Address(1, 2, 'C', int(question.identity(text), 16))
        self.reader.send.return_value = 200, dict(definition=text)
        form = self.reader.command(original)
        self.assertEqual(cli_forms.preview(form)['command_id'], cli_forms.intern(original))
        self.reader.notes.store.assert_not_called()
        filled = cli_forms.fill(form, ['正文=确认=付款 !'])
        self.assertEqual(form.text(), text)
        with self.assertRaises(WrongOrigin):
            cli_forms.keep(SimpleNamespace(origin=(1, 3)), filled)
        ref = cli_forms.keep(self.reader.notes, filled)
        self.assertEqual(ref, cli_forms.preview(filled)['command_id'])
        self.reader.notes.store.assert_called_once_with('C:' + question.identity(filled.text()), filled.text(), {})

    def test_the_same_recipe_can_travel_back_under_different_names(self):
        # This exact wording is already the address of a letter's enclosure.
        text = ('["command",{"type":"arrange","values":{"动作":"dm","填正文":"看这里 = !",'
                '"已填收件人":"\\u0000{U:0000000000000001:0000000000000002:0000000000000004}","方式":"准备"}}]')
        address = Address(1, 2, 'C', int(question.identity(text), 16))
        self.reader.send.return_value = 200, dict(definition=text)
        recipe = self.reader.command(address)
        dm = cli_forms.CommandForm(self.reader.origin, 'dm', {'收件人': self.peer.frame()})
        self.assertEqual(recipe.fields, {'准备': dm, '填正文': '看这里 = !'})
        self.assertEqual(recipe.text(), text)
        self.assertEqual(recipe.address, address)
        self.reader.notes.store.assert_not_called()
        first = recipe.local(self.reader.notes)
        with TemporaryDirectory() as other, address_scope(Path(other)):
            cli_forms.intern(Address(1, 2, 'C', 10))
            cli_forms.intern(Address(1, 2, 'U', 11))
            second = recipe.local(self.reader.notes)
            self.assertNotEqual(first['准备'], second['准备'])
            self.assertEqual(recipe.preview(self.reader.notes)['enclosed'], cli_forms.preview(dm))
            self.reader.send.return_value = 200, dict(definition=dm.text())
            self.assertEqual(cli_forms.Recipe.from_home(self.reader, second).address, address)
        with self.assertRaises(InvalidRequest):
            decisions.now(recipe, [])
        with self.assertRaises(WrongOrigin):
            decisions.Delegation(recipe, {}, draft=True)

    def test_an_enclosed_command_cannot_hide_a_second_effect_or_private_definitions(self):
        for values in ({'动作': 'dm', '方式': '准备', '便': '留给我'}, {'方式': '便'}, {'已填收件人': self.peer.frame()},
                       {'动作': 'arrange', '方式': '便'}, {'动作': 'deposit-g', '方式': '便', '已填确认': '出资'},
                       {'动作': 'dm', '方式': '准备', '已填正文': Address(1, 2, 'Q', 5).frame()},
                       {'动作': 'dm', '方式': '准备', '已填正文': Address(1, 3, 'D', 5).frame()},
                       {'便': Address(1, 2, 'C', 5).frame()}, {'便': '⟬C01⟭'}):
            with self.subTest(values=values), self.assertRaises(InvalidRequest):
                cli_forms.Recipe.unpack(self.reader.origin, values)
        self.reader.notes.store.assert_not_called()

    def test_an_agreement_can_travel_partly_filled_without_a_signature(self):
        form = cli_forms.CommandForm(self.reader.origin, 'make-promise', {})
        draft = cli_forms.write(form, '我在{日期}归还{书}。')
        partial = cli_forms.revise(draft, ['日期=明天'], [])
        self.assertIn('书', partial.vacant)
        self.assertIn('对象', partial.vacant)
        self.assertRaises(InvalidRequest, decisions.now, partial, [])
        self.reader.send.assert_not_called()

    def test_two_recipes_carry_the_same_question_once(self):
        definition = '["search",{}]'
        q = Address(1, 2, 'Q', int(question.identity(definition), 16))
        recipes = [cli_forms.Recipe(q[:2], {'当': q.frame(), '名称': name})
                   for name in ('燕子', '春天')]
        originals = {question.identity(f.text()): f.text() for f in recipes}
        self.reader.notes.stored = lambda key: [originals[key[2:]], {}] if key.startswith('C:') else None
        self.reader.send.return_value = 200, dict(definition=definition, enclosed=True)
        packet = enclosures.collect('send', {}, {(f.address, '') for f in recipes}, self.reader, None)
        self.assertCountEqual(packet.enclosed, [*originals.values(), definition])
        self.reader.send.assert_called_once()

    def test_an_open_choice_is_neither_an_advance_decision_nor_a_publication(self):
        source = question.describe('article-watches', {})
        q = Address(1, 2, 'Q', int(source.key, 16))
        watch = cli_forms.CommandForm(q.origin, 'watch-article', {}, {'文献': q.frame(':文献')})
        with self.assertRaises(InvalidRequest):
            decisions.now(watch, [])
        with self.assertRaises(WrongOrigin):
            decisions.Delegation(watch, {}, draft=False)
        with self.assertRaises(InvalidRequest):
            cli_forms.Recipe(q.origin, {'便': watch})
        recipe = cli_forms.Recipe(q.origin, {'准备': watch})
        self.assertEqual(recipe.enclosed_questions(), {(q, '文献')})
        self.reader.notes.stored = lambda key: (recipe.text() if key.startswith('C:') else source.text, {})
        with self.assertRaises(InvalidRequest) as error:
            enclosures.collect('send', {}, {(recipe.address, '')}, self.reader, None)
        self.assertEqual(error.exception.result['error'], 'private_question')
        self.reader.send.assert_not_called()

    def test_choose_privately_across_pages_and_stop_at_the_selected_address(self):
        source = question.describe('article-watches', {})
        q = Address(1, 2, 'Q', int(source.key, 16))
        watch = cli_forms.CommandForm(q.origin, 'watch-article', {}, {'文献': q.frame(':文献')})
        self.reader.notes.stored = lambda key: (source.text, {})
        article = Address(1, 2, 'D', 9)
        self.reader.send.side_effect = [
            (200, dict(node_id='0000000000000001', guild_id='0000000000000002',
                       items=[dict(article_id=f'{i:016x}')], next_before=i)) for i in (8, 9)]
        filled = cli_forms.pick(self.reader, watch, ['文献=' + cli_forms.intern(article)])
        self.assertEqual(filled, cli_forms.CommandForm(q.origin, 'watch-article', {'文献': article.frame()}))
        self.assertFalse(filled.enclosed_questions())
        self.assertEqual(self.reader.send.call_count, 2)
        self.assertEqual(self.reader.send.call_args.args[2]['before'], 8)
        self.reader.notes.store.assert_not_called()

    def test_draft_can_use_an_answer_without_granting_it_an_audience(self):
        form = cli_forms.CommandForm(self.reader.origin, 'dm', {'正文': '你好'})
        fields = {'收件人': '{这次.作者}'}
        with self.assertRaises(WrongOrigin):
            decisions.Delegation(form, fields, draft=False)
        draft = decisions.Delegation(form, fields, draft=True)
        filled, request = draft.fulfil(self.reader.owner, {'作者': cli_forms.intern(self.peer)})
        self.assertIsNone(request)
        self.assertEqual(filled.fixed['收件人'], self.peer.frame())
        own = decisions.Delegation(form, {'收件人': '我'}, draft=False)
        letter, request = own.fulfil(self.reader.owner, {})
        self.assertEqual(request, decisions.now(letter, []))
        self.assertEqual(request['member_id'], cli_forms.intern(Address(1, 2, 'U', 3)))

    def test_only_an_article_can_be_chosen_by_a_later_answer(self):
        article = cli_forms.intern(Address(1, 2, 'D', 5))
        for op in ('watch-article', 'unwatch-article'):
            form = cli_forms.CommandForm(self.reader.origin, op, {})
            plan = decisions.Delegation(form, {'文献': '{这次.新作}'}, draft=False)
            plan.check_fixed()
            filled, request = plan.fulfil(self.reader.owner, {'新作': article})
            self.assertEqual(request, decisions.now(filled, []))
            self.assertEqual(request['article_id'], article)
        letter = cli_forms.CommandForm(self.reader.origin, 'dm', {'收件人': self.peer.frame()})
        with self.assertRaises(WrongOrigin):
            decisions.Delegation(letter, {'正文': '{这次.新作}'}, draft=False)

    def test_only_a_member_role_can_defer_the_word_me(self):
        deposit = cli_forms.CommandForm(self.reader.origin, 'deposit-g', {})
        with self.assertRaises(InvalidRequest):
            decisions.Delegation(deposit, {'金额': '我'}, draft=True).check_fixed()
        letter = cli_forms.CommandForm(self.reader.origin, 'dm', {})
        plan = decisions.Delegation(letter, {'正文': '我', '收件人': '我'}, draft=True)
        plan.check_fixed()
        filled, request = plan.fulfil(self.reader.owner, {})
        self.assertIsNone(request)
        self.assertEqual(filled.fixed, {'正文': '我', '收件人': Address(1, 2, 'U', 3).frame()})

    def test_fulfilment_cannot_establish_its_own_pin(self):
        roll = Mock()
        roll.load.return_value = None, self.reader.member, self.reader.owner
        form = cli_forms.CommandForm(self.reader.origin, 'dm', {})
        with patch('skills.yonder.scripts.client.client_rpc.connection') as connect:
            with self.assertRaises(WrongOrigin):
                future.respond(roll, dict(mode='fulfil', ref=cli_forms.intern(form.address)))
            connect.assert_not_called()

    def test_permit_checks_fixed_fields_without_leaving_a_draft(self):
        text = '["command",{"type":"dm","values":{}}]'
        address = Address(1, 2, 'C', int(question.identity(text), 16))
        self.reader.send.return_value = 200, dict(definition=text)
        request = dict(mode='permit', draft=True, fields={'正文': '读读这封信'})
        future.delegated(None, self.reader, address, request)
        self.reader.notes.store.assert_not_called()
        request['fields']['正文'] = '  '
        with self.assertRaises(InvalidRequest):
            future.delegated(None, self.reader, address, request)

    def test_fulfil_uses_the_verified_original_without_fetching_it_again(self):
        text = cli_forms.CommandForm(self.reader.origin, 'dm', {'收件人': self.peer.frame(), '正文': '看这里 = !'}).text()
        address = Address(1, 2, 'C', int(question.identity(text), 16))
        self.reader.send.side_effect = [(200, dict(definition=text))]
        request = dict(mode='fulfil', draft=False, fields={}, key='once')
        with patch.object(future, 'run', return_value=(200, dict(message_id='⟬M5⟭'))) as run:
            reply = future.delegated(SimpleNamespace(root=self.root), self.reader, address, request)
        self.assertEqual(reply, dict(ref='⟬M5⟭'))
        sent, = run.call_args.args
        self.assertEqual(sent['member_id'], cli_forms.intern(self.peer))
        self.assertEqual(sent['body'], '看这里 = !')
        self.assertEqual(sent['key'], 'once')
        self.reader.notes.store.assert_not_called()
