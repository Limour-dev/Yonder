"""Question identity, a reader's place, and an observation have different lifetimes."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from skills.yonder.scripts import future
from skills.yonder.scripts.client import cli_forms, question, question_exchange
from skills.yonder.scripts.client.addresses import Address, address_scope
from skills.yonder.scripts.client.cli_request import InvalidRequest
from skills.yonder.scripts.client.common import hex_id


class Readings(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(address_scope(home))
        member = SimpleNamespace(recipient=SimpleNamespace(private_bytes_raw=lambda: bytes(32)))
        self.book = cli_forms.Reader(home, b'reader', member, Mock(), (1, 2))
        self.query = question.describe('search', dict(keyword='湖'))
        self.address = Address(1, 2, 'Q', int(self.query.key, 16))

    def article(self, number, cursor=None):
        return 200, dict(node_id=hex_id(1), guild_id=hex_id(2), next_before=cursor,
                         items=[dict(article_id=hex_id(number), author=hex_id(3))])

    def test_observation_starts_at_the_head_and_leaves_the_reader_in_place(self):
        self.book.keep(self.query, page_size=1)
        self.book.keep(self.query)
        self.book.send.side_effect = [self.article(5, 4), self.article(6, 5), self.article(5), self.article(4)]
        _, reading = self.book.resolve(self.query.key)
        commits = []
        reading.read('', False, commits)
        commit, = commits
        commit()
        observed = future.snapshot(self.book, self.address)
        self.assertEqual([row['文献'] for row in observed['rows']],
                         [cli_forms.intern(Address(1, 2, 'D', n)) for n in (6, 5)])
        _, reading = self.book.resolve(self.query.key)
        reading.read('', True, [])
        calls = [call.args[2] for call in self.book.send.call_args_list]
        self.assertEqual([c.get('before') for c in calls], [None, None, 5, 4])
        self.assertEqual(calls[-1]['page_size'], 1)
        self.assertEqual(question_exchange.enclosures(self.book, [(self.address, '')]), ['["search",{"keyword":"湖"}]'])

    def test_received_question_is_resolved_once_per_observation_not_adopted(self):
        original = 200, dict(question_id=self.query.key, definition=self.query.text, enclosed=True)
        self.book.send.side_effect = [original, self.article(5), original, self.article(6)]
        first = future.snapshot(self.book, self.address)
        second = future.snapshot(self.book, self.address)
        self.assertNotEqual(first['rows'], second['rows'])
        self.assertEqual([call.args[1] for call in self.book.send.call_args_list],
                         ['question', 'search', 'question', 'search'])
        self.assertIsNone(self.book.stored(self.query.key))

    def test_projected_answers_must_match_the_returned_question_identity(self):
        self.book.keep(self.query)
        self.book.planned = Mock(return_value=(200, dict(question_id=self.query.key, items=[],
                                                         definition=question.describe('search', {}).text)))
        _, reading = self.book.resolve(self.query.key)
        with self.assertRaises(InvalidRequest):
            reading.read('作者', False, [])
