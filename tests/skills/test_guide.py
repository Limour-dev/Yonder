"""Read the bundled Skill's help without a member or a running node."""
import unittest

from skills.yonder.scripts.client.__main__ import build_parser
from skills.yonder.scripts.guide import GuildParser, PLACES


class Guide(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.guide = build_parser(skill=True, parser_class=GuildParser)

    def test_every_command_and_topic_renders(self):
        for topic in (*self.guide.pages, *PLACES, 'common', 'gear', 'map', 'terms'):
            with self.subTest(topic=topic):
                self.assertTrue(self.guide.visit(topic).strip())

    def test_posting_and_restriction_options(self):
        for action in ('post', 'post-bounty'):
            page = self.guide.visit(action)
            self.assertIn('(--criteria TEXT | --criteria-file FILE)', page)
            self.assertIn('--criteria-file FILE  从 UTF-8 文件读入', page)
        self.assertIn('--response-expectation-file FILE', self.guide.visit('post'))
        self.assertIn('--ruling-id RULING_ID', self.guide.visit('restrictions'))

    def test_async_advice_is_not_the_command_default(self):
        for topic in ('common', 'wait'):
            page = self.guide.visit(topic)
            self.assertIn('--timeout 180', page)
            self.assertIn('续等', page)
        self.assertEqual(self.guide.parse_args(['wait', '--room', '@A']).timeout, 30)
