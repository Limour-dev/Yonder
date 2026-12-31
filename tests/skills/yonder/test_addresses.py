"""Address book invariants in an isolated user home, without a running guild."""
from concurrent.futures import ProcessPoolExecutor
from contextlib import chdir, closing
from io import BytesIO
import multiprocessing
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from skills.yonder.scripts import scene
from skills.yonder.scripts.client import addresses as a
from skills.yonder.scripts.client import answers, brief, cli_objects, cli_output, desk, letters, mail, text_refs
from skills.yonder.scripts.client.cli_request import InvalidRequest
from skills.yonder.scripts.client.common import hex_id
from skills.yonder.scripts.client.encounter import Encounter
from skills.yonder.scripts.client.handoff import Delivery, Output
from skills.yonder.scripts.client.marks import Marks
from skills.yonder.scripts.client.__main__ import address_request, run
from skills.yonder.scripts.client.client_paths import MemberPaths


USER = a.Address(1, 2, 'U', 3)


def register(i):
    return a.AddressBook().intern([USER, a.Address(1, 2, 'M', i + 1)])[USER]


class Addresses(unittest.TestCase):
    def setUp(self):
        home = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, HOME=home))
        self.path = a.address_directory() / a.BOOK
        self.book = a.AddressBook()

    def test_one_paper_from_receipt_shelf_letter_and_answer(self):
        paper = a.Address(1, 2, 'D', 4)
        other = paper._replace(guild=5)
        refs = brief.References(paper[:2])
        key = '0000000000000004'
        receipt = refs.render('publish-article', dict(article_id=key, event_id=key))
        code = receipt['article_id']
        self.assertNotEqual(code, receipt['event_id'])
        row = dict(article_id=key, seq=9, title='湖', author='0000000000000003')
        raw = dict(items=[row], guild_id='0000000000000002')
        shelf = refs.render('search', raw, business=True)
        self.assertIn(code, scene.render('search', shelf))
        self.assertEqual(cli_output.structured('search', 200, shelf)['items'][0]['article_id'], code)
        self.assertNotIn('seq', shelf['items'][0])
        self.assertEqual(row['seq'], 9)
        self.assertEqual(raw['guild_id'], '0000000000000002')
        answer, = answers.AnswerPage(paper[:2], 'search', {}, raw).rows()
        value = answer.values['文献']
        self.assertEqual(value, paper.frame())
        self.assertEqual(answer.record('作者')['source'], paper.frame())
        body = value + ' ' + paper.frame(':3') + ' ' + other.frame()
        letter = refs.render('message', dict(body=body))
        whole, passage, distant = letter['body'].split()
        self.assertEqual((whole, passage), (code, code[:-1] + ':3⟭'))
        self.assertNotEqual(distant, code)
        self.assertEqual(text_refs.expand(letter['body']), body)

    def test_the_address_of_an_encounter_round_trips_even_in_a_dm(self):
        paper = a.Address(1, 2, 'D', 4)
        place = dict(around=paper.frame(':3'), room_id=hex_id(5))
        person = dict(member_id=hex_id(3), name='林舟', presence_id=hex_id(6), places=[place])
        shown = brief.References(USER[:2]).render('presence', dict(visited=place, present=[person]), business=True)
        here = shown['visited']
        self.assertEqual(shown['present'][0]['places'], [here])
        self.assertIn(f"{here['room_id']} 围绕 {here['around']}", scene.render('presence', shown))
        args = here.copy()
        _, target = address_request('say', args)
        self.assertEqual(target.origin, USER[:2])
        self.assertEqual(args, dict(place=place))
        foreign = paper._replace(guild=7)
        with self.assertRaises(a.WrongOrigin):
            address_request('say', dict(here, around=self.book.intern([foreign])[foreign]))

    def test_one_letter_from_history_unread_and_a_question(self):
        refs = brief.References(USER[:2])
        key = hex_id(4)
        author = hex_id(USER.object_id)
        room = dict(kind='dm', room_id=key, members=[], unread=1)
        item = dict(message_id=key, sender=author, name=author, body=USER.frame(), seq=3)
        page = dict(guild_id=hex_id(2), room=room, items=[item])
        opened = refs.render('message', item | dict(room_id=key, guild_id=hex_id(2)), business=True)
        code = opened['message_id']
        self.assertNotEqual(opened['room_id'], code)
        self.assertEqual(opened['body'], opened['sender'])
        self.assertEqual(cli_output.structured('message', 200, opened)['id'], code)
        for action in ('messages', 'unread'):
            shown = refs.render(action, page, business=True)
            self.assertIn(code, scene.render(action, shown))
            row, = cli_output.structured(action, 200, shown)['items']
            self.assertEqual(row, dict(message_id=code, sender=opened['sender'], name=opened['sender'], body=opened['body']))
        q = a.Address(1, 2, 'Q', 5)
        result = dict(question_id=hex_id(5), projection=q.frame(':发件人'),
                      items=[dict(source=a.Address(1, 2, 'M', 4).frame(), value=USER.frame())])
        answer = refs.render('messages', result, business=True)
        self.assertIn(code, scene.render('messages', answer))
        self.assertEqual(cli_output.structured('messages', 200, answer)['items'], [dict(source=code, value=opened['sender'])])

    def test_faded_text_keeps_its_address_but_is_not_a_readable_letter(self):
        refs = brief.References(USER[:2])
        item = dict(guild_id=hex_id(2), message_id=hex_id(4), sender=hex_id(3), public=True, body={'faded': True})
        opened = refs.render('message', item, business=True)
        text = scene.render('message', opened)
        self.assertIn(opened['message_id'], text)
        self.assertIn('原文已消逝', text)
        self.assertEqual(cli_output.structured('message', 200, opened)['body'], item['body'])
        self.assertFalse(mail.complete(opened))
        life = dict(use_id='⟬E3⟭', born_at='2030-01-01', expires_at='2030-01-31', faded=True, eternal=False)
        self.assertIn('不能恢复或复用', scene.render('original-life', life))

    def test_unread_parts_do_not_enter_the_address_book(self):
        refs = brief.References(USER[:2])
        hidden = a.Address(1, 2, 'D', 9)
        original = dict(message_id=hex_id(4), sender=hex_id(3), room_id=hex_id(6),
                        body='# ' + hidden.frame() + '\n- first\n- second')
        selected = original.copy()
        desk.selection({}, ':I2')(selected)
        for business in (True, False):
            item = refs.render('message', selected, business=business)
            self.assertEqual(item['body'], '- second')
            self.assertNotIn('sections', item)
            page = refs.render('messages', dict(items=[original], headers_only=True), business=business)
            self.assertNotIn('body', page['items'][0])
        with self.book.database() as db:
            self.assertFalse(db.execute("SELECT 1 FROM refs WHERE kind='D'").fetchone())

    def test_a_preview_cannot_earn_a_read_mark(self):
        session = Mock()
        row = dict(message_id=hex_id(4), body='whole', body_preview='excerpt')
        room = hex_id(6)
        session.send.return_value = 200, dict(room=dict(room_id=room), items=[row])
        commits = []
        with self.assertRaises(ValueError):
            letters.unread(session, dict(room_id=room), commits)
        self.assertFalse(commits)

    def test_only_the_record_can_identify_an_edition_or_a_person(self):
        key = '0000000000000003'
        refs = brief.References((1, 2))
        rows = [dict(restricted=True, revision_id=key), dict(clause_id=key, revision_id=key),
                dict(article_id=key, revision_id=key)]
        quote, clause, paper = refs.shorten(dict(items=rows))['items']
        self.assertEqual(quote['revision_id'], clause['revision_id'])
        self.assertTrue(clause['revision_id'].startswith('⟬E'))
        self.assertEqual(paper['revision_id'], paper['article_id'])
        self.assertTrue(paper['revision_id'].startswith('⟬D'))
        name = '0000000000000007'
        result = refs.shorten(dict(sender=key, name=name, unknown_member_id=key, fields=[dict(name=key)]))
        self.assertEqual((result['name'], result['unknown_member_id'], result['fields'][0]['name']), (name, key, key))
        self.assertEqual(refs.shorten(dict(sender=key, name=key))['name'], result['sender'])

    def test_only_the_open_question_names_its_columns_and_projection(self):
        refs = brief.References((1, 2))
        q, nested = a.Address(1, 2, 'Q', 4), a.Address(1, 2, 'Q', 5)
        self.book.names(q, adopt={'作者': 'Writer'})
        self.book.names(nested, adopt={'作者': 'Other'})
        answer = dict(source=USER.frame(), bindings=[dict(name='作者', value=USER.frame())])
        page = dict(filters=dict(question_id='0000000000000005'), question_id='0000000000000004',
                    columns=[dict(name='作者', kind='U')], answer_roles=[q.frame(':作者')], items=[answer])
        result = refs.render('ask', page)
        self.assertEqual(result['columns'][0]['name'], 'Writer')
        self.assertEqual(result['items'][0]['bindings'][0]['name'], 'Writer')
        self.assertEqual(page['columns'][0]['name'], '作者')
        projected = page | dict(projection=q.frame(':作者'), items=[dict(value=USER.frame(), source=USER.frame())])
        result = refs.render('ask', projected)
        self.assertEqual(result['projection'], result['answer_roles'][0])
        self.assertIn(':Writer⟭', scene.render('ask', result))
        self.assertNotIn('columns', cli_output.structured('ask', 200, result))

    def test_unknown_frames_cannot_become_local_references(self):
        unknown = USER._replace(tag='P')
        with self.assertRaises(a.UnknownReference):
            text_refs.local(unknown.frame())
        with self.assertRaises(InvalidRequest):
            text_refs.expand('⟬P1⟭', private=True)
        prose = f'⟬P1⟭ {{{unknown.stable}}}'
        self.assertEqual(text_refs.expand(text_refs.local(prose)), prose)
        self.assertFalse(self.path.exists())

    def test_unavailable_book_never_makes_a_locator_or_literal_look_local(self):
        raw = dict(message_id='0000000000000004', paragraph=2, body='⟬D5⟭ ' + USER.frame())
        with patch.object(a.AddressBook, 'intern', side_effect=a.BookUnavailable):
            message = brief.References((1, 2)).render('message', raw)
        self.assertEqual(message['warning'], brief.WARNING)
        original = scene.render('message', message | dict(guild_id='guild', sender='author', public=True))
        self.assertIn('正文可提及 ' + raw['message_id'] + ':2', original)
        self.assertEqual(message['body'], '⟬⟬D5⟭⟭ {' + USER.stable + '}')

    def test_first_encounter_keeps_old_codes_and_clause_kind(self):
        with patch.object(a, 'SCHEMA', a.SCHEMA.replace(a.TAGS, a.KINDS.removesuffix('YZ'))):
            clause = USER._replace(tag='H')
            old = self.book.intern([clause])[clause]
        turn = USER._replace(tag='Y')
        new = self.book.intern([turn])[turn]
        self.assertEqual(self.book.lookup([old, new]), {old: clause, new: turn})

    def test_mark_can_travel_without_a_member_directory(self):
        status, result = run(dict(action='mark'))
        self.assertEqual(status, 200)
        mark, ref = result['mark'], result['ref']
        self.assertEqual(run(dict(action='resolve', object_ids=[mark])), (200, dict(ids=[None], refs=[ref])))
        with TemporaryDirectory() as home, patch.dict(os.environ, HOME=home):
            status, page = run(dict(action='read', refs=[ref]))
            self.assertEqual(status, 200)
            self.assertEqual(page['items'][0]['result']['ref'], ref)
            self.assertEqual(self.book.resolve(page['items'][0]['result']['mark'])[0].stable, ref)

    def test_an_existing_free_mark_cannot_be_claimed_by_an_identical_object_number(self):
        free = a.Address(1, 2, 'Z', 3)
        obj = free._replace(tag='O')
        with patch.object(a, 'SCHEMA', a.SCHEMA.replace(a.TAGS, a.KINDS)):
            old = self.book.intern([free, obj])
        paired = free._replace(tag='z')
        status, page = run(dict(action='read', refs=[free.stable, paired.stable]))
        self.assertEqual(status, 200)
        original, new = (entry['result'] for entry in page['items'])
        self.assertNotIn('object_id', original)
        self.assertEqual(original['mark'], old[free])
        self.assertEqual(new['object_id'], old[obj])
        self.assertNotEqual(new['mark'], old[free])
        self.assertEqual(self.book.resolve(new['mark'])[0], paired)
        self.assertEqual(self.book.resolve(old[free])[0], free)
        self.assertFalse(text_refs.contains(free.frame(), paired.frame()))
        self.assertFalse(text_refs.contains(paired.frame(), free.frame()))
        for tag in (new['mark'], paired.stable, old[obj]):
            data = dict(object_id=tag)
            _, target = address_request('object', data)
            self.assertEqual((target.origin, data), (obj.origin, dict(object_id=hex_id(3))))
        with self.assertRaises(InvalidRequest):
            address_request('object', dict(object_id=old[free]))
        self.assertEqual(text_refs.expand_sql('SELECT ' + old[obj]), 'SELECT ' + paired.frame())
        self.assertEqual(brief.resolve([new['mark'], old[free]])['refs'], [paired.stable, free.stable])

    def test_citing_a_book_away_is_not_addressing_its_guild(self):
        mark = a.Address(5, 6, 'z', USER.object_id)
        codes = self.book.intern([mark, mark.subject, USER])
        for code in (codes[mark], codes[mark.subject], mark.stable):
            with self.assertRaises(a.WrongOrigin):
                address_request('give-object', dict(object_id=code, member_id=codes[USER]))
            local = a.Address(*USER.origin, 'G', USER.guild)
            data = dict(refs=[code], within=[local.stable])
            _, target = address_request('mentions', data)
            self.assertEqual((target.origin, data['targets']), (USER.origin, [mark.frame()]))
        with self.assertRaises(a.WrongType):
            address_request('give-object', dict(object_id=codes[USER], member_id=codes[USER]))

    def test_offline_mark_upgrades_a_book_without_renumbering(self):
        with patch.object(a, 'SCHEMA', a.SCHEMA.replace(a.TAGS, a.KINDS.removesuffix('Z'))):
            old = self.book.intern([USER])[USER]
        mark = a.Address.mark()
        code = self.book.intern([mark])[mark]
        self.assertIsNone(mark.origin)
        self.assertEqual(self.book.lookup([old, code]), {old: USER, code: mark})
        with self.book.database() as db, self.assertRaises(sqlite3.IntegrityError):
            db.execute("DELETE FROM refs WHERE kind='Z'")

    def test_new_kinds_preserve_existing_numbers_and_guards(self):
        with patch.object(a, 'SCHEMA', a.SCHEMA.replace(a.TAGS, a.KINDS.replace('KA', ''))):
            old = self.book.intern([USER])[USER]
        relation = USER._replace(tag='K')
        code = self.book.intern([relation])[relation]
        self.assertEqual(self.book.lookup([old, code]), {old: USER, code: relation})
        with self.book.database() as db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute('DELETE FROM refs')

    def test_receipts_are_read_by_address_not_by_local_history(self):
        visits = Mock()
        visit = visits.at.return_value
        visit.marks = Marks(Path.home() / 'member', b'bob')
        for key, view in [('event_id', 'history'), ('entry_id', 'invites')]:
            kind = 'E' if key == 'event_id' else 'X'
            visit.send.return_value = 200, dict(view=view, items=[], next_before=None)
            status, _, action = cli_objects.original(visits, a.Address(1, 2, kind, 5).stable, Output())
            self.assertEqual((status, action), (200, view))
            visit.send.assert_called_with(visit.member, 'receipt', {key: hex_id(5)}, '')

    def test_a_list_leads_back_to_an_edition_but_only_the_original_can_guard_an_edit(self):
        visit = Mock()
        visit.paths.home, visit.scope = Path.home() / 'member', b'alice'
        visit.marks = Marks(visit.paths.home, visit.scope, lambda _: 'morning')
        clause = dict(clause_id=hex_id(3), revision_id=hex_id(4))
        visits = Mock()
        visits.at.return_value = visit
        edition = a.Address(1, 2, 'E', 4).stable
        output = Output('scene')
        Encounter(visit, 'clauses', {}, output).record(dict(items=[clause]))
        Delivery('clauses', 200, {}, output).receive()
        edit = dict(clause_id=clause['clause_id'])
        with self.assertRaises(InvalidRequest):
            visit.marks.revise('edit-clause', edit)
        visit.send.side_effect = [(409, dict(error='state_changed')), (200, clause | dict(view='clause'))]
        self.assertEqual(cli_objects.original(visits, edition, output)[0], 409)
        self.assertFalse(output.seen)
        status, reply, action = cli_objects.original(visits, edition, output)
        self.assertEqual((status, action), (200, 'clause'))
        with self.assertRaises(InvalidRequest):
            visit.marks.revise('edit-clause', edit)
        Delivery('read', status, reply, output).receive()
        with self.assertRaises(InvalidRequest):
            Marks(visit.paths.home, visit.scope, lambda _: 'evening').revise('edit-clause', edit)
        visit.marks.revise('edit-clause', edit)
        self.assertEqual(edit, clause)

    def test_only_delivered_originals_choose_an_edition_in_a_partial_batch(self):
        visits = Mock()
        visit = visits.at.return_value
        visit.marks = Marks(Path.home() / 'member', b'alice', lambda _: 'morning')
        first = dict(clause_id=hex_id(3), revision_id=hex_id(4))
        second = dict(clause_id=hex_id(5), revision_id=hex_id(6))
        visit.send.side_effect = [(200, first), (200, second)]
        items = [dict(action='read', ref=a.Address(1, 2, 'H', i).stable) for i in (3, 5)]
        output = Output('scene')
        # The second original fails locally after its edit condition has already been captured.
        observe = visit.marks.observe

        def fail_second(action, result, seen):
            observe(action, result, seen)
            if result is second:
                raise ValueError

        with patch.object(Marks, 'observe', lambda _, *args: fail_second(*args)):
            status, result = cli_objects.execute(visits, None, items, output)
        self.assertEqual(status, 207)
        self.assertEqual([c.args[1] for c in visit.send.call_args_list], ['clause', 'clause'])
        delivery = Delivery('read', status, result, output)
        stream = BytesIO()
        with patch.object(stream, 'flush', side_effect=BrokenPipeError):
            self.assertEqual(delivery.present(stream, BytesIO()), 1)
        edit = dict(clause_id=first['clause_id'])
        with self.assertRaises(InvalidRequest):
            visit.marks.revise('edit-clause', edit)
        # A partial result exits nonzero even when the successful item reached its reader.
        self.assertEqual(delivery.present(BytesIO(), BytesIO()), 1)
        visit.marks.revise('edit-clause', edit)
        self.assertEqual(edit, first)
        with self.assertRaises(InvalidRequest):
            visit.marks.revise('edit-clause', dict(clause_id=second['clause_id']))
        self.assertEqual(visit.send.call_count, 2)

    def test_minimal_receipt_settles_only_the_write_once(self):
        output = Output('scene')
        settled, seen = Mock(), Mock()
        output.receipts.append(settled)
        output.seen.append(seen)
        delivery = Delivery('send', 200, dict(message_id='⟬M1⟭'), output)
        self.assertEqual(delivery.present(BytesIO(), BytesIO(), scene=Mock(side_effect=ValueError)), 0)
        delivery.receive()
        settled.assert_called_once_with()
        seen.assert_not_called()

    def test_parallel_first_registration_and_read_only_hits(self):
        with ProcessPoolExecutor(4, mp_context=multiprocessing.get_context('spawn')) as pool:
            self.assertEqual(set(pool.map(register, range(10))), {'⟬U1⟭'})
        with closing(sqlite3.connect(self.path)) as db:
            def version():
                return db.execute('PRAGMA data_version').fetchone()
            before = version()
            self.assertEqual(self.book.intern([USER] * 200), {USER: '⟬U1⟭'})
            self.assertEqual(self.book.lookup(['⟬U1⟭']), {'⟬U1⟭': USER})
            self.assertEqual(version(), before)
        self.assertEqual(register(10), '⟬U1⟭')
        self.assertEqual(self.book.lookup(['⟬M12⟭'])['⟬M12⟭'].object_id, 11)

    def test_offline_scope_and_syntax(self):
        targets = [USER, USER._replace(node=4), USER._replace(guild=5), USER._replace(tag='R')]
        codes = self.book.intern(targets)
        self.assertEqual(list(codes.values()), ['⟬U1⟭', '⟬U2⟭', '⟬U3⟭', '⟬R4⟭'])
        with chdir(Path.home()), patch.object(MemberPaths, 'select', side_effect=AssertionError):
            status, reply = run(dict(action='resolve', port=None, object_ids=['⟬R4⟭', '⟬U1⟭', '⟬R4⟭']))
            self.assertEqual(status, 200)
            self.assertEqual(reply['refs'], [targets[-1].stable, USER.stable, targets[-1].stable])
        for code in ('@U1', '⟬U_1234⟭', '⟬R1⟭', '⟬U0⟭', '⟬U01⟭', '⟬U-1⟭', '⟬U１⟭', '⟬u1⟭', '⟬U5⟭',
                     f'⟬U{2**63}⟭', '⟬U' + '9'*5000 + '⟭'):
            with self.assertRaises(a.UnknownReference):
                self.book.lookup([code])

    def test_guild_and_member_share_immutable_numbers(self):
        self.book.intern([USER])
        guild = a.Address(1, 2, 'G', 2)
        self.assertEqual(self.book.intern([guild])[guild], '⟬G2⟭')
        self.assertEqual(self.book.lookup(['⟬U1⟭', '⟬G2⟭']), {'⟬U1⟭': USER, '⟬G2⟭': guild})
        with closing(sqlite3.connect(self.path)) as db:
            for sql in ('DELETE FROM refs', 'UPDATE refs SET number=99'):
                with self.assertRaisesRegex(sqlite3.IntegrityError, 'immutable'):
                    db.execute(sql)

    def test_unpaired_missing_corrupt_or_rolled_back_storage(self):
        self.book.intern([USER])
        old = self.path.read_bytes()
        self.book.intern([USER._replace(guild=4)])
        owner = self.path.with_name(a.OWNER)
        for path, damaged in ((self.path, old), (self.path, b'bad'), (owner, None), (self.path, None)):
            original = path.read_bytes()
            if damaged is None:
                path.unlink()
            else:
                path.write_bytes(damaged)
            with self.assertRaises(a.BookUnavailable):
                self.book.intern([USER._replace(guild=6)])
            with self.assertRaises(a.BookUnavailable):
                self.book.lookup(['⟬U1⟭'])
            if damaged is None:
                self.assertFalse(path.exists())
            path.write_bytes(original)
            path.chmod(0o600)
        self.assertEqual(self.book.lookup(['⟬U1⟭']), {'⟬U1⟭': USER})
