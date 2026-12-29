"""Question identity, a reader's place, and an observation have different lifetimes."""
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from skills.yonder.scripts import future
from skills.yonder.scripts.client import cli_forms, question, question_exchange
from skills.yonder.scripts.client.addresses import Address, WrongOrigin, address_scope
from skills.yonder.scripts.client.api_generated import PAGE_LIMIT
from skills.yonder.scripts.client.cli_request import InvalidRequest
from skills.yonder.scripts.client.common import hex_id
from skills.yonder.scripts.client.marks import Marks, NoNextPage
from skills.yonder.scripts.client.notebook import Notebook


class Readings(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(address_scope(home))
        member = SimpleNamespace(recipient=SimpleNamespace(private_bytes_raw=lambda: bytes(32)))
        self.reader = cli_forms.Reader(home, b'reader', member, Mock(), (1, 2))
        self.pending = []
        self.bookmark = partial(Marks(home, self.reader.scope).page, seen=self.pending)
        self.query = question.describe('search', dict(keyword='湖'))
        self.address = Address(1, 2, 'Q', int(self.query.key, 16))

    def article(self, number, cursor=None):
        return 200, dict(node_id=hex_id(1), guild_id=hex_id(2), next_before=cursor,
                         items=[dict(article_id=hex_id(number), author=hex_id(3))])

    def test_an_unreadable_original_is_not_a_cache_miss(self):
        notes = self.reader.notes
        notes.keep(self.query)
        other = Notebook(self.reader.home, (1, 2), b'x' * 32)
        with self.assertRaises(InvalidRequest) as error:
            other.stored(self.query.key)
        self.assertEqual(error.exception.result['error'], 'private_question')
        with self.assertRaises(InvalidRequest):
            other.store(self.query.key, self.query.text, {})
        with self.assertRaises(InvalidRequest) as error:
            notes.store(self.query.key, question.describe('search', {}).text, {})
        self.assertEqual(error.exception.result['error'], 'invalid_question')
        self.assertEqual(notes.stored(self.query.key), [self.query.text, dict(page_size=5)])
        self.reader.send.assert_not_called()

    def test_pins_follow_one_identity_and_guild_not_the_directory(self):
        notes = self.reader.notes
        notes.pin(self.address, '作者', 'U', '读过同一本书的人')
        notes.pin(self.address, '文献', 'D', '另有出处')
        raw = notes.path.read_bytes()
        self.assertNotIn('读过同一本书的人'.encode(), raw)
        self.assertNotIn(self.address.stable.encode(), raw)
        self.assertEqual(Notebook(self.reader.home, (1, 3), bytes(32)).pins(), [])
        other = Notebook(self.reader.home, (1, 2), b'x' * 32)
        self.assertEqual(other.pins(), [])
        self.assertFalse(other.pin(self.address, '作者'))
        self.assertEqual(notes.pins('U'), [[self.address.stable, '作者', 'U', '读过同一本书的人']])
        self.assertIsNone(notes.stored(self.query.key))

    def test_observation_starts_at_the_head_and_leaves_the_reader_in_place(self):
        self.reader.notes.keep(self.query, page_size=1)
        self.reader.notes.keep(self.query)
        self.reader.send.side_effect = [self.article(5, 4), self.article(6, 5), self.article(5), self.article(4)]
        _, reading = self.reader.resolve(self.query.key)
        reading.read('', False, self.bookmark)
        self.pending.pop()()
        observed = future.snapshot(self.reader, self.address)
        self.assertEqual([row['文献'] for row in observed['rows']],
                         [cli_forms.intern(Address(1, 2, 'D', n)) for n in (6, 5)])
        _, reading = self.reader.resolve(self.query.key)
        reading.read('', True, self.bookmark)
        calls = [call.args[2] for call in self.reader.send.call_args_list]
        self.assertEqual([c.get('before') for c in calls], [None, None, 5, 4])
        self.assertEqual(calls[-1]['page_size'], 1)
        self.assertEqual(question_exchange.enclosures(self.reader, [(self.address, '')]), ['["search",{"keyword":"湖"}]'])

    def test_one_private_read_follows_each_source_once_and_keeps_the_first_witness(self):
        mail = self.reader.notes.keep(question.describe('messages', dict(mailbox=True, keyword='燕子')))
        papers = question.describe('find', dict(relation_id=hex_id(1), bindings=[
            dict(name='作者', value=mail.frame(':发件人'))]))
        self.reader.notes.keep(papers)
        _, reading = self.reader.resolve(papers.key)

        def replies(first):
            def page(rows, cursor=None):
                return dict(node_id=hex_id(1), guild_id=hex_id(2), items=rows, next_before=cursor)

            def work(n):
                source = Address(1, 2, 'D', n).frame()
                return dict(source=source, bindings=[dict(name='作者', value=Address(1, 2, 'U', n).frame()),
                                                   dict(name='文献', value=source)])

            people = range(first, first + PAGE_LIMIT)
            letters = [dict(message_id=hex_id(n), sender=hex_id(n), body='燕子') for n in people]
            relation = dict(roles=[dict(name='作者'), dict(name='文献')])
            yield 200, page(letters, 70)
            yield 200, page([dict(message_id=hex_id(71), sender=hex_id(71), body='燕子')])
            public = dict(relation=relation, question_id=hex_id(99))
            yield 200, page([work(n) for n in people], 80) | public
            yield 200, page([work(first), work(71)]) | public

        self.reader.send.side_effect = replies(1)
        _, result = reading.read('作者', False, self.bookmark, all_pages=True)
        self.assertEqual([row['value'] for row in result['items']],
                         [Address(1, 2, 'U', n).frame() for n in (*range(1, PAGE_LIMIT + 1), 71)])
        self.assertEqual(result['items'][0]['witnesses'], [Address(1, 2, 'M', 1).frame()])
        self.assertEqual(result['question_id'], papers.key)
        self.assertIsNone(result['next_before'])
        calls = self.reader.send.call_args_list
        self.assertEqual([c.args[1] for c in calls], ['messages', 'messages', 'find', 'find'])
        self.assertTrue(all('keyword' not in c.args[2] for c in calls))
        self.assertTrue(all(not c.args[2]['bindings'] for c in calls[2:]))
        self.reader.send.side_effect = replies(2)
        _, observed = reading.observe()
        self.assertEqual(next(observed.rows()).values['作者'], Address(1, 2, 'U', 2).frame())
        self.assertEqual(self.reader.send.call_count, 8)

    def test_continuing_a_local_role_counts_distinct_values_not_source_rows(self):
        local = question.describe('search', dict(draft_id=hex_id(3)))
        self.reader.notes.keep(local, page_size=1)
        _, reading = self.reader.resolve(local.key)

        def replies():
            yield self.article(5, 4)
            yield self.article(4, 3)  # Another work by the first author.
            _, last = self.article(3)
            last['items'][0]['author'] = hex_id(7)
            yield 200, last

        self.reader.send.side_effect = replies()
        _, first = reading.read('作者', False, self.bookmark)
        self.assertEqual(first['next_before'], 1)
        self.assertEqual(first['items'][0]['source'], Address(1, 2, 'D', 5).frame())
        self.pending.pop()()
        self.reader.send.side_effect = replies()
        _, last = reading.read('作者', True, self.bookmark)
        self.assertEqual(last['items'][0]['value'], Address(1, 2, 'U', 7).frame())
        self.assertIsNone(last['next_before'])
        self.assertEqual([call.args[2].get('before') for call in self.reader.send.call_args_list], [None, 4, 3] * 2)

    def test_a_bad_intermediate_page_cannot_contribute_to_a_local_projection(self):
        local = question.describe('search', dict(draft_id=hex_id(3)))
        self.reader.notes.keep(local)
        _, reading = self.reader.resolve(local.key)
        for change, error in [(dict(guild_id=hex_id(9)), WrongOrigin), (dict(next_before=4), InvalidRequest)]:
            with self.subTest(change=change):
                self.reader.send.side_effect = [self.article(5, 4), (200, self.article(4)[1] | change), self.article(3)]
                with self.assertRaises(error):
                    reading.read('作者', False, self.bookmark, all_pages=True)
                self.assertFalse(self.pending)

    def test_turns_keep_their_place_and_late_delivery_cannot_turn_back_a_page(self):
        current = Mock(return_value='morning')

        def turn():
            return partial(Marks(self.reader.home, self.reader.scope, current).page, seen=self.pending)

        morning = turn()
        query = ('question', dict(key=self.query.key, role='作者'))
        morning(*query).leave(3)
        current.return_value = 'evening'
        with self.assertRaises(NoNextPage):
            morning(*query, resume=True)
        self.pending.pop()()
        self.assertEqual(morning(*query, resume=True).cursor, 3)
        current.assert_called_once_with(self.reader.home)
        evening = turn()
        with self.assertRaises(NoNextPage):
            evening(*query, resume=True)
        late = morning(*query, resume=True)
        morning(*query, resume=True).leave(6)
        late.leave(None)
        for deliver in self.pending:
            deliver()
        self.assertEqual(morning(*query, resume=True).cursor, 6)

    def test_received_question_is_resolved_once_per_observation_not_adopted(self):
        original = 200, dict(question_id=self.query.key, definition=self.query.text, enclosed=True)
        self.reader.send.side_effect = [original, self.article(5), original, self.article(6)]
        first = future.snapshot(self.reader, self.address)
        second = future.snapshot(self.reader, self.address)
        self.assertNotEqual(first['rows'], second['rows'])
        self.assertEqual([call.args[1] for call in self.reader.send.call_args_list],
                         ['question', 'search', 'question', 'search'])
        self.assertIsNone(self.reader.notes.stored(self.query.key))

    def test_projected_answers_must_match_the_returned_question_identity(self):
        self.reader.notes.keep(self.query)
        self.reader.planned = Mock(return_value=(200, dict(question_id=self.query.key, items=[],
                                                         definition=question.describe('search', {}).text)))
        _, reading = self.reader.resolve(self.query.key)
        with self.assertRaises(InvalidRequest):
            reading.read('作者', False, self.bookmark)

    def outline(self, number, *, registered=True, role='作者'):
        node = dict(sources=['r', 'r'], widths=[1, 1], equal=[[0, 1]], parts=[], head=[0], kinds=['U'])
        return 200, dict(node_id=hex_id(1), guild_id=hex_id(2), question_id=hex_id(number),
                         roles=[role], registered=registered, outline=[node])

    def test_only_registered_questions_with_the_same_roles_can_supply_a_proof(self):
        self.reader.send.side_effect = [self.outline(1, registered=False), self.outline(2),
                                        self.outline(3, role='署名'), self.outline(4, registered=False),
                                        self.outline(5), (200, dict(question_id=hex_id(2))), self.outline(2)]
        results = [self.reader.planned('answers', dict(question_id=hex_id(i), describe_only=True))[1]
                   for i in range(1, 6)]
        self.assertEqual(len({r['mathematical_id'] for r in results}), 1)
        self.assertEqual([r['question_id'] for r in results], [hex_id(i) for i in (1, 2, 3, 4, 2)])
        proof, = [c.args[2] for c in self.reader.send.call_args_list if c.args[1] == 'register-question']
        self.assertEqual(proof, dict(proof=[dict(question_id=hex_id(i), reductions=[[0, 0]], order=[0])
                                           for i in (2, 5)]))

    def test_failed_proof_leaves_the_plan_and_both_addresses_intact(self):
        self.reader.send.side_effect = [self.outline(1), self.outline(2), OSError(), self.article(3)]
        self.reader.revisit(hex_id(1))
        _, result = self.reader.planned('answers', dict(question_id=hex_id(2)))
        self.assertTrue(result['mathematical_id'])
        self.assertEqual(self.reader.send.call_args.args[2], dict(question_id=hex_id(2), reductions=[[0, 0]]))
        for key in (hex_id(1), hex_id(2)):
            self.assertEqual(self.reader.notes.canonical(key), key)
