"""Read the bundled Skill's help without a member or a running node."""
import re
import shlex
import unittest

from contextlib import redirect_stderr
from io import StringIO

from tests import ROOT
from skills.yonder.scripts.client.__main__ import build_parser
from skills.yonder.scripts.client.reading import READERS
from skills.yonder.scripts.guide import GuildParser, NOTES, PLACES


class Guide(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.guide = build_parser(skill=True, parser_class=GuildParser)

    def test_explicit_destinations_even_with_one_identity(self):
        for action in ('me', 'desk', 'wake', 'list articles', 'list people --keyword hello', 'list history',
                       'list promises', 'wait --public', 'list issues', 'read wallet',
                       'list chats', 'publish issue Title', 'read ⟬G1⟭ --join', 'send ⟬G1⟭', 'ack ⟬R2⟭'):
            with self.subTest(action=action), redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                self.guide.parse_args(action.split())
        self.assertEqual(self.guide.parse_args(['join']).action, 'join')

    def test_mail_paths(self):
        for query in ('寄信', '回信', '回复', '等回音'):
            self.assertIn('help table', self.guide.find(query))
        for name in ('list messages', 'list history'):
            self.assertIn('yonder ' + name + ' ⟬G1⟭', self.guide.visit(name))
        self.assertEqual(self.guide.parse_args(['list', 'messages', '--after-incoming', '⟬M3⟭']).after_message_id, '⟬M3⟭')
        for path in ('send ⟬R2⟭', 'wait ⟬R2⟭', 'list messages ⟬R2⟭'):
            self.assertIn(path, self.guide.find('回信'))
            self.guide.parse_args(path.split())

    def test_mail_help_uses_the_mailbox_not_the_public_table(self):
        mailbox = self.guide.visit('list mail')
        example, = re.findall(r'^  yonder (.+)$', mailbox, re.M)
        self.assertTrue(self.guide.parse_args(shlex.split(example)).mailbox)
        self.assertNotIn('--after-incoming', mailbox)
        send = self.guide.visit('send')
        for target in ('⟬U1⟭', '⟬R2⟭', '⟬S2⟭', '⟬G1⟭ --public', '⟬G1⟭ --describe', '⟬O3⟭ --describe', 'me ⟬G1⟭'):
            self.assertIn('yonder send ' + target, send)
        self.assertEqual(send.count('--on-mail'), 1)
        self.assertNotIn('--ack', self.guide.visit('send me'))

    def test_address_help_needs_neither_a_member_nor_an_address_book(self):
        for ref in ('⟬W1⟭', '⟬C013⟭', '⟬Q01⟭', '⟬T2⟭', '⟬N3⟭'):
            self.assertIn('bin/habitat ' + ref, self.guide.visit(ref))
        for ref in ('⟬K7:作者⟭', '⟬Q8:原件⟭'):
            page = self.guide.visit(ref)
            self.assertIn('yonder ' + ref, page)
            self.assertIn('yonder help ' + ref.partition(':')[0] + '⟭', page)
        for name in ('show', 'find'):
            example = self.guide.pages[name].syntax().removeprefix('yonder ')
            self.assertIn(example, self.guide.visit('objects'))
            self.guide.parse_args(shlex.split(example))

    def test_option_diagnostics(self):
        for argv, hint in [('list messages --lim', '未知选项 --lim'), ('wake --limit 2', 'wake 不支持 --limit'),
                           ('list messages --limit', '--limit 缺少参数值'), ('list messages --limit 21', '1–20'),
                           ('list messages --next --before 2', '冲突'), ('list messages --headers-only --quotes', '未知选项'),
                           ('list messages --port 1234', '改用：yonder --port'), ('--limit 2 list messages', '改用：yonder list messages --limit'),
                           ('send --resolve-through', '缺少参数值'), ('send ⟬U2⟭ --items 3', '不支持'),
                           ('send ⟬G1⟭ --public --lines 2', '不支持'), ('send ⟬M3⟭', '目标短码')]:
            with self.subTest(argv=argv), redirect_stderr(StringIO()) as stderr:
                with self.assertRaises(SystemExit):
                    self.guide.parse_args(argv.split())
                self.assertIn(hint, stderr.getvalue())
                self.assertIn('yonder help ', stderr.getvalue())

    def test_every_command_and_topic_renders(self):
        for topic in (*self.guide.pages, *PLACES, 'common', 'gear', 'map'):
            with self.subTest(topic=topic):
                page = self.guide.pages[topic].format_help() if topic in self.guide.pages else self.guide.visit(topic)
                self.assertTrue(page.strip())
                self.assertNotRegex(page, r'--(?:full|detail|raw|verbose|json)\b')
                self.assertNotRegex(page, r'--[\w-]+-id\b')
                if topic in self.guide.pages:
                    self.assertNotRegex(page, r'--(?:retry|version|before|format|delivery|check|include-evidence)\b')

    def test_action_dispatch(self):
        for command, operation in {
            'send ⟬U1⟭': 'dm', 'send ⟬R2⟭': 'send', 'send ⟬G1⟭ --public': 'chat', 'send ⟬S1⟭': 'send-space',
            'send ⟬G1⟭ --describe': 'publish-profile', 'send ⟬O3⟭ --describe': 'publish-profile',
            'send ⟬G1⟭ --describe --public': None, 'send ⟬O3⟭': None, 'send ⟬U1⟭ --describe': None,
            'say ⟬U1⟭': 'say', 'ack ⟬M1⟭ ⟬M2⟭': 'read-chat', 'say ⟬M1⟭': None,
            'ack ⟬D9⟭ --revision': 'mark-revision', 'close round ⟬M3⟭': 'resolve-chat',
            'list polls ⟬G1⟭ --pending': 'my-polls', 'list polls ⟬S1⟭': 'space-polls',
            'list polls ⟬R2⟭': 'polls', 'list messages ⟬S1⟭': 'space-messages',
            'list messages ⟬R2⟭ --keyword --literal-text': None,
            'list watches ⟬G1⟭': 'article-watches', 'list discussions ⟬G1⟭': None,
            'send ⟬D2⟭': None, 'send ⟬I2⟭': None, 'send ⟬P1⟭': None, 'send ⟬M2⟭': None,
            'block ⟬U1⟭ --off': 'unblock', 'watch ⟬D2⟭ --off': 'unwatch-article',
            'watch ⟬D1⟭': 'watch-article', 'watch ⟬C1⟭': None,
            'send ⟬U1⟭ --live': None, 'send ⟬G1⟭ -- --public': None, 'send ⟬M3⟭ ⟬U1⟭': None,
            '-- chat ⟬G1⟭': None, '-- dm ⟬U1⟭': None, 'unread ⟬R1⟭': None, 'read-chat ⟬R1⟭ ⟬M3⟭': None,
            'create clause ⟬G1⟭ 新条款 {材料}': None, 'create-clause ⟬G1⟭ 新条款 {材料}': None,
            'read ⟬M3⟭ --ack': None, 'ack ⟬C1⟭ ⟬P2⟭': None, 'watch ⟬X2⟭': None,
        }.items():
            with self.subTest(command=command), redirect_stderr(StringIO()):
                if operation is None:
                    with self.assertRaises(SystemExit):
                        self.guide.parse_args(command.split())
                else:
                    args = self.guide.parse_args(command.split())
                    self.assertEqual(args.action, operation)
                    self.assertNotIn('selectors', vars(args))

    def test_help_follows_the_object_not_only_overloaded_verbs(self):
        for code, actions in {'⟬G9⟭': ('list mail', 'send me', 'list chats', 'list people', 'list articles', 'list issues'),
                              '⟬S9⟭': ('list issues', 'list messages', 'list drafts', 'wait'),
                              '⟬U9⟭': ('send', 'say', 'list messages', 'list records'),
                              '⟬R9⟭': ('wait', 'list messages', 'send'),
                              '⟬I9⟭': ('list promises',),
                              '⟬F9⟭': ('list drafts', 'list citations', 'list articles'),
                              '⟬D9⟭': ('list revisions', 'watch')}.items():
            page = self.guide.visit(code)
            for action in actions:
                command = f'{action} {code}'
                self.assertIn('  yonder ' + command, page.splitlines())
        self.assertIn('yonder wait ⟬G9⟭ --public', self.guide.visit('⟬G9⟭'))
        self.assertIn("sign '自己的声明' ⟬I9⟭", self.guide.visit('⟬I9⟭'))
        self.assertIn('create draft ⟬S2⟭ --from ⟬F9⟭', self.guide.visit('⟬F9⟭'))
        self.assertIn('close round ⟬M9⟭', self.guide.visit('⟬M9⟭'))
        self.assertIn('list mail ⟬G1⟭ --keyword ⟬D9⟭', self.guide.visit('⟬D9⟭'))
        for location in ('⟬D9:3⟭', '⟬M9:L3-8⟭', '⟬F9:7⟭'):
            page = self.guide.visit(location)
            self.assertIn(f'list mail ⟬G1⟭ --keyword {location}', page)
            if location[1] == 'F':
                self.assertNotIn('yonder mentions', page)
            else:
                self.assertIn(f'yonder mentions {location}', page)
                self.assertIn('yonder mentions ' + location.partition(':')[0] + '⟭', page)
        self.assertNotIn('confirm', self.guide.visit('⟬E9⟭'))
        self.assertNotIn('accept', self.guide.visit('⟬X9⟭'))
        self.assertIn('help table', self.guide.find('messages'))

    def test_object_paths_lead_to_real_commands_or_help(self):
        for kind in READERS.keys() - {'E', 'X'}:
            ref = f'⟬{kind}73⟭'
            page = self.guide.visit(ref)
            self.assertIn('  yonder ' + ref, page.splitlines())
            for example in re.findall(r'^  yonder (.+)$', page, re.M):
                with self.subTest(ref=ref, example=example):
                    if example.startswith('help '):
                        self.assertTrue(self.guide.visit(example.removeprefix('help ')))
                    else:
                        self.assertIn(ref, example)
                        self.guide.parse_args(shlex.split(example))
        letter = self.guide.visit('⟬M9⟭')
        self.assertIn('help send', letter)
        self.assertNotIn('send ⟬', letter)
        self.assertIn('list history --payments-with ⟬U9⟭', self.guide.visit('⟬U9⟭'))

    def test_help_for_a_passage_leads_back_to_its_original(self):
        for ref in ('⟬M73:L1-3⟭', '⟬M73:I2⟭', '⟬D73:4⟭', '⟬F73:2⟭'):
            self.assertIn(f'yonder help ⟬{ref[1]}73⟭', self.guide.visit(ref))
        for ref in ('⟬D73:I3⟭', '⟬M73:L5-2⟭'):
            with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                self.guide.visit(ref)

    def test_option_notes_belong_to_live_commands(self):
        for flag, note in NOTES.items():
            actions = {name for name, page in self.guide.pages.items()
                       if flag in page._option_string_actions}
            self.assertTrue(actions, flag)
            if isinstance(note, dict):
                self.assertEqual(set(note), actions, flag)

    def test_short_code_guide_matches_original_readers(self):
        self.assertIn('help objects', self.guide.find('短码'))
        self.assertIn('help objects', self.guide.find('跨公会'))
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
        self.assertIn('publish issue ⟬G1⟭|⟬S2⟭ TITLE', self.guide.visit('publish issue'))
        self.assertIn('--field', self.guide.visit('fill'))
        self.assertIn('--personal', self.guide.visit('list promises'))
        self.assertIn('restrictions ⟬G1⟭|⟬X2⟭', self.guide.visit('list restrictions'))
        self.assertIn('take object ⟬O3⟭ --from ⟬M7⟭', self.guide.visit('⟬M7⟭'))

    def test_short_codes_as_originals_and_sources(self):
        parse = self.guide.parse_args
        codes = ['⟬D5⟭', '⟬I4⟭']
        self.assertEqual(parse(['--home', '⟬U1⟭', *codes]), parse(['--home', '⟬U1⟭', 'read', *codes]))
        self.assertEqual(parse(['list', 'articles', '⟬G1⟭', '--keyword', '⟬D5⟭']).keyword, '⟬D5⟭')
        wait = parse('wait ⟬R2⟭ ⟬S3⟭ ⟬R4⟭ --public'.split())
        self.assertEqual((wait.room_ids, wait.space_ids, wait.public), (['⟬R2⟭', '⟬R4⟭'], ['⟬S3⟭'], True))
        self.assertEqual(parse(['wait', '⟬G1⟭', '--public']).room_ids, [])
        for command in ('⟬D5⟭ send ⟬M3⟭', '⟬D5⟭ ⟬I0⟭', 'wait', 'wait ⟬U1⟭',
                        '⟬D5:I3⟭', 'read ⟬M3:L5-2⟭', 'read ⟬F1:L2⟭ --text',
                        'list messages ⟬M3⟭', 'list messages ⟬U1⟭ --thread ⟬M3⟭'):
            with self.subTest(command=command), redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                parse(command.split())

    def test_typed_references(self):
        args = self.guide.parse_args('send ⟬R2⟭ --ack ⟬M5⟭'.split())
        self.assertEqual((args.room_id, args.message_ids), ('⟬R2⟭', ['⟬M5⟭']))
        args = self.guide.parse_args('sign ⟬I4⟭ ⟬V6⟭'.split())
        self.assertEqual((args.statement, args.subject_promise_id), ('⟬I4⟭', '⟬V6⟭'))
        self.assertFalse(hasattr(args, 'issue_id'))
        query = self.guide.parse_args('list promises ⟬V6⟭ ⟬I4⟭ --next'.split())
        self.assertEqual((query.issue_id, query.subject_promise_id), ('⟬I4⟭', '⟬V6⟭'))
        self.assertTrue(query.continue_page)
        for command in ('sign review ⟬I4⟭ ⟬V6⟭', 'sign review ⟬S2⟭ ⟬S3⟭',
                        'sign review ⟬S2⟭ ⟬I4⟭', 'list promises ⟬G1⟭ ⟬V6⟭', 'list drafts ⟬G1⟭ ⟬F3⟭',
                        'list drafts ⟬F3⟭ ⟬F4⟭', 'list citations ⟬G1⟭', 'close round ⟬R2⟭ --through ⟬M3⟭',
                        'list promises ⟬D5⟭', 'list promises ⟬I0⟭', 'list history ⟬E13⟭ --payments',
                        'send', 'send ⟬U1⟭ --public', 'send ⟬M3⟭ ⟬M4⟭', 'send ⟬R2⟭ --lines 2',
                        'read ⟬M3⟭ --room ⟬R2⟭ --answers-to-mine ⟬M1⟭'):
            with self.subTest(command=command), redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                self.guide.parse_args(command.split())

    def test_reference_examples_follow_the_action_and_role(self):
        for action, example in [('edit', 'edit ⟬H2⟭ [⟬E8⟭]'), ('fill', 'fill ⟬H2⟭ [⟬E8⟭]'),
                                ('ack', 'ack ⟬D9⟭ --revision'), ('send', 'send ⟬R2⟭'),
                                ('sign', '--clause ⟬H2⟭ ⟬E8⟭'),
                                ('back', 'back ⟬V6⟭ ⟬U1⟭'), ('back', '--reviewer ⟬U2⟭'),
                                ('confirm', 'confirm ⟬E12⟭ ⟬V8⟭')]:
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
