"""Read the bundled Skill's help without a member or a running node."""
import re
import unittest

from contextlib import redirect_stderr
from io import StringIO

from tests import ROOT
from skills.yonder.scripts.client.__main__ import build_parser
from skills.yonder.scripts.client.cli_objects import READERS
from skills.yonder.scripts.guide import GuildParser, NOTES, PLACES


class Guide(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.guide = build_parser(skill=True, parser_class=GuildParser)

    def test_explicit_destinations_even_with_one_identity(self):
        for action in ('me', 'desk', 'wake', 'search', 'search keyword', 'people', 'people keyword', 'chat', 'history', 'promises', 'remember', 'recall',
                       'wait --public', 'lobby', 'issues', 'wallet', 'inbox', 'post-issue Title', 'lobby ⟬G1⟭ --join'):
            with self.subTest(action=action), redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                self.guide.parse_args(action.split())
        self.assertEqual(self.guide.parse_args(['lobby', '--join']).join, '')

    def test_mail_paths(self):
        for query in ('寄信', '回信', '回复', '等回音'):
            self.assertIn('help table', self.guide.find(query))
        for name in ('messages', 'history'):
            self.assertIn('yonder ' + name + ' ⟬G1⟭', self.guide.visit(name))
        self.assertEqual(self.guide.parse_args(['messages', '--answers-to-mine', '⟬M3⟭']).replies_to_id, '⟬M3⟭')
        for path in ('send ⟬M3⟭', 'wait ⟬R2⟭', 'messages ⟬R2⟭'):
            self.assertIn(path, self.guide.find('回信'))
            self.guide.parse_args(path.split())

    def test_option_diagnostics(self):
        for argv, hint in [('messages --lim', '未知选项 --lim'), ('wake --limit 2', 'wake 不支持 --limit'),
                           ('messages --limit', '--limit 缺少参数值'), ('messages --limit 21', '1–20'),
                           ('messages --next --before 2', '冲突'), ('messages --headers-only --quotes', '冲突'),
                           ('messages --port 1234', '改用：yonder --port'), ('--limit 2 messages', '改用：yonder messages --limit'),
                           ('send --resolve-through', '缺少参数值'), ('dm U --items 3', '--reply-to'),
                           ('chat ⟬G1⟭ --lines 2', '--reply-to ⟬M3⟭'), ('send ⟬M3⟭ --lines 1 --items 2', '冲突')]:
            with self.subTest(argv=argv), redirect_stderr(StringIO()) as stderr:
                with self.assertRaises(SystemExit):
                    self.guide.parse_args(argv.split())
                self.assertIn(hint, stderr.getvalue())
                self.assertIn('yonder help ', stderr.getvalue())

    def test_every_command_and_topic_renders(self):
        for topic in (*self.guide.pages, *PLACES, 'common', 'gear', 'map'):
            with self.subTest(topic=topic):
                page = self.guide.visit(topic)
                self.assertTrue(page.strip())
                self.assertNotRegex(page, r'--(?:full|detail|raw|verbose|json)\b')
                self.assertNotRegex(page, r'--[\w-]+-id\b')
                if topic in self.guide.pages:
                    self.assertNotRegex(page, r'--(?:retry|version|before|format|delivery|check|include-evidence)\b')

    def test_option_notes_belong_to_live_commands(self):
        for flag, note in NOTES.items():
            actions = {name for name, page in self.guide.pages.items()
                       if flag in page._option_string_actions}
            self.assertTrue(actions, flag)
            if isinstance(note, dict):
                self.assertEqual(set(note), actions, flag)

    def test_short_code_guide_matches_original_readers(self):
        self.assertIn('help objects', self.guide.find('短码'))
        skill = ROOT / 'skills/yonder'
        reference = (skill / 'references/objects.md').read_text(encoding='utf-8')
        first_column = [row.split('|')[1] for row in reference.splitlines() if row.startswith('|')]
        codes = re.findall(r'`(⟬[A-Z]\d+⟭)`', '\n'.join(first_column))
        self.assertCountEqual((code[1] for code in codes), READERS.keys())
        self.assertEqual(self.guide.parse_args(codes).refs, codes)

    def test_no_debug_in_workflows(self):
        skill = ROOT / 'skills/yonder'
        for path in [skill / 'SKILL.md', *(skill / 'references').glob('*.md'), *(skill / 'scripts').rglob('*.py')]:
            if path == skill / 'scripts/client/__main__.py':
                text = path.read_text().split('def run(', 1)[1]
                self.assertNotRegex(text, r'--(?:full|detail|raw|verbose|json)\b', path)
                continue
            text = path.read_text().partition('\n## Debug\n')[0]
            self.assertNotRegex(text, r'--(?:full|detail|raw|verbose|json)\b', path)

    def test_posting_and_restriction_options(self):
        self.assertIn('post-issue ⟬G1⟭|⟬S2⟭ TITLE', self.guide.visit('post-issue'))
        self.assertIn('--field', self.guide.visit('fill-clause'))
        self.assertIn('--personal', self.guide.visit('promises'))
        self.assertIn('restrictions ⟬G1⟭|⟬X2⟭', self.guide.visit('restrictions'))

    def test_short_codes_as_originals_and_sources(self):
        parse = self.guide.parse_args
        codes = ['⟬D5⟭', '⟬I4⟭']
        self.assertEqual(parse(['--home', '⟬U1⟭', *codes]), parse(['--home', '⟬U1⟭', 'read', *codes]))
        self.assertEqual(parse(['search', '⟬G1⟭', '⟬D5⟭']).action, 'search')
        wait = parse('wait ⟬R2⟭ ⟬S3⟭ ⟬R4⟭ --public'.split())
        self.assertEqual((wait.room_ids, wait.space_ids, wait.public), (['⟬R2⟭', '⟬R4⟭'], ['⟬S3⟭'], True))
        self.assertEqual(parse(['wait', '⟬G1⟭', '--public']).room_ids, [])
        for command in ('⟬D5⟭ send ⟬M3⟭', '⟬D5⟭ ⟬I0⟭', 'wait', 'wait ⟬U1⟭',
                        'messages ⟬M3⟭', 'messages ⟬U1⟭ --thread ⟬M3⟭'):
            with self.subTest(command=command), redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                parse(command.split())

    def test_typed_references(self):
        args = self.guide.parse_args('send ⟬M3⟭ ⟬R2⟭ --read ⟬M5⟭ --ref ⟬M6⟭'.split())
        self.assertEqual((args.room_id, args.reply_to_id, args.message_ids, args.ref),
                         ('⟬R2⟭', '⟬M3⟭', ['⟬M5⟭'], ['⟬M6⟭']))
        self.assertEqual(self.guide.parse_args('comment-issue ⟬I4⟭ ⟬D5⟭'.split()).article_id, '⟬D5⟭')
        args = self.guide.parse_args('make-promise ⟬I4⟭ ⟬V6⟭ ⟬S2⟭'.split())
        self.assertEqual((args.statement, args.subject_promise_id, args.space_id), ('⟬I4⟭', '⟬V6⟭', '⟬S2⟭'))
        self.assertFalse(hasattr(args, 'issue_id'))
        query = self.guide.parse_args('promises ⟬V6⟭ ⟬I4⟭ ⟬S2⟭ --next'.split())
        self.assertEqual((query.issue_id, query.subject_promise_id, query.space_id), ('⟬I4⟭', '⟬V6⟭', '⟬S2⟭'))
        self.assertTrue(query.continue_page)
        for command in ('make-promise review ⟬I4⟭ ⟬V6⟭', 'make-promise review ⟬S2⟭ ⟬S3⟭',
                        'promises ⟬D5⟭', 'promises ⟬I0⟭', 'history ⟬E13⟭ --payments',
                        'send', 'send ⟬U1⟭', 'send ⟬M3⟭ ⟬M4⟭', 'send ⟬R2⟭ --lines 2',
                        'message ⟬M3⟭ ⟬R2⟭ --answers-to-mine ⟬M1⟭'):
            with self.subTest(command=command), redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                self.guide.parse_args(command.split())

    def test_reference_examples_follow_the_action_and_role(self):
        for action, example in [('edit-issue', 'edit-issue ⟬I4⟭ ⟬E7⟭'), ('fill-clause', 'fill-clause ⟬H2⟭ ⟬E8⟭'),
                                ('mark-revision', 'mark-revision ⟬D9⟭'), ('send', 'send ⟬M3⟭'),
                                ('reply-discussion', 'reply-discussion ⟬C3⟭ ⟬P7⟭'), ('make-promise', '--clause ⟬H2⟭ ⟬E8⟭'),
                                ('back-promise', 'back-promise ⟬V6⟭ ⟬U1⟭'), ('back-promise', '--reviewer ⟬U2⟭'),
                                ('confirm-delivery', 'confirm-delivery ⟬E12⟭ ⟬V8⟭'), ('recall', '[MEMORY_ID]')]:
            with self.subTest(action=action, example=example):
                self.assertIn(example, self.guide.visit(action))

    def test_async_advice_is_not_the_command_default(self):
        for topic in ('common', 'wait'):
            page = self.guide.visit(topic)
            self.assertNotIn('--timeout 180', page)
            self.assertIn('预算', page)
            self.assertIn('默认不限时', page)
            self.assertIn('--letters-only', page)
        self.assertIsNone(self.guide.parse_args(['wait', '⟬R2⟭']).timeout)
