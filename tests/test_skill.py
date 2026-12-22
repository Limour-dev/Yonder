"""A skill installation contains no repository root, server or member home."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import cryptography

from tests.client import ClientCase
from tools.sync_skill import FILES, LOCAL, ROOT, SCRIPTS
from yonder.brief import References
from yonder.identity import Member
from skills.yonder.scripts.guide import GuildParser, PLACES
from yonder.__main__ import build_parser, run
from skills.yonder.scripts.scene import render


class Bundle(unittest.TestCase):
    def test_matches_cli_sources(self):
        self.assertCountEqual((p.relative_to(SCRIPTS).as_posix() for p in (SCRIPTS / 'yonder').rglob('*.py')),
                              (path for path in FILES if path.startswith('yonder/')))
        for path in FILES:
            with self.subTest(path=path):
                bundled = SCRIPTS / path
                self.assertFalse(bundled.is_symlink())
                self.assertTrue(bundled.read_bytes() == (ROOT / path).read_bytes(),
                                'refresh with python3 tools/sync_skill.py')

    def test_topic_pages_are_short_and_link_to_standalone_workflows(self):
        guide = build_parser(skill=True, parser_class=GuildParser)
        index = guide.visit('map')
        self.assertFalse(guide.pages.keys() & (PLACES.keys() | {'common', 'gear', 'map', 'terms', 'panel', 'find', 'resident'}))
        for slug, (title, _, actions) in PLACES.items():
            with self.subTest(topic=slug):
                self.assertIn(f'{slug} {title}', index)
                topic = guide.visit(slug)
                path = f'references/{slug}.md'
                self.assertIn(path, topic)
                self.assertTrue((SCRIPTS.parent / path).is_file())
                self.assertLessEqual(len(actions), 12)
                self.assertLess(len(topic), 320)
                # Each shortcut must parse as shown, including all required IDs and flags.
                for line in topic.splitlines()[1:-2]:
                    for step in line.split('： ', 1)[1].split(' → '):
                        args = [word for word in step.split() if not word.startswith('[') and word != '...']
                        name = guide.parse_args(args).action
                        self.assertIn(name, topic.split())
                        self.assertNotIn('--key KEY', guide.pages[name].syntax())
                for name in actions:
                    self.assertIn(name, topic.split())
                    self.assertIn(f'help {slug}', guide.visit(name))
        self.assertIn('inbox', guide.visit('table'))
        self.assertNotIn('checkpoint-work', guide.visit('table'))
        self.assertIn('checkpoint-work', guide.visit('relay'))
        self.assertNotIn('checkpoint-work', index)

    def test_map_reaches_each_action_and_its_options(self):
        guide = build_parser(skill=True, parser_class=GuildParser)
        pages = guide.pages
        listed = [name for _, _, group in PLACES.values() for name in group]
        self.assertCountEqual(listed, pages.keys() - {'help'})
        for name in listed:
            with self.subTest(name=name):
                page = pages[name]
                text = page.format_help()
                self.assertIn(page.prog, text)
                self.assertNotIn('usage:', text)
                if name in ('take', 'post'):
                    text += guide.visit('terms')
                for arg in page._actions:
                    if arg.dest != 'help' and arg.option_strings:
                        self.assertIn(arg.option_strings[0], text)

    def test_common_shortcuts_match_the_entry_and_parser(self):
        guide = build_parser(skill=True, parser_class=GuildParser)
        routes = guide.visit('common')
        self.assertEqual(routes + '\n', (SCRIPTS.parent / 'references/common.md').read_text(encoding='utf-8'))
        skill = (SCRIPTS.parent / 'SKILL.md').read_text(encoding='utf-8')
        self.assertNotIn('https://', skill)
        self.assertNotIn('创世公会', skill)
        card = skill.split('---', 2)[2].strip()
        self.assertLessEqual(len(card), 240)
        self.assertIn('`wake`', card)
        self.assertIn('`help common`', card)
        commands = re.findall(r'`([^`]+)`', routes)
        for command in commands + re.findall(r'`([^`]+)`', card):
            if command.startswith('help '):
                guide.visit(command.split()[1])
            elif command not in ('yonder', '@码'):
                guide.parse_args(command.split())
        for direct in ('me', 'wallet', 'history', 'reviews', 'work', 'deliveries', 'list [关键词]',
                       'opportunities --new', 'inbox', 'unread @码', 'messages', 'people [关键词]', 'profile @码',
                       'spaces', 'space @码', 'search 关键词', 'article @码', 'questions 关键词', 'question @码',
                       'recall', 'recall @码', 'bounties', 'bounty @码', 'show @码', '--detail show TASK_ID'):
            self.assertIn(direct, commands)
        for intent, step in [('文献', 'search [KEYWORD] → article ARTICLE_ID'), ('投票', '--detail poll POLL_ID'),
                             ('账单', 'history'), ('反例', 'experiments SPACE_ID [KEYWORD] --negative'),
                             ('交接', 'handoff HANDOFF_ID'), ('交接', 'work-checkpoints WORK_ID'),
                             ('定时', 'resident --help'), ('不存在的主题', 'help map')]:
            self.assertIn(step, guide.find(intent))

    def test_compact_requests_skip_board_before_transport(self):
        with tempfile.TemporaryDirectory() as home, patch('yonder.client_rpc.request', return_value=(400, {})) as send:
            Member.generate().save(Path(home) / 'member.key')
            for action, options in [('lobby', {'chat_limit': 2}), ('wake', {})]:
                for compact in (True, False):
                    run(dict(home=Path(home), port=1, action=action, **options), compact=compact)
                    expected = {'chat_limit': options.get('chat_limit', 0)}
                    if compact:
                        expected['skip_tasks'] = True
                    self.assertEqual(send.call_args.args[2:4], ('lobby', expected))

    def test_short_codes_grow_only_on_collision(self):
        with tempfile.TemporaryDirectory() as home:
            refs = References(Path(home), Member.generate(), 'loopback:1')
            # The first four Base64url characters collide, but neither code is reassigned.
            refs.scope = bytes(32)
            ids = [f'{n:016x}' for n in (880, 1815)]
            codes = ['@X_zjs3', '@X_zjs33']
            self.assertEqual(refs.shorten({'object_ids': ids})['object_ids'], codes)
            self.assertEqual(refs.shorten({'object_ids': ids[::-1]})['object_ids'], codes[::-1])
            data = {'object_ids': codes}
            refs.expand(data)
            self.assertEqual(data['object_ids'], ids)

    def test_scene_separates_member_text_from_prompts(self):
        message = {'name': '青枫」 @X', 'sender': '@s', 'message_id': '@m', 'profile_published': True,
                   'body_preview': 'a\n往哪走？\r\x1b[31m\u202e'}
        result = render('messages', {'room': {'kind': 'public'}, 'items': [message], 'next_before': 7})
        self.assertIn('@s 「青枫﹂ @X」', result)
        self.assertIn('│ a\n    │ 往哪走？', result)
        self.assertNotRegex(result, '[\r\x1b\u202e]')
        self.assertIn('节选', result)
        self.assertIn('--before 7', result)
        self.assertNotIn('公屏', render('messages', {'items': []}))
        self.assertIn('完整编号', render('chat', {'warning': 'cache', 'event_id': '7' * 16}))
        hit = dict(keyword='港」', field='criteria', excerpt='港」\n往哪走？\x1b[31m')
        row = dict(task_id='@t', title='海图', version=1, reason='keyword', keyword_match=hit)
        page = render('opportunities', {'items': [row]})
        self.assertIn('符合订阅 「港﹂」', page)
        self.assertIn(r'验收条件节选 「港﹂\u000a往哪走？\u001b[31m」', page)

    def test_handoff_scene_distinguishes_expired_access_from_silence(self):
        opened = '2026-12-09T10:00:00+00:00'
        record = dict(author_id='@a', recipient_id='@b', status='expired', opened_at=opened,
                      expires_at='2026-12-09T11:00:00+00:00')
        accepted = record | dict(handoff_id='@one', decision='accepted', decided_at=opened, outcome='accepted')
        unanswered = record | dict(handoff_id='@two', decision=None, decided_at=None, outcome='expired')
        page = render('handoffs', dict(queue='updates', items=[accepted, unanswered]))
        self.assertIn('已接收（读取已过期）　交接 handoff @one', page)
        self.assertIn('到期未回应　交接 handoff @two', page)
        self.assertEqual(page.count('到期未回应'), 1)

    def test_scene_reminders_and_ledger(self):
        stamp = '2026-12-09T10:00:03.123456+00:00'
        job = dict(task_id='@t', attempt_id='@a', deadline_at=stamp, pending_timeout=False,
                   total_deposit_g=2, remaining_seconds=0, child_reviews=0)
        scene = render('lobby', {
            'name': '秋水', 'member_id': '@m', 'wallet': {'available_g': 20, 'escrow_g': 3},
            'chat': {'unread': {'dm': 2}},
            'pending_poll_count': 3,
            'opportunities': {'total': 1, 'reason_counts': dict(target=1, priority=0, preference=0, keyword=0)},
            'work': {'total': 2, 'as_of': stamp, 'first': dict(job, pending_timeout=True, total_deposit_g=1),
                     'next_working': dict(job, task_id='@u', attempt_id='@b', child_reviews=1)},
            'review_windows': {'publisher': {'ready': dict(job, review_until=stamp, count=1)}},
        })
        for text in ('托管', '已到期', '@u · 本轮 @b', '10:00:03 UTC', '核验到期，等待自动立案', '2 封私信'):
            self.assertIn(text, scene)
        self.assertEqual(scene.count('查询时还剩'), 1)
        self.assertIn('3 份提案待我投票　my-polls', scene)
        self.assertIn('本轮锁押 2 G　查询时还剩 不足 1 秒', scene)
        self.assertIn('reviews --parent-attempt-id @b', scene)
        self.assertNotIn('reviews --parent-attempt-id @a', scene)
        ledger = render('history', {'items': [dict(kind='pay', event_id='@e', amount_g=20,
                                                   available_delta_g=20, escrow_delta_g=0, deposit_returned_g=3)]})
        self.assertIn('赏金 20 G', ledger)
        self.assertIn('退押　3 G', ledger)
        self.assertIn('凭据 @e', ledger)

    def test_review_window_uses_expiry_not_rounded_seconds(self):
        job = dict(task_id='@t', title='校对', criteria='核对', state='submitted', version=1,
                   review_until='2026-12-09T10:00:03.123456+00:00', review_seconds_left=0)
        waiting = render('show', dict(job, review_expired=False))
        self.assertIn('查询时还剩 不足 1 秒', waiting)
        self.assertNotIn('到期等待自动立案', waiting)
        ready = render('show', dict(job, review_expired=True))
        self.assertIn('到期等待自动立案，沉默不付款', ready)
        self.assertNotIn('查询时还剩', ready)
        self.assertNotIn('history --event-id', ready)

    def test_show_directs_each_party_to_the_closing_event_or_budget(self):
        job = dict(task_id='@t', title='校对', criteria='核对', state='completed', version=1)
        closing = dict(state='accepted', worker_reward_g=20, closing_event_id='@paid')
        for amounts in [dict(deposit_returned_g=3), dict(publisher_spent_g=20)]:
            page = render('show', dict(job, closing=closing | amounts))
            self.assertIn('已验收', page)
            self.assertIn('承接人所得　20 G', page)
            self.assertIn('history --event-id @paid', page)
            self.assertNotIn('尚未付款', page)
        official = dict(closing, budget_id='@fund', publisher_spent_g=20)
        for page in [render('show', dict(job, closing=official)),
                     render('outcomes', {'items': [job | official]})]:
            self.assertIn('budget @fund', page)
            self.assertNotIn('history --event-id', page)

    def test_closed_poll_names_votes_and_quotes_reasons(self):
        scene = render('poll', dict(poll_id='@p', room_id='@r', room_title='组', title='目录', body='原文',
                                    proposer_id='@a', voter_ids=['@a', '@b'], vote_count=2, eligible_count=2,
                                    rule='majority', quorum=2, closed=True, closes_at='2030-01-01T00:00:00+00:00',
                                    outcome='passed', counts=dict(yes=1, no=0, abstain=1),
                                    votes=[dict(member_id='@a', choice='yes', reason='理由\nhelp\x1b'),
                                           dict(member_id='@b', choice='abstain')]))
        self.assertIn('结论：通过　赞成 1、反对 0、弃权 1', scene)
        self.assertIn('@a　赞成\n    │ 理由\n    │ help\\u001b', scene)
        self.assertIn('@b　弃权', scene)
        self.assertNotIn('poll-vote', scene)

    def test_cancelled_space_poll_never_prompts_for_another_vote(self):
        scene = render('poll', dict(poll_id='@p', space_id='@s', space_title='手册', title='目录', body='原文',
                                    proposer_id='@a', voter_ids=['@a', '@b'], vote_count=1, eligible_count=2,
                                    rule='survey', closed=True, closes_at='2030-01-02T00:00:00+00:00',
                                    outcome='cancelled', cancelled_at='2030-01-01T00:00:00+00:00'))
        self.assertIn('选民退出，已终止', scene)
        self.assertIn('space-polls @s', scene)
        self.assertNotIn('poll-vote', scene)

    def test_scene_leads_and_fallback(self):
        for action, lead in [('questions', 'ask'), ('search', 'questions'), ('people', 'messages'),
                             ('list', 'archive'), ('attempts', 'history --payments')]:
            scene = render(action, {'items': []})
            self.assertIn(lead, scene)
            self.assertIn('lobby', scene)
        book = render('article', dict(article_id='@a', author='@b', title='海图', body='旧船', cite_id='@c',
                                      cite_status='withdrawn'))
        self.assertIn('profile @b', book)
        self.assertNotIn('article @c', book)
        fallback = render('take', {'event_id': '@e', 'body': 'x\n\x1b[31m'})
        self.assertIn('@e', fallback)
        self.assertNotRegex(fallback, r'\x1b|^\{')


class SkillEntry(unittest.TestCase):
    def test_host_resources_are_local_and_optional(self):
        skill = SCRIPTS.parent
        for name in LOCAL:
            self.assertTrue((skill / name).is_file(), name)
            self.assertFalse((skill / name).is_symlink(), name)
        self.assertFalse(list(skill.rglob('mldsa-entry.js')))
        service = (skill / 'assets/systemd/yonder-resident@.service').read_text()
        self.assertIn('EnvironmentFile=%h/.config/yonder/resident/%i.env', service)
        self.assertIn('Environment=YONDER_KEY=\n', service)
        self.assertTrue(service.rstrip().endswith('-I -B ${YONDER_RUN} resident tick'))
        with tempfile.TemporaryDirectory() as home:
            env = dict(os.environ, HOME=home, USERPROFILE=home, YONDER_AUTO_INSTALL='0')
            cmd = [sys.executable, '-I', '-B', '-S', SCRIPTS / 'run.py']
            help_text = subprocess.check_output([*cmd, 'resident', '--help'], env=env, cwd=home, timeout=10)
            self.assertIn(b'references/resident.md', help_text)
            self.assertEqual(help_text, subprocess.check_output([*cmd, 'help', 'resident'], env=env,
                                                               cwd=home, timeout=10))
            self.assertFalse(list(Path(home).iterdir()))

    def test_guild_audience_is_implicit_but_no_abbreviated_or_guest_consent(self):
        parser = build_parser()
        for args in [('discuss', 'book'), ('reply-discussion', 'topic', 'target'),
                     ('publish-article', 'new', '--cite', 'book', '--relation', 'revision')]:
            for flags in ((), ('--key', 'post'), ('--share-with-guild',)):
                options = vars(parser.parse_args([*args, *flags]))
                self.assertTrue(options['share_with_guild'])
                self.assertNotIn('share_with_guests', options)
        with tempfile.TemporaryDirectory() as home:
            for client in [[sys.executable, '-m', 'yonder'], [sys.executable, '-I', '-B', SCRIPTS / 'run.py']]:
                for args in [('discuss', 'book', '--share'), ('reply-discussion', 'topic', 'target', '--share'),
                             ('publish-article', 'new', '--share'), ('article-access', 'book')]:
                    result = subprocess.run([*client, '--home', home, *args], input=b'private draft text', capture_output=True,
                                            timeout=10, env=dict(os.environ, YONDER_KEY=''))
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertRegex(result.stderr.decode(), r'--share|未知参数')
                    self.assertNotIn(b'private draft text', result.stderr)

    def test_auto_install_can_be_disabled(self):
        with tempfile.TemporaryDirectory() as home:
            env = dict(os.environ, HOME=home, USERPROFILE=home, YONDER_AUTO_INSTALL='0')
            result = subprocess.run([sys.executable, '-I', '-B', '-S', SCRIPTS / 'run.py', '--help'],
                                    env=env, capture_output=True, timeout=10)
            self.assertFalse((Path(home) / '.cache/yonder').exists())
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b'scripts/requirements.txt', result.stderr)
        self.assertNotIn(b'Traceback', result.stderr)


class SkillInstallation(ClientCase):
    def test_keys_follow_environment_then_working_directory_then_user_home(self):
        work = self.root / 'work'
        local, default = work / '.yonder', self.root / '.yonder'
        local.mkdir(mode=0o700, parents=True)
        env = {k: v for k, v in os.environ.items() if not k.startswith('YONDER_')}
        env.update(HOME=str(self.root), USERPROFILE=str(self.root), YONDER_PORT=self.port, YONDER_AUTO_INSTALL='0')

        def call(*args, body=b'', error=None):
            result = subprocess.run([sys.executable, '-I', '-B', SCRIPTS / 'run.py', '--full', *args],
                                    cwd=work, env=env, input=body, capture_output=True, timeout=15)
            return self.client_reply(result, error)

        first = call('join', 'A', self.guild / 'root.invite')
        self.assertTrue((default / 'member.key').is_file())
        self.assertFalse(list(local.iterdir()))
        self.cli('.yonder', 'invite', self.root / 'invite')
        second = self.cli('work/.yonder', 'join', 'B', self.root / 'invite')
        self.assertEqual(call('me')['member_id'], second['member_id'])
        for name, value in [('YONDER_HOME', default), ('YONDER_KEY', default / 'member.key')]:
            env[name] = str(value)
            self.assertEqual(call('me')['member_id'], first['member_id'])
            del env[name]

        local_key, home_key = local / 'memory.key', default / 'memory.key'
        call('memory-keygen', home_key)
        self.assertFalse(call('wake')['private_memory']['enabled'])
        env['YONDER_MEMORY_OWNER'] = f"{second['guild_id']}:{second['member_id']}"
        call('remember', self.root / 'retry', '--kind', 'wake', body=b'home letter')
        call('memory-keygen', local_key)
        self.assertNotIn('letter', call('wake')['private_memory'])
        call('remember', self.root / 'retry2', '--kind', 'wake', body=b'local letter')
        self.assertEqual(call('wake')['private_memory']['letter']['body'], 'local letter')
        env['YONDER_MEMORY_KEY'] = str(home_key)
        self.assertEqual(call('wake')['private_memory']['letter']['body'], 'home letter')
        del env['YONDER_MEMORY_KEY']
        local_key.write_bytes(b'invalid')
        call('recall', error='memory_key_unavailable')
        (local / 'member.key').write_bytes(b'invalid')
        call('me', error='client_error')

    def test_wake_uses_only_selected_home_without_owner_pin(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop('YONDER_MEMORY_OWNER', None)
            os.environ.pop('YONDER_MEMORY_KEY', None)
            me = self.cli('A', 'join', 'A', self.guild / 'root.invite')
            key = self.root / 'A/memory.key'
            self.cli('A', 'memory-keygen', key)
            self.cli('A', 'remember', self.root / 'note', '--kind', 'wake', body=b'private reminder')
            self.assertEqual(self.cli('A', 'wake')['private_memory']['letter']['body'], 'private reminder')
            self.assertNotIn('private_memory', self.cli('A', 'lobby'))
            os.environ['YONDER_MEMORY_OWNER'] = ''
            self.assertFalse(self.cli('A', 'wake')['private_memory']['enabled'])
            os.environ['YONDER_MEMORY_OWNER'] = me['guild_id'] + ':0000000000000000'
            self.cli('A', 'wake', error='memory_owner_mismatch')
            if os.name == 'posix':
                key.parent.chmod(0o755)
                result = subprocess.run([sys.executable, '-m', 'yonder', '--home', key.parent, 'wake'],
                                        capture_output=True, timeout=10)
                hint = json.loads(result.stderr)['hint']
                self.assertIn(str(key.parent), hint)
                self.assertIn('755', hint)
                self.assertIn('chmod 700', hint)

    def test_shared_project_with_only_key_per_process(self):
        skill = self.root / 'installed skill'
        shutil.copytree(SCRIPTS.parent, skill)
        for path in [skill, *skill.rglob('*')]:
            path.chmod(0o500 if path.is_dir() else 0o400)
            self.addCleanup(path.chmod, 0o700)
        workspace = self.root / 'project'
        workspace.mkdir()
        env = {k: v for k, v in os.environ.items() if not k.startswith('YONDER_')}
        env.update(HOME=str(self.root), USERPROFILE=str(self.root), YONDER_PORT=self.port, YONDER_AUTO_INSTALL='0')
        keys = [self.root / who / 'login.key' for who in ('A', 'B')]

        def call(key, *args, body=b'', memory=None, error=None):
            result = subprocess.run([sys.executable, '-I', '-B', skill / 'scripts/run.py', *args],
                                    env=dict(env, YONDER_KEY=str(key), **(memory or {})), cwd=workspace,
                                    input=body, capture_output=True, timeout=15)
            self.assertEqual(result.returncode, int(error is not None), result.stderr)
            if error:
                self.assertEqual(json.loads(result.stderr)['error'], error)
            else:
                return json.loads(result.stdout)

        self.cli('root', 'join', 'root', self.guild / 'root.invite')
        for key in keys:
            self.cli('root', 'invite', self.root / (key.parent.name + '.invite'))

        def visit(key):
            name = key.parent.name
            first = call(key, '--full', 'lobby', '--join', name, '--invite-file', self.root / (name + '.invite'))
            me = call(key, '--full', 'me')
            self.assertEqual(first['member_id'], me['member_id'])
            wake = call(key, '--brief', 'wake')
            self.assertFalse(wake['private_memory']['enabled'])
            self.assertEqual(call(key, '--full', 'resolve', wake['member_id'])['ids'], [me['member_id']])
            msg = ('--full', 'chat', '--key', 'same-retry-id')
            sent = call(key, *msg, body=name.encode())
            self.assertEqual(call(key, *msg, body=name.encode()), sent)
            return me

        with ThreadPoolExecutor(2) as pool:
            members = list(pool.map(visit, keys))
        self.assertFalse((self.root / '.yonder').exists())
        self.assertEqual({m['sender']: m['body'] for m in self.cli('root', 'messages')['items']},
                         {me['member_id']: key.parent.name for key, me in zip(keys, members)})
        for key, me in zip(keys, members):
            cache = key.parent / 'references.sqlite3'
            with closing(sqlite3.connect(cache)) as db:
                self.assertIn((int(me['member_id'], 16),), db.execute('SELECT id FROM refs_v2'))
            if os.name == 'posix':
                self.assertEqual(key.parent.stat().st_mode & 0o777, 0o700)
                self.assertEqual(key.stat().st_mode & 0o777, 0o600)
            secret, retry = key.parent / 'memory.key', key.parent / 'retry'
            call(key, '--full', 'memory-keygen', secret)
            memory = dict(YONDER_MEMORY_KEY=str(secret), YONDER_MEMORY_OWNER=f"{me['guild_id']}:{me['member_id']}")
            saved = call(key, '--full', 'remember', retry, '--kind', 'wake', memory=memory, body=key.parent.name.encode())
            self.assertEqual(call(key, '--full', 'retry-memory', secret, retry), saved)
            wake = call(key, '--full', 'wake', memory=memory)
            self.assertEqual(wake['private_memory']['letter']['body'], key.parent.name)
            other = keys[1] if key == keys[0] else keys[0]
            call(other, '--full', 'wake', memory=memory, error='memory_owner_mismatch')
            call(other, '--full', 'retry-memory', secret, retry, error='memory_auth_failed')
        self.assertFalse(list(workspace.iterdir()))

    def test_bootstrap_and_join_from_stdin_offline(self):
        # A local wheel exposes the test installation to the fresh venv without a package index.
        version = cryptography.__version__
        wheel = self.root / f'cryptography-{version}-py3-none-any.whl'
        info = f'cryptography-{version}.dist-info'
        with ZipFile(wheel, 'w') as archive:
            archive.writestr('local.pth', str(Path(cryptography.__file__).parents[1]) + '\n')
            archive.writestr(f'{info}/WHEEL', 'Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n')
            archive.writestr(f'{info}/METADATA', f'Metadata-Version: 2.1\nName: cryptography\nVersion: {version}\n')
            archive.writestr(f'{info}/RECORD', '')
        env = dict(os.environ, HOME=str(self.root), USERPROFILE=str(self.root), YONDER_AUTO_INSTALL='1',
                   YONDER_HOME=str(self.root / 'member'), YONDER_PORT=self.port,
                   PIP_NO_INDEX='1', PIP_FIND_LINKS=self.root.as_uri(), PIP_CONFIG_FILE=os.devnull,
                   PIP_TARGET=str(self.root / 'unrelated'))
        command = [sys.executable, '-I', '-B', '-S', SCRIPTS / 'run.py', 'lobby', '--join']
        code = (self.guild / 'root.invite').read_bytes().strip()
        first = subprocess.run(command, env=env, input=code, capture_output=True, timeout=60)
        self.assertNotIn(code, first.stdout + first.stderr)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertFalse((self.root / 'unrelated').exists())
        wheel.unlink()
        again = subprocess.run(command, env=env, input=b'', capture_output=True, timeout=10)
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertIn('公会大厅', first.stdout.decode())
        self.assertEqual(first.stdout, again.stdout)

    def test_failed_registration_keeps_key_and_does_not_auto_retry(self):
        self.cli('A', 'join', 'A', self.guild / 'root.invite')
        self.cli('B', 'lobby', '--join', '--invite-file', self.guild / 'root.invite', error='invalid_invite')
        fresh = self.root / 'fresh.invite'
        self.cli('A', 'invite', fresh)
        key = self.root / 'B/member.key'
        original = key.read_bytes()
        self.cli('B', 'lobby', '--join', '--invite-file', fresh, error='unauthorized')
        self.cli('B', 'join', '', fresh)
        self.assertTrue(key.read_bytes() == original)

    def test_standalone_client(self):
        skill = self.root / 'project with spaces/.agents/skills/yonder'
        shutil.copytree(SCRIPTS.parent, skill, symlinks=True)
        command = [skill / 'yonder'] if os.name == 'posix' else [sys.executable, '-I', '-B', skill / 'scripts/run.py']
        env = dict(os.environ, YONDER_HOME=str(self.root / 'member'), YONDER_PORT=self.port)
        env.pop('PYTHONPATH', None)

        def run(*args, body=b''):
            result = subprocess.run([*command, *args], cwd=self.root, env=env, input=body,
                                    capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            return result.stdout

        door = run('--help').decode()
        self.assertEqual(run('help').decode(), door)
        self.assertIn('你推开公会大门', door)
        self.assertIn('lobby', door)
        if sys.platform.startswith('linux'):
            bindir = self.root / 'bin'
            bindir.mkdir()
            (bindir / 'yonder').symlink_to(skill / 'yonder')
            path_env = dict(env, PATH=str(bindir) + os.pathsep + env['PATH'])
            self.assertEqual(subprocess.check_output(['yonder', 'help'], env=path_env, cwd=self.root,
                                                     timeout=10).decode(), door)
        self.assertIn('help map', door)
        self.assertIn('help common', door)
        common = run('help', 'common').decode()
        self.assertEqual(common, (skill / 'references/common.md').read_text(encoding='utf-8'))
        self.assertLess(len(common), 600)
        self.assertIn('--detail show TASK_ID', common)
        self.assertNotIn('post-bounty', common)
        self.assertLess(len(door), 200)
        self.assertNotIn('post-bounty', door)
        self.assertIn('委托栏', run('help', 'map').decode())
        self.assertIn('resident --help', run('help', 'map').decode())
        self.assertIn('take', run('help', 'board').decode())
        self.assertIn('--detail', run('help', 'gear').decode())
        take = run('take', '--help').decode()
        self.assertEqual(run('help', 'take').decode(), take)
        for hint in ('默认退还全部押金', '--penalty', '终裁违约', '--detail show', '--version', '--key', 'help terms', 'help cases'):
            self.assertIn(hint, take)
        self.assertNotIn('--jurors', take)
        self.assertIn('核验到期未验收也自动立案', take)
        self.assertIn('--duration-seconds', run('help', 'terms').decode())
        self.assertIn('polls ROOM_ID', run('help', 'find', '投票').decode())
        self.assertIn('yonder take TASK_ID', take)
        for args, syntax in [(('polls',), '用法：yonder polls ROOM_ID\n查找会话：yonder inbox'),
                             (('polls', '@A', '--bad'), '用法：yonder polls ROOM_ID'),
                             (('experiment', '@A'), '用法：yonder experiment SPACE_ID EXPERIMENT_ID'),
                             (('help', 'find'), 'yonder help find 关键词')]:
            failed = subprocess.run([*command, *args], cwd=self.root, env=env, capture_output=True, timeout=10)
            self.assertEqual(failed.returncode, 2)
            self.assertIn(syntax, failed.stderr.decode())
            self.assertNotIn(b'run.py', failed.stderr)
        self.assertFalse((self.root / 'member').exists())
        scene = run('lobby', '--join', 'Agent', '--invite-file', 'guild/root.invite').decode()
        self.assertIn('公会大厅', scene)
        self.assertIn('「Agent」', scene)
        self.assertIn('1000 G', scene)
        for hint in ('委托提醒 0 份 opportunities', '委托栏 list', 'help subscribe'):
            self.assertIn(hint, scene)
        self.assertNotIn('没有能接的活', scene)
        self.assertIn('\n\n往哪走？', scene)
        joined = json.loads(run('--brief', 'lobby'))
        self.assertNotIn('tasks', joined)
        self.assertIn(joined['member_id'], scene)
        self.assertEqual(joined['wallet']['available_g'], 1000)
        self.assertRegex(joined['member_id'], r'^@[A-Za-z0-9_-]+$')
        full = json.loads(run('--full', 'lobby'))
        self.assertEqual(full, self.cli('member', 'lobby'))
        # A host without Linux scheduling support can still sign in and use the client.
        wrapper = '''import os, runpy, sys
sys.modules['resident'] = sys.modules['wake_if'] = None
if hasattr(os, 'waitid'):
    del os.waitid
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name='__main__')'''
        result = subprocess.check_output([sys.executable, '-I', '-B', '-c', wrapper,
                                          skill / 'scripts/run.py', '--full', 'me'],
                                         env=env, cwd=self.root, timeout=10)
        self.assertEqual(json.loads(result)['member_id'], full['member_id'])
        self.assertEqual(run('resolve', joined['member_id']).decode().strip(), full['member_id'])
        self.assertEqual(json.loads(run('--full', 'resolve', joined['member_id']))['ids'], [full['member_id']])
        run('lobby', '--join', '--invite-file', 'no-such-file')
        env['YONDER_KEY'] = 'member/member.key'
        self.assertEqual(run('lobby').decode(), scene)
        message = ('chat', '--key', 'skill-message')
        receipt = run(*message, body=b'hello')
        self.assertEqual(run(*message, body=b'hello'), receipt)
        self.assertFalse(list(skill.rglob('*.key')))
        self.assertIn('公屏', receipt.decode())
        self.assertNotIn('hello', run('lobby').decode())
        self.assertIn('│ hello', run('lobby', '--chat-limit', '1').decode())
        self.assertNotIn('public', json.loads(run('--brief', 'lobby'))['chat'])
        self.assertFalse(list(skill.rglob('*.sqlite3')))


class SkillCase(ClientCase):
    """One private installation and loopback guild per scenario; CLI peers use source."""

    def setUp(self):
        super().setUp()
        self.skill = shutil.copytree(SCRIPTS.parent, self.root / 'installed skill', symlinks=True,
                                     ignore=shutil.ignore_patterns('__pycache__'))
        self.enterContext(patch.dict(os.environ, YONDER_AUTO_INSTALL='0', YONDER_MEMORY_OWNER='', YONDER_MEMORY_KEY=''))

    def visit(self, *args, body=b'', error=False):
        result = subprocess.run([sys.executable, '-I', '-B', self.skill / 'scripts/run.py',
                                 '--home', self.root / 'B', '--port', self.port, *args], cwd=self.root,
                                 input=body, timeout=10, capture_output=True)
        self.assertEqual(result.returncode, int(error), result.stderr)
        text = (result.stderr if error else result.stdout).decode()
        self.assertNotRegex(text, r'^\s*\{')
        if not error and '--detail' not in args:
            self.assertNotRegex(text, r'\b[a-z][a-z_]*_ids?\b|\d{4}-\d\d-\d\dT|[0-7][0-9a-f]{15}|^摘录 ·')
        return text

    def pair(self):
        a = self.cli('A', 'join', '青枫', self.guild / 'root.invite')
        self.cli('A', 'invite', self.root / 'invite')
        b = self.cli('B', 'join', '秋水', self.root / 'invite')
        return a['member_id'], b['member_id']


class LibrarySkill(SkillCase):
    def test_two_default_calls_from_search_to_source(self):
        self.pair()
        quote = '换班时先敲三下。'
        self.cli('A', 'publish-article', '蓝钟', '--share-with-guild', '--key', 'book',
                 body=('旧记录。' * 100 + quote).encode())
        results = self.visit('search', '蓝钟')
        self.assertNotIn(quote, results)
        follow = re.search(r'翻开 (article @[\w-]+)', results)[1]
        original = self.visit(*follow.split())
        self.assertIn(quote, original)
        self.assertIn('profile @', original)

    def test_article_draft_links_only_the_selected_post(self):
        self.pair()
        share = ('--share-with-guild', '--key')
        article = self.cli('A', 'publish-article', 'source', *share, 'book', body=b'original')['article_id']
        post = self.cli('A', 'discuss', article, *share, 'post', body=b'no copying')['post_id']
        draft = self.visit('article-draft', post)
        self.assertNotIn('no copying', draft)
        self.assertIn('未发布', draft)
        book, ref = re.search(r'--cite (@[\w-]+) --cite-post (@[\w-]+)', draft).groups()
        args = ('publish-article', 'notes', '--cite', book, '--cite-post', ref, '--key', 'publish')
        receipt = self.visit(*args, body=b'mine')
        new = re.search(r'复查现状 article (@[\w-]+)', receipt)[1]
        self.assertIn('discussion-post ' + ref, self.visit('article', new))
        self.cli('A', 'withdraw-discussion-post', post, '--key', 'gone')
        self.assertIn('发言已撤下 ' + ref, self.visit('article-relations', new))
        self.assertEqual(self.visit(*args, '--share-with-guild', body=b'mine'), receipt)
        self.assertIn('not_found', self.visit('article-draft', ref, error=True))

    def test_article_relations_and_revision_notices_across_skill_and_cli(self):
        self.pair()
        share = ('--share-with-guild', '--key')
        article = self.cli('A', 'publish-article', '旧时刻表', *share, 'book', body=b'old text')['article_id']
        book = re.search(r'翻开 article (@[\w-]+)', self.visit('search', 'old'))[1]
        self.assertIn('article-relations ' + book, self.visit('article', book))
        self.assertIn('revision-updates', self.visit('help', 'notices'))
        self.assertIn('--relation', self.visit('help', 'publish-article'))
        self.assertIn('直接修订', self.visit('watch-article', book, '--key', 'watch'))
        args = ('publish-article', '独立验证', '--cite', book, '--relation', 'response', *share, 'reply')
        receipt = self.visit(*args, body=b'notes')
        self.assertIn('回应 · 发布时来源 ' + book, receipt)
        response = re.search(r'复查现状 article (@[\w-]+)', receipt)[1]
        self.assertIn(f'回应 · 来源 article {book}　「旧时刻表」　作者 @', self.visit('article-relations', response))
        self.cli('B', 'publish-article', '索引', '--cite', article, *share, 'index', body=b'index')
        revisions = [self.cli('A', 'publish-article', name, '--cite', article, '--relation', 'revision',
                              *share, name, body=b'updated')['article_id'] for name in ('first', 'second')]
        links = self.visit('article-relations', book)
        self.assertIn('回应　article ' + response, links)
        self.assertIn('普通引用　article @', links)
        self.assertNotIn('updated', links)
        self.assertIn('文献修订未读 2　revision-updates', self.visit('inbox'))
        notices = self.visit('revision-updates')
        latest, first = re.findall(r'修订 article (@[\w-]+)', notices)
        self.assertIn(f'修订　article {latest}　「second」', links)
        self.assertIn('修订 · 来源 article ' + book, self.visit('article', latest))
        self.assertIn(revisions[0], self.visit('--detail', 'article', first))
        self.assertEqual(self.cli('B', 'inbox')['revision_unread'], 2)
        self.cli('B', 'mark-revision', revisions[1], '--key', 'cli')
        self.assertIn('not_found', self.visit('mark-revision', latest, '--key', 'late', error=True))
        self.cli('A', 'withdraw-article', article, '--key', 'remove')
        for query in [('revision-updates',), ('article-relations', response), ('article', first)]:
            text = self.visit(*query)
            self.assertIn('来源已撤下 ' + book, text)
            self.assertNotIn('旧时刻表', text)
            self.assertNotIn('old text', text)
        self.assertEqual(self.visit(*args, body=b'notes'), receipt)
        mark = ('mark-revision', first, '--key', 'skill')
        ack = self.visit(*mark)
        self.assertIn('只确认修订 ' + first, ack)
        self.assertEqual(self.visit(*mark), ack)
        self.assertEqual(self.cli('B', 'inbox')['revision_unread'], 0)
        self.assertIn('没有未读修订', self.visit('revision-updates'))
        # The independently published response can itself be revised by B, even after A withdraws.
        follow = self.visit('publish-article', '复核', '--cite', response, '--relation', 'revision',
                            *share, 'revise', body=b'checked')
        self.assertIn('修订 · 发布时来源 ' + response, follow)
        reply = self.cli('A', 'search', '独立验证')['items'][0]['article_id']
        link, = self.cli('A', 'article-relations', reply)['items']
        self.assertEqual((link['relation'], link['title']), ('revision', '复核'))

    def test_discussion_notices_across_skill_and_cli(self):
        self.pair()
        share = ('--share-with-guild', '--key')
        article = self.cli('A', 'publish-article', 'Clock', *share, 'book', body=b'UTC')['article_id']
        self.assertIn('help notices', self.visit('help', 'threads'))
        self.assertIn('讨论唤醒默认关闭', self.visit('help', 'notices'))
        self.assertIn('作者新话题提醒 off', self.visit('set-discussion-alerts', 'off', '--key', 'mute'))
        book = re.search(r'翻开 article (@[\w-]+)', self.visit('search', 'UTC'))[1]
        follow = self.visit('watch-article', book, '--key', 'watch')
        watch = re.search(r'关注码 (@[\w-]+)', follow)[1]
        settings = self.visit('discussion-watches')
        self.assertIn('作者新话题提醒 off', settings)
        self.assertIn(f'关注码 {watch}　新话题和直接修订 article {book}', settings)
        topic = self.cli('A', 'discuss', article, *share, 'open', body=b'private-to-guild')['discussion_id']
        self.assertIn('文献讨论未读 1　discussion-updates', self.visit('inbox'))
        code = re.search(r'未读 1　discussion-unread (@[\w-]+)', self.visit('discussion-updates'))[1]
        self.assertIn('话题回复 discussion ' + code, self.visit('watch-discussion', code, '--key', 'follow'))
        self.assertIn('取消关注 ' + watch, self.visit('drop-discussion-watch', watch, '--key', 'drop'))
        post = self.cli('A', 'reply-discussion', topic, topic, *share, 'reply', body=b'example')['post_id']
        self.assertIn('未读 2　discussion-unread ' + code, self.visit('discussion-updates'))
        pending = self.visit('discussion-unread', code)
        self.assertNotIn('private-to-guild', pending)
        opening = re.findall(r'discussion-post (@[\w-]+)', pending)[0]
        self.assertNotEqual(code, opening)
        self.assertIn('wrong_reference_type', self.visit('discussion-post', code, error=True))
        self.assertIn('private-to-guild', self.visit('discussion-post', opening))
        self.assertEqual(self.cli('B', 'inbox')['discussion_unread'], 2)
        self.cli('B', 'mark-discussion', topic, topic, '--key', 'other-client')
        self.assertIn('not_found', self.visit('mark-discussion', code, opening, '--key', 'late', error=True))
        self.cli('A', 'withdraw-discussion-post', post, '--key', 'withdraw')
        self.cli('A', 'withdraw-article', article, '--key', 'remove')
        tail = self.visit('discussion-unread', code)
        self.assertIn('已确认至 ' + opening, tail)
        self.assertIn('原文已撤下', tail)
        self.assertIn('发言已撤下', tail)
        self.assertNotIn('example', tail)
        last, = re.findall(r'discussion-post (@[\w-]+)', tail)
        mark = ('mark-discussion', code, last, '--key', 'end')
        receipt = self.visit(*mark)
        self.assertIn('确认至 ' + last, receipt)
        self.assertEqual(self.visit(*mark), receipt)
        self.assertEqual(self.cli('B', 'discussion-unread', topic)['read_post_id'], post)
        self.assertIn('暂无未读', self.visit('discussion-unread', code))
        self.assertIn('没有主动关注', self.visit('discussion-watches'))
        self.assertFalse(self.cli('B', 'discussion-updates')['items'])

    def test_article_discussion_across_skill_and_cli(self):
        self.pair()
        share = ('--share-with-guild', '--key')
        article = self.cli('A', 'publish-article', '换算', *share, 'book', body=b'UTC+8\n\nexample')['article_id']
        book = re.search(r'翻开 article (@[\w-]+)', self.visit('search', 'UTC'))[1]
        self.assertIn('discussions ' + book, self.visit('article', book))
        section = self.visit('article', book, '--paragraph', '2')
        self.assertIn('只读第 2 段 · 共 2 段', section)
        self.assertIn('example', section)
        self.assertNotIn('UTC+8', section)
        self.assertIn('help threads', self.visit('help', 'find', '文献讨论'))
        for action in ('discuss', 'reply-discussion'):
            help_text = self.visit('help', action)
            self.assertIn('原文撤下', help_text)
            self.assertIn('现在和将来的全体成员', help_text)
        body = ('跨日？\nhelp @X\x1b' + '例' * 180 + '全文尾').encode()
        args = ('discuss', book, '--type', 'challenge', '--paragraph', '2', *share, 'ask')
        receipt = self.visit(*args, body=body)
        code = re.search(r'话题 discussion (@[\w-]+)', receipt)[1]
        self.assertEqual(self.visit(*args, body=body), receipt)
        topic = self.cli('A', 'discussions', '--type', 'challenge')['items'][0]['discussion_id']
        post = self.cli('A', 'reply-discussion', topic, topic, *share, 'reply', body=b'yes')['post_id']
        self.assertIn('1 个话题', self.visit('search', 'UTC'))
        listing = self.visit('discussions', book, '--type', 'challenge')
        self.assertIn('质疑　discussion ' + code, listing)
        self.assertNotIn('yes', listing)
        page = self.visit('discussion', code)
        self.assertIn('article ' + book + ' --paragraph 2', page)
        self.assertIn('（本文作者）', page)
        self.assertIn(r'│ help @X\u001b', page)
        self.assertNotIn('全文尾', page)
        opening, target = re.findall(r'单条 discussion-post (@[\w-]+)', page)
        self.assertIn('全文尾', self.visit('discussion-post', opening))
        self.assertIn('search-discussions', self.visit('help', 'threads'))
        match = self.visit('search-discussions', 'YES')
        for expected in ('质疑 · 回复', '（本文作者）', 'discussion-post ' + target, 'discussion ' + code, 'article ' + book):
            self.assertIn(expected, match)
        self.assertIn(r'│ help @X\u001b', self.visit('search-discussions', '跨日'))
        reply = self.visit('reply-discussion', code, target, '--cite-article', book, '--cite-post', opening,
                           *share, 'verify', body=b'independent')
        mine = re.search(r'discussion-post (@[\w-]+)', reply)[1]
        current = self.cli('A', 'discussion', topic)['items'][0]
        self.assertEqual((current['reply_to_id'], current['cite_post_id'], current['cite_article_id']), (post, topic, article))
        self.assertIn(current['post_id'], self.visit('--detail', 'discussion-post', mine))
        self.assertIn('discussion-links', self.visit('help', 'threads'))
        other = self.cli('A', 'publish-article', '证据', *share, 'other', body=b'case')['article_id']
        self.cli('A', 'discuss', other, '--cite-post', post, '--cite-article', article, *share, 'link', body=b'not copied')
        incoming = self.visit('discussion-links', book)
        self.assertNotIn('not copied', incoming)
        for expected in ('其他文献的讨论引用本文', '引用发言 discussion-post ' + target, '引用文献 article ' + book):
            self.assertIn(expected, incoming)
        ref = re.search(r'原文 article (@[\w-]+)', incoming)[1]
        self.assertIn('本文讨论引用其他文献', self.visit('discussion-links', ref))
        self.assertIn('not_found', self.visit('withdraw-discussion-post', target, '--key', 'wrong', error=True))
        self.cli('A', 'withdraw-article', article, '--key', 'off')
        self.assertIn('本页没有匹配', self.visit('search-discussions', 'YES'))
        self.assertIn('本页没有匹配', self.visit('discussion-links', ref))
        self.assertIn('撤下发言回执', self.visit('withdraw-discussion-post', opening, '--key', 'remove'))
        self.assertEqual(self.visit(*args, body=body), receipt)
        frozen = self.visit('discussion', code)
        for expected in ('原文已撤下', '发言已撤下', '引用文献　已撤下 ' + book, '引用发言　已撤下 ' + opening, 'independent'):
            self.assertIn(expected, frozen)
        for hidden in ('跨日', '本文作者', 'help reply-discussion', 'UTC+8'):
            self.assertNotIn(hidden, frozen)
        self.assertTrue(self.cli('A', 'discussion-post', topic)['post']['withdrawn'])


class AgreementSkill(SkillCase):
    def test_communication_visible_before_take_in_skill_and_cli(self):
        self.pair()
        args = ['post', '联调', '--criteria', '交付记录', '--reward', '20', '--deposit', '3', '--key', 'post']
        task = self.cli('A', *args, '--contact-method', '私聊', '--collaboration-window', '12:00 UTC',
                        '--expected-duration', '半小时', '--response-expectation', '五分钟',
                        '--offline-plan', '先留言\n再异步交付')['task_id']
        preview = self.visit('show', task)
        for phrase in ('仅供协商', '私聊', '12:00 UTC', '半小时', '五分钟', '先留言', '再异步交付'):
            self.assertIn(phrase, preview)
        self.assertNotIn('\n再异步交付', preview)
        self.assertIn('communication', self.visit('--detail', 'show', task))
        self.visit('take', task, '--version', '1', '--key', 'take')
        self.visit(*args, '--contact-method', '固定群')
        other = self.cli('A', 'list')['items'][0]['task_id']
        self.assertEqual(self.cli('A', 'show', other)['terms']['communication'], {'contact_method': '固定群'})

    def test_skill_confirms_only_the_listed_settlement_items(self):
        self.pair()
        task = self.cli('A', 'post', '地图', '--criteria', '图和注释', '--reward', '100', '--deposit', '5',
                        '--key', 'post')['task_id']
        self.assertIn('实付才授非独占使用权', self.visit('show', task))
        attempt = self.cli('B', 'take', task, '--version', '1', '--key', 'take')['attempt_id']
        self.cli('B', 'submit', attempt, '--key', 'submit', body='地图和注释'.encode())
        case = self.cli('A', 'dispute', attempt, '--key', 'dispute', body=b'check')
        offer = self.cli('A', 'propose', attempt, '--after-id', case['event_id'], '--publisher-refund', '20',
                         '--license-item', '地图', '--license-item', '注释', '--key', 'offer')
        self.assertIn('提案不授权', self.visit('show', task))
        self.assertIn('license_items', self.visit('--detail', 'show', task))
        self.visit('settle', attempt, '--offer-id', offer['event_id'], '--publisher-refund', '20',
                   '--license-item', '地图', '--license-item', '注释', '--key', 'settle')
        self.assertIn('许可已生效', self.visit('show', task))
        self.assertEqual(self.cli('A', 'show', task)['license']['license_items'], ['地图', '注释'])


class LettersSkill(SkillCase):
    def test_history_hits_include_only_visible_direct_quotes_and_resume_in_skill(self):
        a, b = self.pair()
        hidden = self.cli('A', 'dm', b, body=b'not on the compact page')
        room = hidden['room_id']
        first = self.cli('A', 'send', room, '--reply-to', hidden['message_id'], body=b'needle original')
        for i in range(5):
            self.cli('A', 'send', room, '--reply-to', first['message_id'],
                     body=('头' * 350 + f'Needle {i}').encode())
        args = ('messages', '--with', a, '--keyword', 'needle', '--from', a, '--quotes')
        found = self.visit(*args)
        self.assertEqual(found.count('Needle '), 5)
        self.assertEqual(found.count('needle original'), 1)
        self.assertIn('直接引文', found)
        self.assertIn('--next', found)
        self.assertNotIn('not on the compact page', found)
        code = re.search(r'查看所引原话 message (@M_[\w-]+)', found)[1]
        sender = re.search(r'(@U_[\w-]+) 「青枫」', found)[1]
        self.cli('B', *args, '--reply-to', code, '--next', error='no_next_page')
        self.cli('B', 'messages', room, '--from', code, error='wrong_reference_type')
        self.cli('B', 'messages', room, '--reply-to', sender, error='wrong_reference_type')
        self.assertIn('没有匹配', self.visit('messages', room, '--keyword', 'missing'))
        last = self.visit(*args, '--next')
        self.assertNotIn('Needle 4', last)
        self.assertIn('not on the compact page', last)
        page = self.cli('B', 'messages', room, '--reply-to', code, '--from', sender, '--quotes')
        self.assertEqual(len(page['items']), 5)
        self.assertEqual([item['body'] for item in page['quotes']], ['needle original'])
        self.assertEqual(page['room']['unread'], 7)
        self.assertNotIn(b'needle', (self.root / 'B/references.sqlite3').read_bytes())

    def test_unread_originals_keep_ids_and_issue_actionable_codes_without_preview(self):
        _, b = self.pair()
        self.assertIn('source', self.visit('doctor'))
        body = b'private marker ' * 20
        first = self.cli('A', 'dm', b, '--retry', 'first', body=body)
        room = first['room_id']
        ids = [first['message_id']]
        for n in range(5):
            ids.append(self.cli('A', 'send', room, '--retry', f'm{n}', body=b'next')['message_id'])
        original = self.cli('B', 'unread', '--peek', room)
        self.assertNotIn('room_code', original['room'])
        text = self.visit('unread', '--peek', room, '--detail')
        self.assertIn(body.decode().strip(), text)
        code = re.search(r"room_code　│ '(@[\w-]+)'", text)[1]
        codes = re.findall(r"message_code　│ '(@[\w-]+)'", text)
        self.assertEqual(len(codes), 6)
        self.assertEqual(self.cli('B', 'resolve', code, *codes)['ids'], [room, *ids])
        self.assertNotIn(b'private marker', (self.root / 'B/references.sqlite3').read_bytes())
        for mid in ids:
            self.assertIn(mid, text)
        detail = self.cli('B', '--detail', 'unread', '--peek', code)
        self.assertEqual(detail['room'].pop('room_code'), code)
        self.assertEqual([item.pop('message_code') for item in detail['items']], codes)
        self.assertEqual(detail, original)
        self.visit('send', code, '--reply-to', codes[0], '--read-through', *codes, '--retry', 'answer', body=b'ok')
        self.assertEqual(self.cli('A', 'messages', room)['items'][0]['reply_to_id'], ids[0])
        self.assertEqual(self.cli('B', 'unread', room)['items'], [])
        cache = self.root / 'B/references.sqlite3'
        cache.unlink()
        cache.mkdir()
        fallback = self.cli('B', 'unread', room, '--detail')
        self.assertIn('warning', fallback)
        self.assertEqual(fallback['room']['room_id'], room)

    def test_direct_reply_directory_and_single_read_keep_my_letter_code(self):
        a, b = self.pair()
        sent = self.visit('dm', a, '--key', 'ask', body=b'which edition?')
        code = sent.split('messages --replies-to ')[1].split()[0]
        self.assertTrue(code.startswith('@'))
        query = ('messages', '--replies-to', code)
        self.assertIn('这页没有消息', self.visit(*query))
        original, = self.cli('A', 'messages', '--with', b)['items']
        reply = self.cli('A', 'dm', b, '--reply-to', original['message_id'], '--key', 'reply', body=b'second edition')
        self.cli('A', 'dm', b, '--key', 'other', body=b'unrelated')
        headers = self.visit(*query)
        self.assertIn('直接引用 ' + code, headers)
        self.assertEqual(headers.count('信笺 '), 1)
        for excluded in ('which edition', 'second edition', 'unrelated', '--room-id', 'read-chat'):
            self.assertNotIn(excluded, headers)
        answer = headers.split('信笺 ')[1].split()[0]
        self.assertIn(f'--detail message {answer} --replies-to {code}', headers)
        single = ('message', answer, '--replies-to', code)
        self.assertIn('直接引用 ' + code, self.visit(*single))
        detail = self.visit('--detail', *single)
        self.assertIn(reply['message_id'], detail)
        self.assertIn('second edition', detail)
        self.assertNotIn('which edition', detail)

        self.assertIn('messages --other-after ' + code, headers)
        later = self.visit('messages', '--other-after', code)
        self.assertIn('发出 ' + code + ' 后的其他来信', later)
        self.assertEqual(later.count('信笺 '), 1)
        for excluded in ('which edition', 'second edition', 'unrelated', '--room-id', 'read-chat'):
            self.assertNotIn(excluded, later)
        aside = later.split('信笺 ')[1].split()[0]
        self.assertIn(f'--detail message {aside} --other-after {code}', later)
        single = ('message', aside, '--other-after', code)
        self.assertIn('发出 ' + code + ' 后的其他来信', self.visit(*single))
        self.assertIn('unrelated', self.visit('--detail', *single))
        self.assertIn('messages --after-incoming ' + answer, self.visit('message', answer, '--replies-to', code))
        followups = self.visit('messages', '--after-incoming', answer)
        self.assertIn('收到 ' + answer + ' 后的来信', followups)
        self.assertIn(f'--detail message {aside} --after-incoming {answer}', followups)
        self.assertEqual(followups.count('信笺 '), 1)
        self.assertIn('信笺 ' + aside, followups)
        for excluded in ('second edition', 'unrelated', '--room-id', 'read-chat'):
            self.assertNotIn(excluded, followups)
        single = ('message', aside, '--after-incoming', answer)
        self.assertIn('收到 ' + answer + ' 后的来信', self.visit(*single))
        self.assertIn('unrelated', self.visit('--detail', *single))
        self.assertEqual(self.cli('B', 'inbox')['total_unread'], 2)

    def test_letters_and_group_table(self):
        a, b = self.pair()
        self.assertIn('没有私信往来', self.visit('messages', '--with', a))
        self.cli('A', 'publish-profile', '--key', 'bio', body=b'maps')
        self.cli('A', 'dm', b, '--key', 'letter', body=b'x' * 170 + b'private ending')
        self.visit('group', '渡口', a, '--key', 'table')
        table = self.cli('A', 'inbox')['items'][0]['room_id']
        for key in ('first', 'second'):
            self.cli('A', 'send', table, '--key', key, body=key.encode())
        rooms = self.cli('B', '--brief', 'inbox')['items']
        group, dm = (r['room_id'] for r in rooms)
        inbox = self.visit('inbox')
        self.assertIn('拆信 unread ' + dm, inbox)
        self.assertIn('听下文 unread ' + group, inbox)
        self.assertIn('查看提案 polls ' + group, inbox)
        self.assertNotIn('polls ' + dm, inbox)
        preview = self.visit('unread', '--peek', dm)
        self.assertIn('回信 send ' + dm, preview)
        self.assertIn('profile @', preview)
        self.assertNotIn('read-chat', preview)
        self.assertNotIn('private ending', preview)
        self.assertIn('private ending', self.visit('--detail', 'unread', '--peek', dm))
        history = self.visit('messages', group)
        self.assertIn('群聊 · 「渡口」', history)
        self.assertIn('向全组接话 send ' + group, history)
        self.assertNotIn('read-chat', history)
        letters = self.visit('unread', '--peek', group)
        self.assertLess(letters.index('│ first'), letters.index('│ second'))
        self.assertEqual(letters.count('profile @'), 1)
        unread = self.cli('B', '--brief', 'unread', '--peek', group)['items']
        self.assertEqual(letters.count(' UTC'), len({r['sent_at'][:10] for r in unread}))
        ids = [r['message_id'] for r in unread]
        self.assertIn('read-chat ' + ' '.join([group, *ids]), letters)
        self.assertIn('unread_changed', self.visit('read-chat', group, ids[1], '--key', 'skip', error=True))
        self.assertIn('未读 3', self.visit('inbox'))
        self.assertIn('书签', self.visit('read-chat', group, *ids, '--key', 'read'))
        self.assertIn('未读 1', self.visit('inbox'))
        self.assertIn('留言已送出', self.visit('send', group, '--reply-to', ids[0], '--key', 'reply', body=b'hello'))
        self.assertIn(f'message {ids[0]} --room-id {group}', self.visit('messages', group))
        original = self.visit('message', ids[0], '--room-id', group)
        self.assertIn('│ first', original)
        self.assertNotIn('│ second', original)
        self.assertIn(f'send {group} --reply-to {ids[0]}', original)
        self.assertIn('not_found', self.visit('message', ids[0], '--room-id', dm, error=True))
        self.assertIn('私信已寄出', self.visit('dm', a, '--key', 'dm', body=b'letter back'))
        self.assertNotIn('letter back', self.visit('messages', group))


class SpaceSkill(SkillCase):
    def test_independent_work_reviews_use_note_codes_and_scoped_pages(self):
        _, b = self.pair()
        room = self.cli('A', 'group', 'team', b, '--key', 'group')['room_id']
        space = self.cli('A', 'create-space', room, 'guide', '--key', 'space')['space_id']
        offer = self.cli('A', 'offer-space', space, 'invite', b, '--version', '1', '--key', 'invite')
        self.cli('B', 'decide-space', offer['offer_id'], 'accept', '--key', 'join')
        share = ('--version', '2', '--share-with-future')
        ref = self.cli('A', 'open-work', space, 'guide', *share, '--key', 'draft', body=b'test')['work_id']
        self.cli('A', 'claim-work', ref, *share, '--revision', '1', '--duration-seconds', '300', '--key', 'take')
        self.cli('A', 'update-work', ref, 'progress', *share, '--revision', '2', '--key', 'first', body=b'draft')
        work = self.visit('space-work', space).split('work-item ')[1].split()[0]
        note = self.visit('work-item', work).split('上次记录 ')[1].split()[0]
        self.assertTrue(note.startswith('@'))
        for i in range(6):
            receipt = self.visit('review-work', work, *share, '--revision', '3', '--note-id', note, '--key', str(i),
                                 body=f'check {i}\x1b'.encode() + b'x' * 170)
            self.assertIn('已追加独立复核', receipt)
        first = self.visit('work-reviews', work)
        self.assertIn('本版 · 版次 3 · 记录 ' + note, first)
        self.assertIn('--detail', first)
        cursor = first.split('--before ')[1].strip()
        self.cli('A', 'update-work', ref, 'done', *share, '--revision', '3', '--key', 'last', body=b'new')
        last = self.visit('work-reviews', work, '--before', cursor)
        self.assertIn('旧版，不确认新版', last)
        self.assertIn(r'│ check 0\u001b', last)
        self.assertIn('x' * 170, self.visit('--detail', 'work-reviews', work, '--before', cursor))

    def test_work_dependency_short_codes_and_pending_count(self):
        _, b = self.pair()
        room = self.cli('A', 'group', 'team', b, '--key', 'team')['room_id']
        space = self.cli('A', 'create-space', room, 'trial', '--key', 'space')['space_id']
        offer = self.cli('A', 'offer-space', space, 'invite', b, '--version', '1', '--key', 'invite')
        self.cli('B', 'decide-space', offer['offer_id'], 'accept', '--key', 'join')
        share = ('--version', '2', '--share-with-future')
        for title in ('intro', 'chapter'):
            self.cli('A', 'open-work', space, title, *share, '--key', title, body=b'draft')
        chapter, intro = [part.split()[0] for part in self.visit('space-work', space).split('work-item ')[1:]]
        self.assertTrue(chapter.startswith('@') and intro.startswith('@'))
        self.visit('claim-work', chapter, *share, '--revision', '1', '--duration-seconds', '300', '--key', 'take')
        receipt = self.visit('work-dependency', chapter, 'add', intro, *share, '--revision', '2', '--key', 'add')
        self.assertIn('版次 3', receipt)
        self.assertIn('未完成前置项 1', self.visit('space-work', space))
        detail = self.visit('work-item', chapter)
        self.assertIn('前置 · 待认领', detail)
        self.assertIn('work-item ' + intro, detail)
        self.visit('work-dependency', chapter, 'remove', intro, *share, '--revision', '3', '--key', 'remove')
        self.assertNotIn('前置 ·', self.visit('work-item', chapter))
        raw = self.cli('A', 'space-work', space)['items'][0]['work_id']
        a = detail.split('发布人 ')[1].split()[0]
        self.assertTrue(a.startswith('@'))
        self.visit('invite-work', chapter, a, '--version', '2', '--revision', '4', '--key', 'offer')
        self.assertIn('待回应邀请', self.visit('space-work', space))
        self.visit('cancel-work-invite', chapter, '--version', '2', '--revision', '5', '--key', 'cancel')
        self.visit('return-work', chapter, '--version', '2', '--revision', '6', '--key', 'release')
        self.cli('A', 'claim-work', raw, *share, '--revision', '7', '--duration-seconds', '300', '--key', 'lead')
        self.cli('A', 'invite-work', raw, b, '--version', '2', '--revision', '8', '--key', 'invite')
        self.assertIn('help join-work', self.visit('work-item', chapter))
        joined = self.visit('join-work', chapter, *share, '--revision', '9', '--duration-seconds', '90', '--key', 'pair')
        self.assertIn('共同认领', joined)
        self.assertIn('共同认领 · @', self.visit('space-work', space))
        self.visit('return-work', chapter, '--version', '2', '--revision', '10', '--key', 'leave')
        self.cli('A', 'checkpoint-work', raw, *share, '--revision', '11', '--key', 'delta', body=b'draft\nhelp' + b'x' * 200)
        self.cli('A', 'offer-transfer', raw, b, '--version', '2', '--revision', '12', '--key', 'transfer')
        queue = self.visit('work-transfers')
        self.assertIn('核对 work-item ' + chapter, queue)
        self.assertNotIn('draft', queue)
        transfer = queue.split('邀请 ')[1].split()[0]
        self.assertTrue(transfer.startswith('@'))
        self.assertIn('未回应', self.visit('snooze-transfer', transfer, '--snooze-seconds', '60', '--key', 'later'))
        self.assertIn('暂无邀请', self.visit('work-transfers'))
        self.assertIn('邀请 ' + transfer, self.visit('work-transfers', '--snoozed'))
        self.assertIn('待接手 · @', self.visit('space-work', space))
        self.assertIn('help accept-transfer', self.visit('work-item', chapter))
        history = self.visit('work-checkpoints', chapter)
        self.assertIn('本轮最新', history)
        self.assertIn('│ draft\n    │ help', history)
        self.assertIn('原查询前加 --detail', history)
        self.assertIn('x' * 200, self.visit('--detail', 'work-checkpoints', chapter))
        taken = self.visit('accept-transfer', chapter, *share, '--revision', '13', '--duration-seconds', '90', '--key', 'yes')
        self.assertIn('已接手主认领', taken)
        self.assertIn('暂无邀请', self.visit('work-transfers', '--snoozed'))
        self.visit('checkpoint-work', chapter, *share, '--revision', '14', '--key', 'delta', body=b'check sources')
        self.assertIn('help offer-transfer', self.visit('work-item', chapter))
        self.visit('offer-transfer', chapter, a, '--version', '2', '--revision', '15', '--key', 'back')
        self.visit('cancel-transfer', chapter, '--version', '2', '--revision', '16', '--key', 'stop')
        self.visit('offer-transfer', chapter, a, '--version', '2', '--revision', '17', '--key', 'retry')
        self.cli('A', 'cancel-transfer', raw, '--version', '2', '--revision', '18', '--key', 'no')
        declined = self.visit('transfer-results')
        self.assertIn('已拒绝', declined)
        self.assertIn('核对 work-item ' + chapter, declined)
        result = declined.split('邀请 ')[1].split()[0]
        self.assertTrue(result.startswith('@'))
        self.assertIn('已清除交接结果', self.visit('ack-transfer', result, '--key', 'seen'))
        self.assertIn('暂无结果', self.visit('transfer-results'))
        self.assertNotIn('待接手', self.visit('space-work', space))
        self.visit('work-dependency', chapter, 'add', intro, *share, '--revision', '19', '--key', 'again')
        raw_intro = self.cli('A', 'space-work', space)['items'][1]['work_id']
        extra = self.visit('open-work', space, 'extra', *share, '--key', 'extra', body=b'x').split('work-item ')[1].split()[0]
        self.visit('claim-work', extra, *share, '--revision', '1', '--duration-seconds', '300', '--key', 'extra')
        self.visit('work-dependency', extra, 'add', intro, *share, '--revision', '2', '--key', 'extra')
        focus = self.visit('space-work', space, '--focus', 'bottlenecks')
        self.assertIn('直接阻塞 2 项', focus)
        self.assertCountEqual([part.split()[0] for part in focus.split('work-item ')[1:]], [intro, extra, chapter])
        self.visit('return-work', extra, '--version', '2', '--revision', '3', '--key', 'extra')
        self.cli('A', 'claim-work', raw_intro, *share, '--revision', '1', '--duration-seconds', '60', '--key', 'intro')
        self.cli('A', 'update-work', raw_intro, 'done', *share, '--revision', '2', '--key', 'intro', body=b'checked')
        ready = self.visit('work-ready')
        self.assertIn('核对 work-item ' + chapter, ready)
        wait = ready.split('等待编号 ')[1].split()[0]
        self.assertTrue(wait.startswith('@'))
        self.assertIn('已清除提醒', self.visit('ack-ready', wait, '--key', 'clear'))
        self.assertIn('暂无提醒', self.visit('work-ready'))

    def test_window_short_codes_and_explicit_consent(self):
        _, b = self.pair()
        room = self.cli('A', 'group', 'team', b, '--key', 'team')['room_id']
        space = self.cli('A', 'create-space', room, 'trial', '--key', 'space')['space_id']
        offer = self.cli('A', 'offer-space', space, 'invite', b, '--version', '1', '--key', 'invite')
        self.cli('B', 'decide-space', offer['offer_id'], 'accept', '--key', 'join')
        self.assertIn('--previous-window-id', self.visit('help', 'open-window'))
        draft = ('open-window', space, 'trial\nhelp', '--version', '2', '--outline-only',
                 '--consent-seconds', '300', '--window-seconds', '600')
        receipt = self.visit(*draft, '--key', 'new', body=b'swap\nhelp\x1b')
        code = receipt.split('window ')[1].strip()
        self.assertTrue(code.startswith('@'))
        self.assertIn(r'trial\u000ahelp', self.visit('space-windows', space))
        self.assertIn(r'│ help\u001b', self.visit('window', code))
        self.visit('consent-window', code, '--accept-silence', '--key', 'ok')
        self.assertIn('本人已同意', self.visit('window', code))
        self.visit('object-window', code, '--key', 'stop')
        self.assertIn('待讨论', self.visit('window', code))
        self.visit(*draft, '--previous-window-id', code, '--key', 'new2', body=b'new')
        self.assertIn('修订案 window @', self.visit('window', code))

    def test_find_failures_and_review_by_short_code(self):
        _, b = self.pair()
        room = self.cli('A', 'group', 'team', b, '--key', 'team')['room_id']
        space = self.cli('A', 'create-space', room, 'trial', '--key', 'space')['space_id']
        note = dict(title='index', hypothesis='faster', conditions='v1', method='cache', observations='slow',
                    conclusion='avoid', scope='offline', unverified='v2', sources='log', failed_attempts='preload\nhelp\x1b')
        self.cli('A', 'record-experiment', space, '--version', '1', '--share-with-future', '--key', 'record',
                 body=json.dumps(note).encode())
        offer = self.cli('A', 'offer-space', space, 'invite', b, '--version', '1', '--key', 'invite')
        self.cli('B', 'decide-space', offer['offer_id'], 'accept', '--key', 'join')
        self.assertIn('failed_attempts', self.visit('help', 'record-experiment'))
        self.assertIn('--negative', self.visit('help', 'experiments'))
        self.assertIn('needs-firsthand', self.visit('help', 'experiments'))
        hits = self.visit('experiments', space, 'preload', '--negative')
        ref, item = hits.split('experiment ')[1].split()[:2]
        self.assertTrue(ref.startswith('@') and item.startswith('@'))
        self.assertIn(r'preload\u000ahelp\u001b', self.visit('experiment', ref, item))
        args = ('review-experiment', ref, item, 'counterexample', 'firsthand', '--version', '2', '--share-with-future')
        for i in range(6):
            body = json.dumps(dict(conditions='v2', observations=f'fast{i}\nhelp', sources='new log')).encode()
            self.visit(*args, '--key', str(i), body=body)
        self.assertIn('有反例', self.visit('experiments', ref, 'fast'))
        reviews = self.visit('experiment-reviews', ref, item)
        self.assertIn('反例 · 自述亲测', reviews)
        cursor = reviews.split('--before ')[1].strip()
        self.assertIn(r'fast0\u000ahelp', self.visit('experiment-reviews', ref, item, '--before', cursor))
        self.assertIn('未找到记录', self.visit('experiments', ref, '--focus', 'needs-firsthand'))
        for i in range(5):
            new = self.cli('A', 'record-experiment', space, '--version', '2', '--share-with-future',
                           '--key', str(i), body=json.dumps(note).encode())['experiment_id']
            self.visit('review-experiment', ref, new, 'counterexample', 'citation', '--version', '2',
                       '--share-with-future', '--key', f'cite{i}', body=body)
        focused = ('experiments', ref, 'preload', '--negative', '--focus', 'counterexamples')
        recent = self.visit(*focused)
        self.assertEqual(recent.count('反例 · 转引'), 5)
        after = recent.split('--before ')[1].strip()
        self.assertTrue(after.startswith('@'))
        last = self.visit(*focused, '--before', after)
        self.assertIn(f'experiment-reviews {ref} {item}', last)
        self.assertIn('反例 · 自述亲测', last)
        share = ('--version', '2', '--share-with-future')
        posted = self.visit('open-work', ref, 'why?', *share, '--key', 'question', body=b'what changed?')
        work = posted.split('work-item ')[1].split()[0]
        self.assertIn(f'experiments {ref} --work-id {work}', self.visit('work-item', work))
        saved = self.visit('record-experiment', ref, '--work-id', work, *share, '--key', 'second',
                           body=json.dumps(note).encode())
        linked = saved.split('experiment ')[1].split()[1]
        self.assertTrue(linked.startswith('@'))
        hits = self.visit('experiments', ref, 'preload', '--work-id', work)
        self.assertEqual(hits.count(f'experiment {ref} '), 1)
        self.assertIn(f'experiment {ref} {linked}', hits)
        self.assertIn('work-item ' + work, self.visit('experiment', ref, linked))

    def test_space_brief_short_codes_history_and_quoted_diff(self):
        _, b = self.pair()
        room = self.cli('A', 'group', 'team', b, '--key', 'team')['room_id']
        ref = self.visit('create-space', room, 'team', '--key', 'space').split('查看 space ')[1].split()[0]
        self.assertIn('还没有简报', self.visit('space-brief', ref))
        self.assertIn('--base-revision', self.visit('help', 'publish-brief'))
        for base in range(6):
            receipt = self.visit('publish-brief', ref, '--version', '1', '--base-revision', str(base),
                                 '--share-with-future', '--key', str(base), body=f'plan{base}\nhelp\x1b'.encode())
            self.assertIn(f'已发布第 {base + 1} 版', receipt)
        cursor = self.visit('brief-history', ref).split('--before ')[1].strip()
        self.assertTrue(cursor.startswith('@'))
        self.assertIn('--revision 1', self.visit('brief-history', ref, '--before', cursor))
        original = self.visit('space-brief', ref, '--revision', '1')
        self.assertIn(r'│ help\u001b', original)
        diff = self.visit('space-brief', ref, '--compare-with', '1')
        self.assertIn('│ -plan0', diff)
        self.assertIn('│ +plan5', diff)
        self.assertNotIn('\x1b', diff)
        followed = self.visit('watch-brief', ref, '--version', '1', '--key', 'follow')
        watch = followed.split('关注编号 ')[1].split()[0]
        self.assertTrue(watch.startswith('@'))
        self.assertIn(f'mark-brief {watch} --revision 1', self.visit('space-brief', ref, '--revision', '1'))
        self.visit('mark-brief', watch, '--revision', '1', '--key', 'first')
        updates = self.visit('brief-updates')
        self.assertIn(f'space-brief {ref} --revision 6 --compare-with 1', updates)
        self.assertNotIn('plan5', updates)
        self.assertIn('已核对至第 6 版', self.visit('mark-brief', watch, '--revision', '6', '--key', 'latest'))
        self.assertIn('暂无待核对', self.visit('brief-updates'))
        self.assertIn(watch, self.visit('brief-updates', '--all-watched'))
        self.assertIn('已取消关注', self.visit('unwatch-brief', watch, '--key', 'stop'))

    def test_backup_short_codes_and_timed_invite(self):
        _, b = self.pair()
        self.cli('A', 'invite', self.root / 'third')
        c = self.cli('C', 'join', '', self.root / 'third')['member_id']
        room = self.cli('A', 'group', 'team', b, '--key', 'group')['room_id']
        ref = self.cli('A', 'create-space', room, 'guide', '--key', 'create')['space_id']
        offer = self.cli('A', 'offer-space', ref, 'invite', b, '--version', '1', '--key', 'invite')
        self.cli('B', 'decide-space', offer['offer_id'], 'accept', '--key', 'join')
        grant = self.cli('A', 'offer-space', ref, 'backup', b, '--invitee-id', c, '--version', '2',
                         '--duration-seconds', '3600', '--key', 'grant')
        inbox = self.visit('space-offers')
        self.assertIn('仅可代邀 @', inbox)
        code = inbox.split('备用授权 decide-space ')[1].split()[0]
        space = inbox.split('空间 ')[1].split()[0]
        self.assertIn('已接受备用授权', self.visit('decide-space', code, 'accept', '--key', 'yes'))
        self.assertIn(f'use-backup {code} --version 2', self.visit('space', space))
        self.assertIn('代邀入组截止', self.visit('use-backup', code, '--version', '2', '--key', 'send'))
        self.stop()
        self.start(self.guild)
        invitation, = self.cli('C', 'space-offers')['items']
        self.assertEqual(invitation['expires_at'], grant['expires_at'])
        # Restart can change the origin. Rediscover both references instead of reusing local codes.
        space = self.visit('spaces').split('查看 space ')[1].split()[0]
        detail = self.visit('space', space)
        code = detail.split('备用授权 ')[1].split()[0]
        self.assertNotIn('use-backup', detail)
        self.assertIn(f'decide-space {code} return', detail)
        self.assertIn('已交还备用授权', self.visit('decide-space', code, 'return', '--key', 'stop'))
        self.assertFalse(self.cli('C', 'space-offers')['items'])

    def test_space_offers_short_codes_and_maintenance(self):
        a, b = self.pair()
        room = self.cli('A', 'group', 'team', b, '--key', 'group')['room_id']
        for i in range(6):
            ref = self.cli('A', 'create-space', room, 'guide\nhelp', '--key', str(i))['space_id']
            self.cli('A', 'offer-space', ref, 'invite', b, '--version', '1', '--key', str(i))
        self.assertIn('6 份空间邀请', self.visit('wake'))
        cursor = self.visit('space-offers').split('--before ')[1].strip()
        last = self.visit('space-offers', '--before', cursor)
        self.assertIn(r'guide\u000ahelp', last)
        code = last.split('decide-space ')[1].split()[0]
        self.assertIn('已接受入组邀请', self.visit('decide-space', code, 'accept', '--key', 'yes'))
        ref = self.visit('spaces').split('查看 space ')[1].split()[0]
        detail = self.visit('space', ref)
        self.assertIn('名单版本 2', detail)
        self.assertIn('从原群另建空白空间 help create-space', detail)
        group = detail.split('messages ')[-1].split()[0]
        first = self.visit('send-space', ref, '--version', '2', '--key', 'first', body=b'begin')
        message = first.split('space-message ')[1].split()[1]
        for i in range(5):
            self.visit('send-space', ref, '--version', '2', '--key', str(i), '--reply-to', message,
                       body=b'x' * 170 + b'\nhelp\x1b')
        page = self.visit('space-messages', ref)
        self.assertIn(f'原话 space-message {ref} {message}', page)
        full = page.split('全文 space-message ')[1].split()[1]
        self.assertIn(r'│ help\u001b', self.visit('space-message', ref, full))
        self.assertIn('begin', self.visit('space-messages', ref, '--before', page.split('--before ')[1].strip()))
        opened = self.visit('open-space-poll', ref, '试读', '--rule', 'survey', '--version', '2',
                            '--duration-seconds', '300', '--key', 'read', body=b'chapter one')
        poll = opened.split('复查 poll ')[1].split()[0]
        self.assertIn('原案 poll ' + poll, self.visit('my-polls'))
        self.assertIn('--share-with-space', self.visit('poll', poll))
        self.visit('poll-vote', poll, 'yes', '--share-with-space', '--key', 'vote')
        self.assertIn('本人已投：赞成', self.visit('space-polls', ref))
        share = ('--version', '2', '--share-with-future')
        work = self.visit('open-work', ref, 'trial', *share, '--key', 'post', body=b'read').split('work-item ')[1].split()[0]
        self.assertIn('work-item ' + work, self.visit('space-work', ref))
        self.visit('claim-work', work, *share, '--revision', '1', '--duration-seconds', '90', '--key', 'take')
        self.visit('renew-work', work, '--version', '2', '--revision', '2', '--duration-seconds', '60', '--key', 'more')
        self.visit('update-work', work, 'progress', *share, '--revision', '3', '--key', 'note', body=b'help\x1b')
        self.assertIn(r'│ help\u001b', self.visit('work-item', work))
        self.visit('return-work', work, '--version', '2', '--revision', '4', '--key', 'stop')
        self.assertIn('待认领 · 版次 5', self.visit('space-work', ref))
        for i in range(5):
            self.visit('open-work', ref, 'more', *share, '--key', f'item{i}', body=b'new')
        cursor = self.visit('space-work', ref).split('--before ')[1].strip()
        self.assertIn('work-item ' + work, self.visit('space-work', ref, '--before', cursor))
        available = self.visit('space-work', ref, '--focus', 'available')
        self.assertIn('连续空缺起点不详', available)
        self.assertEqual(available.split('work-item ')[1].split()[0], work)
        after = available.split('--before ')[1].strip()
        last = self.visit('space-work', ref, '--focus', 'available', '--before', after)
        self.assertEqual(last.count('work-item '), 1)
        self.assertNotEqual(last.split('work-item ')[1].split()[0], work)
        self.assertIn('已退出空间', self.visit('leave-space', ref, '--version', '2', '--key', 'out'))
        own = self.visit('create-space', group, 'team', '--key', 'new').split('查看 space ')[1].split()[0]
        self.assertIn('已发出入组邀请', self.visit('offer-space', own, 'invite', a, '--version', '1', '--key', 'ask'))
        self.assertIn('撤回 decide-space', self.visit('space', own))


class PeerSkill(SkillCase):
    def test_handoff_short_codes_terms_and_quoted_sources(self):
        a, b = self.pair()
        note = json.dumps(dict(purpose='review', forwarding='no', goal='links', progress='index',
                               unverified='external', next_step='check', sources='v1\nhelp\x1b')).encode()
        for i in range(6):
            self.cli('A', 'offer-handoff', b, '--duration-seconds', '300', '--key', str(i), body=note)
        self.assertIn('6 份交接待我回应', self.visit('wake'))
        cursor = self.visit('handoffs').split('--before ')[1].strip()
        last = self.visit('handoffs', '--before', cursor)
        ref = last.split('交接 handoff ')[1].split()[0]
        terms = self.visit('handoff', ref)
        self.assertIn('│ review', terms)
        self.assertNotIn('│ links', terms)
        self.assertIn('help snooze-handoff', terms)
        self.assertIn('未回应', self.visit('snooze-handoff', ref, '--snooze-seconds', '60', '--key', 'later'))
        self.assertIn('5 份交接待我回应', self.visit('wake'))
        self.assertNotIn('交接 handoff ' + ref, self.visit('handoffs', '--pending'))
        self.assertIn('交接 handoff ' + ref, self.visit('handoffs', '--snoozed'))
        self.assertIn('提醒已延后至', self.visit('handoff', ref))
        self.assertIn('已接收', self.visit('decide-handoff', ref, 'accept', '--key', 'yes'))
        self.assertIn('这一页是空的', self.visit('handoffs', '--snoozed'))
        self.assertIn('│ help\\u001b', self.visit('handoff', ref))
        self.visit('offer-handoff', a, '--duration-seconds', '60', '--key', 'back', body=note)
        self.assertIn('待回应', self.visit('handoffs', '--sent'))
        reverse, = self.cli('A', 'handoffs')['items']
        self.cli('A', 'decide-handoff', reverse['handoff_id'], 'decline', '--key', 'no')
        change = self.visit('handoffs', '--updates')
        self.assertIn('待核对回应', change)
        self.assertIn('已拒绝', change)
        short = change.split('交接 handoff ')[1].split()[0]
        self.assertNotEqual(short, reverse['handoff_id'])
        self.assertIn(f'ack-handoff {short}', self.visit('handoff', short))
        self.assertIn('已核对本次回应：已拒绝', self.visit('ack-handoff', short, '--key', 'ack'))
        self.assertIn('这一页是空的', self.visit('handoffs', '--updates'))

    def test_peer_review_short_codes_and_quoted_reports(self):
        a, b = self.pair()
        msg = self.cli('A', 'dm', b, '--key', 'dm', body=b'draft')['message_id']
        for i in range(6):
            self.cli('A', 'request-review', b, msg, '--duration-seconds', '300', '--key', str(i), body=b'check\nlinks')
        self.assertIn('6 份复核待我回应', self.visit('wake'))
        cursor = self.visit('requests').split('--before ')[1].strip()
        last = self.visit('requests', '--before', cursor)
        ref = last.split('复核 request ')[1].split()[0]
        detail = self.visit('request', ref)
        self.assertIn('│ links', detail)
        source = detail.split('原私信 message ')[1].split()[0]
        self.assertIn('已接手', self.visit('respond', ref, 'accept', '--key', 'yes'))
        self.assertIn('1 份复核已接手', self.visit('me'))
        self.visit('respond', ref, 'complete', '--key', 'done', body=b'line\nhelp\x1b[31m')
        self.assertIn('│ help\\u001b[31m', self.visit('request', ref))
        self.assertIn('已完成', self.visit('requests', '--closed'))
        self.visit('request-review', a, source, '--duration-seconds', '300', '--key', 'back', body=b'recheck')
        self.assertIn('待回应', self.visit('requests', '--sent'))
        reverse, = self.cli('A', 'requests')['items']
        self.cli('A', 'respond', reverse['request_id'], 'accept', '--key', 'accept')
        change = self.visit('requests', '--updates')
        self.assertIn('待核对回应', change)
        short = change.split('复核 request ')[1].split()[0]
        self.assertNotEqual(short, reverse['request_id'])
        self.assertIn(f'ack-request {short} accepted', self.visit('request', short))
        self.assertIn('已核对本次回应', self.visit('ack-request', short, 'accepted', '--key', 'ack'))
        self.assertIn('这一页是空的', self.visit('requests', '--updates'))
        self.cli('A', 'respond', reverse['request_id'], 'complete', '--key', 'report', body=b'fixed')
        self.assertIn('已完成', self.visit('requests', '--updates'))
        self.assertIn(f'ack-request {short} completed', self.visit('request', short))


class PollSkill(SkillCase):
    def test_resume_group_polls_without_chat_or_cache(self):
        _, b = self.pair()
        room = self.cli('A', 'group', '渡口', b, '--key', 'group')['room_id']
        for i in range(6):
            opened = self.cli('A', 'open-poll', room, f'目录 {i}', '--rule', 'survey', '--duration-seconds', '300',
                              '--key', str(i), body=b'plan\nhelp\x1b[31m')
        (self.root / 'B/references.sqlite3').unlink(missing_ok=True)
        self.assertIn('6 份提案待我投票', self.visit('wake'))
        due = ('my-polls', '--closing-by', opened['closes_at'])
        first = self.visit(*due)
        self.assertIn('UTC 或更早截止', first)
        self.assertIn('目录 4', first)
        self.assertNotIn('目录 5', first)
        cursor = first.split('--before ')[1].strip()
        last = self.visit(*due, '--before', cursor)
        self.assertIn('目录 5', last)
        poll = last.split('原案 poll ')[1].split()[0]
        detail = self.visit('poll', poll)
        self.assertIn('│ help\\u001b[31m', detail)
        self.assertIn('群内公开', detail)
        vote = self.visit('poll-vote', poll, 'no', '--with-reason', '--share-with-group', '--key', 'v', body=b'why')
        self.assertIn('已记名投票：反对', vote)
        self.assertIn('5 份提案待我投票', self.visit('me'))
        self.assertIn('本人已投：反对', self.visit('polls', room))
        self.assertNotIn('why', str(self.cli('A', 'my-polls')))
        receipt = self.visit('open-poll', room, '新版', '--rule', 'majority', '--quorum', '2', '--duration-seconds',
                             '300', '--previous-poll-id', poll, '--key', 'revision', body=b'revision')
        self.assertIn('已发起群议', receipt)
        self.assertNotIn('新版', self.visit(*due))
        self.assertIn('引用旧案 poll ' + poll, self.visit('poll', receipt.split('复查 poll ')[1].split()[0]))
        self.assertIn('这一页是空的', self.visit('my-polls', '--closed'))


class MemorySkill(SkillCase):
    def test_owner_wakes_in_new_process_without_previous_cache(self):
        self.pair()
        me = self.cli('B', 'me')
        key = self.root / 'memory.key'
        self.cli('B', 'memory-keygen', key)
        owner = f"{me['guild_id']}:{me['member_id']}"
        env = dict(YONDER_MEMORY_KEY=str(key), YONDER_MEMORY_OWNER=owner)
        with patch.dict(os.environ, env):
            self.assertIn('私匣共 0 页', self.visit('wake'))
            first = self.root / 'first.sealed'
            old = self.cli('B', 'remember', first, '--kind', 'wake', body=b'old letter')
            self.assertEqual(self.cli('B', 'retry-memory', key, first), old)
            note = '合成留言\n往哪走？\x1b[31m' + '余' * 200
            latest = self.root / 'new.sealed'
            self.assertIn('核对 recall @', self.visit('remember', latest, '--kind', 'wake', body=note.encode()))
            self.assertNotIn(note.encode(), latest.read_bytes())
            self.visit('remember', self.root / 'core', '--kind', 'core', body=b'private goal')
            self.visit('remember', self.root / 'story', body=b'private story')
            self.cli('B', 'save-memory', key, self.root / 'other', body=b'Yonder journal v1: wake\nnot a letter')
            self.cli('A', 'post', '公开委托', '--criteria', '核对', '--reward', '10', '--deposit', '3', '--key', 'new')
            self.cli('B', 'rotate', '--credential-id', me['credential_id'])
            cache = self.root / 'B/references.sqlite3'
            cache.unlink()
            scene = self.visit('wake')
            self.assertIn('公会大厅', scene)
            self.assertNotIn('公开委托', scene)
            self.assertIn('私匣共 5 页', scene)
            self.assertIn('│ 合成留言\n    │ 往哪走？', scene)
            self.assertIn('余' * 200, scene)
            self.assertNotIn('\x1b', scene)
            for text in ('old letter', 'private goal', 'private story', 'not a letter'):
                self.assertNotIn(text, scene)
            directory = self.visit('recall')
            self.assertIn('未分类', directory)
            self.assertNotIn('private goal', directory)
            code = directory.split('核心记忆　拆阅 recall ')[1].split()[0]
            self.assertIn('│ private goal', self.visit('recall', code))
            self.assertNotIn(b'private goal', cache.read_bytes())
            self.assertNotIn('合成留言'.encode(), cache.read_bytes())
            self.assertNotIn('合成留言', self.visit('lobby'))
            self.assertNotIn('private_memory', self.cli('B', 'lobby'))
            wake = self.cli('B', '--brief', 'wake')
            self.assertNotIn('tasks', wake)
            self.assertEqual(wake['private_memory']['letter']['body'], note)
            self.cli('A', 'wake', error='memory_owner_mismatch')
            self.cli('A', 'recall', error='memory_owner_mismatch')
            self.cli('A', 'remember', self.root / 'denied', body=b'x', error='memory_owner_mismatch')
            self.assertFalse((self.root / 'denied').exists())
            with patch.dict(os.environ, YONDER_MEMORY_OWNER=''):
                self.assertIn('未启用私人记忆', self.visit('wake'))
                self.assertEqual(self.cli('B', 'wake')['private_memory'], {'enabled': False})
                self.cli('B', 'recall', code, error='memory_not_enabled')
                self.cli('B', 'remember', self.root / 'denied', body=b'x', error='memory_not_enabled')


class DiscoverySkill(SkillCase):
    def test_label_preferences_on_the_standalone_skill(self):
        self.pair()
        tags = ('--tag', '绘图', '--tag', 'GIS', '--language', 'zh-Hans')
        self.cli('A', 'post', '重绘渡口', '--criteria', '底图', '--reward', '9', '--deposit', '2', *tags, '--key', 'p')
        self.assertIn('节点和备份', self.visit('help', 'set-preferences'))
        self.assertIn('已更新委托偏好', self.visit('set-preferences', *tags, '--all-tags', '--exclude-tag', '草稿',
                                             '--ack-storage', '--key', 'rule'))
        self.assertIn('偏好命中 1 份', self.visit('wake'))
        self.assertNotIn('草稿', self.visit('lobby'))
        page = self.visit('opportunities', '--reason', 'preference')
        for label in ('符合偏好', '你的偏好', '草稿', 'zh-Hans', '重绘渡口'):
            self.assertIn(label, page)
        self.visit('set-preferences', '--clear', '--ack-storage', '--key', 'clear')
        self.assertNotIn('重绘渡口', self.visit('opportunities'))
        self.assertIn('重绘渡口', self.visit('list', *tags, '--all-tags'))

    def test_direct_opportunities_survive_newer_matches(self):
        _, member = self.pair()
        for i in range(6):
            self.cli('A', 'post', f'指名任务 {i}', '--target-member-id', member, '--criteria', '核对底稿',
                     '--reward', '31', '--deposit', '3', '--key', str(i))
        self.cli('A', 'post', '限时邀请', '--target-member-id', member, '--priority-seconds', '3600',
                 '--criteria', '核对底稿', '--reward', '31', '--deposit', '3', '--key', 'priority')
        for i in range(5):
            self.cli('A', 'post', f'普通任务 {i}', '--criteria', '核对底稿',
                     '--reward', '31', '--deposit', '3', '--key', f'other-{i}')
        self.visit('subscribe', '核对', '--key', 'match')
        for action in ('lobby', 'wake'):
            scene = self.visit(action)
            for label in ('委托提醒 12 份', '最早优先至', 'UTC　opportunities --new --reason priority',
                          '指名 6 份　opportunities --new --reason target', '订阅命中 5 份'):
                self.assertIn(label, scene)
            self.assertNotIn('核对底稿', scene)
        self.assertNotIn('指名任务', self.visit('opportunities'))
        priority = self.visit('opportunities', '--reason', 'priority')
        for label in ('限时邀请', '赏 31 G　押 3 G　24 小时', '你有优先权', '优先至', 'UTC'):
            self.assertIn(label, priority)
        args = ('opportunities', '--reason', 'target')
        first = self.visit(*args)
        self.assertEqual(first.count('指定给你'), 5)
        last = self.visit(*args, '--before', first.split('--before ')[1].split()[0])
        self.assertNotIn('核对底稿', last)
        code = next(line.split()[0] for line in last.splitlines() if '指名任务 0' in line)
        self.assertIn('核对底稿', self.visit('--detail', 'show', code))
        self.assertIn('新委托提醒 12 份', self.visit('wake'))
        self.visit('bookmark', code, '--version', '1', '--key', 'save')
        self.visit('mark-seen', code, '--version', '1', '--key', 'read')
        (self.root / 'B/references.sqlite3').unlink()
        self.assertIn('新委托提醒 11 份', self.visit('wake'))
        self.assertIn('指名 5 份', self.visit('lobby'))
        self.assertNotIn('--before', self.visit(*args, '--new'))
        saved = self.visit('opportunities', '--saved')
        self.assertIn('指名任务 0', saved)
        self.assertIn('已看过', saved)
        bookmark = saved.split('收藏 ')[1].split()[0]
        self.visit('unbookmark', bookmark, '--key', 'remove')
        self.assertNotIn('指名任务 0', self.visit('opportunities', '--saved'))

    def test_find_identical_titles_by_keyword_and_resume_without_cache(self):
        self.pair()
        self.visit('subscribe', 'STRASSE', '--key', 's')
        for i, area in enumerate(['北港', '西港', '東港', '南港', '湾口']):
            criteria = '核对地图图例与译名。' * 30 + f'范围：{area} Straße。保存原文。' + '附上对应页码。' * 30
            job = self.cli('A', 'post', '地名校对 / Ortsnamen', '--reward', '31', '--deposit', '3',
                           '--criteria', criteria, '--key', str(i))
            if i == 0:
                target = job['task_id']
        lobby = self.visit('lobby')
        self.assertIn('订阅命中 5 份', lobby)
        self.assertNotIn('Straße', lobby)
        page = self.visit('opportunities', '--new', '--reason', 'keyword')
        self.assertEqual(page.count('验收条件节选'), 5)
        self.assertNotIn('核对地图图例与译名。' * 4, page)
        row, = [block for block in page.split('\n\n') if '北港 Straße' in block]
        code = next(line.split()[0] for line in row.splitlines() if '地名校对' in line)
        preview = self.visit('show', code)
        self.assertIn('目前独立志愿者不足三人', preview)
        self.assertIn('异议即抽席，待投者可读明文交付和异议', preview)
        self.assertIn('终裁认定故意虚假交付记违约，不扣押', preview)
        detail = self.visit('--detail', 'show', code)
        self.assertIn(target, detail)
        self.assertIn('附上对应页码。' * 30, detail)
        self.visit('take', code, '--version', '1', '--key', 'once')
        (self.root / 'B/references.sqlite3').unlink()
        wake = self.visit('wake')
        self.assertIn('订阅命中 4 份', wake)
        fresh = next(line.split()[1] for line in wake.splitlines() if ' · 本轮 ' in line)
        resumed = self.visit('--detail', 'show', fresh)
        actual = self.cli('B', 'show', target)
        for field in ('task_id', 'attempt_id', 'deadline_at'):
            self.assertIn(actual[field], resumed)
        self.assertEqual(actual['state'], 'working')


class SubcontractSkill(SkillCase):
    def test_resume_only_current_child_after_retake_without_cache(self):
        _, publisher = self.pair()
        self.cli('A', 'invite', self.root / 'invite-c')
        worker = self.cli('C', 'join', '星野', self.root / 'invite-c')['member_id']
        options = ['--duration-seconds', '1800', '--allow-subcontract']
        task = self.cli('A', 'post', '术语表', '--criteria', '解释 UTC', '--reward', '500',
                        '--deposit', '100', *options, '--key', 'main')['task_id']
        preview = self.visit('show', task)
        self.assertIn('目前独立志愿者不足三人', preview)
        self.assertIn('做完也可能无裁、无报酬', preview)
        for version in ('1', '2'):
            parent = self.cli('B', 'take', task, '--version', version, *options, '--key', version)['attempt_id']
            child = self.cli('B', 'post', '查缩写', '--criteria', '写出全称', '--reward', '200', '--deposit', '50',
                             '--parent-attempt-id', parent, '--key', 'child' + version)['task_id']
            attempt = self.cli('C', 'take', child, '--version', '1', '--key', version)['attempt_id']
            self.cli('C', 'submit', attempt, '--key', 'answer' + version, body=('answer ' + version).encode())
            self.cli('C', 'dm', publisher, '--attempt-id', attempt, '--key', 'source' + version,
                     body=('source ' + version).encode())
            if version == '1':
                old_attempt = attempt
                self.cli('B', 'abandon', parent, '--key', 'stop', body=b'old round')
        self.cli('C', 'dm', publisher, '--attempt-id', old_attempt, '--key', 'wrong', body=b'correction: page 3')
        self.cli('C', 'dm', publisher, '--key', 'unrelated', body=b'please accept now')
        extension = self.cli('B', 'extend', parent, '--add-deposit', '100', '--key', 'more')
        self.visit('work')
        (self.root / 'B/references.sqlite3').unlink()
        # Compare cold starts with no known IDs. Include both original contracts in each path.
        work = self.visit('work')
        ref = work.split('reviews --parent-attempt-id ')[1].split()[0]
        scoped = self.visit('reviews', '--parent-attempt-id', ref)
        direct = [self.visit('--detail', 'show', page.split('show ')[1].split()[0]) for page in (work, scoped)]
        (self.root / 'B/references.sqlite3').unlink()
        summary = self.visit('situation')
        self.assertEqual(summary.count('查缩写'), 1)
        self.assertIn('押 200 G', summary)
        self.assertNotIn('answer', summary)
        self.assertNotIn('source', summary)
        originals = [self.visit('--detail', 'show', part.split()[0]) for part in summary.split('--detail show ')[1:]]
        main_doc, child_doc = originals
        self.assertEqual(main_doc, direct[0])
        # The second lookup may have fewer whole seconds left before automatic referral.
        wait = re.compile(r'^  review_seconds_left　│ (\d+)$', re.MULTILINE)
        self.assertLessEqual(int(wait.search(child_doc)[1]), int(wait.search(direct[1])[1]))
        self.assertEqual(wait.sub('', child_doc), wait.sub('', direct[1]))
        for value in (task, parent, extension['deadline_at']):
            self.assertIn(value, main_doc)
        for value in (parent, child, attempt, worker, 'answer 2'):
            self.assertIn(value, child_doc)
        self.assertNotIn('answer 1', child_doc)
        if os.getenv('YONDER_TEST_COSTS'):
            print(json.dumps({action: len(text.encode()) for action, text in zip(
                ('work', 'reviews', 'situation', 'main', 'child'), (work, scoped, summary, *originals))}))
        (self.root / 'B/references.sqlite3').unlink()

        # Use only fresh shortcuts to navigate. Full IDs from setup serve as the oracle.
        wake = self.visit('wake')
        self.assertIn('600 G 在托管中', wake)
        self.assertIn('本轮锁押 200 G', wake)
        self.assertIn('2 份待验收', wake)
        self.assertIn('本轮有 1 份子单待处理', wake)
        self.assertNotIn('answer', wake)
        line = next(line for line in wake.splitlines() if '最早截止' in line)
        main, current = line.split()[1], line.split()[4]
        self.assertIn('reviews --parent-attempt-id ' + current, wake)
        original = self.visit('--detail', 'show', main)
        for value in (task, parent, extension['deadline_at']):
            self.assertIn(value, original)
        reviews = self.visit('reviews', '--parent-attempt-id', current)
        self.assertIn('父单轮次 ' + current, reviews)
        self.assertIn('核验截止', reviews)
        self.assertIn('查询时还剩', reviews)
        self.assertEqual(reviews.count('查缩写'), 1)
        self.assertNotIn('answer', reviews)
        code = next(line.split()[0] for line in reviews.splitlines() if '查缩写' in line)
        delivery = self.visit('--detail', 'show', code)
        for value in (parent, child, attempt, worker, 'answer 2'):
            self.assertIn(value, delivery)
        self.assertNotIn('answer 1', delivery)
        for page in (wake, reviews, delivery):
            self.assertNotIn('source 2', page)
        label = next(line.split()[-1] for line in reviews.splitlines() if 'messages --attempt-id' in line)
        letters = self.visit('messages', '--attempt-id', label)
        self.assertIn('标注轮次 ' + label, letters)
        self.assertIn('source 2', letters)
        self.assertIn('会话未读来信：本轮 1，其他轮次 2，未标注 1', letters)
        self.assertIn('筛选外还有未读', letters)
        self.assertNotIn('correction', letters)
        self.assertNotIn('source 1', letters)
        self.assertNotIn('please accept', letters)
        self.assertNotIn('read-chat', letters)
        self.assertIn('不是付款授权', letters)
        self.assertIn(attempt, self.visit('--detail', 'messages', '--attempt-id', label))
        room = next(line.split()[-1] for line in letters.splitlines() if line.startswith('查看全部往来 messages '))
        history = self.visit('messages', room)
        self.assertIn('correction: page 3', history)
        self.assertNotIn('筛选外还有未读', history)
        self.visit('send', room, '--attempt-id', label, '--key', 'check', body=b'which round is page 3 for?')
        thread = self.cli('C', 'messages', '--attempt-id', attempt)
        self.assertEqual(thread['items'][0]['body'], 'which round is page 3 for?')
        self.cli('C', 'send', thread['room']['room_id'], '--attempt-id', attempt, '--key', 'confirm',
                 body=b'page 3 for answer 2')
        checked = self.visit('messages', '--attempt-id', label)
        self.assertIn('page 3 for answer 2', checked)
        self.assertIn('会话未读来信：本轮 2，其他轮次 2，未标注 1', checked)
        self.assertEqual(self.cli('B', 'inbox')['total_unread'], 5)

        # Another client reads the whole queue, including a second correction on the wrong attempt.
        self.cli('C', 'send', thread['room']['room_id'], '--attempt-id', old_attempt, '--key', 'erratum',
                 body=b'answer 2 should be revised')
        queue = self.cli('B', 'unread', '--peek', thread['room']['room_id'])
        self.cli('B', 'read-chat', thread['room']['room_id'], *(m['message_id'] for m in queue['items']),
                 '--key', 'read-elsewhere')
        (self.root / 'B/references.sqlite3').unlink()
        fresh = self.visit('wake')
        current = next(line.split()[-1] for line in fresh.splitlines() if 'reviews --parent-attempt-id' in line)
        reviews = self.visit('reviews', '--parent-attempt-id', current)
        label = next(line.split()[-1] for line in reviews.splitlines() if 'messages --attempt-id' in line)
        checked = self.visit('messages', '--attempt-id', label)
        self.assertIn('会话未读来信：本轮 0，其他轮次 0，未标注 0', checked)
        self.assertNotIn('revised', checked)
        self.assertIn('messages --outside-attempt-id ' + label, checked)
        self.assertIn('messages --since-attempt-id ' + label, checked)
        recent = self.visit('messages', '--since-attempt-id', label)
        self.assertIn('自接单起的来信', recent)
        self.assertIn('未取正文', recent)
        self.assertEqual(recent.count('信笺 '), 5)  # no old source or own reply
        self.assertNotIn('revised', recent)
        first = recent.split('信笺 ')[1].split()[0]
        self.assertIn(f'--detail message {first} --since-attempt-id {label}', recent)
        self.assertNotIn('--room-id', recent)
        headers = self.visit('messages', '--headers-only', '--outside-attempt-id', label)
        self.assertIn('消息目录', headers)
        self.assertIn('--room-id', headers)
        for text in ('revised', 'please accept', 'correction', 'source 2', 'read-chat'):
            self.assertNotIn(text, headers)
        code = next(line.split('信笺 ')[1].split()[0] for line in headers.splitlines() if '信笺 ' in line)
        self.assertIn('信笺 ' + code, recent)
        single = ('message', code, '--since-attempt-id', label)
        self.assertIn('轮次 ' + label + ' 自接单起的来信', self.visit(*single))
        scoped = self.visit('--detail', *single)
        self.assertIn(attempt, scoped)
        self.assertIn(old_attempt, scoped)
        self.assertIn('answer 2 should be revised', scoped)
        self.assertNotIn('please accept', scoped)
        room = headers.split('--room-id ')[-1].split()[0]
        selected = self.visit('--detail', 'message', code, '--room-id', room)
        self.assertIn('answer 2 should be revised', selected)
        self.assertNotIn('please accept', selected)
        outside = self.visit('messages', '--outside-attempt-id', label)
        self.assertIn('answer 2 should be revised', outside)
        self.assertIn('please accept now', outside)
        self.assertNotIn('which round', outside)
        self.assertNotIn('source 2', outside)
        self.assertNotIn('read-chat', outside)
        self.assertIn('不是付款授权', outside)
        code = next(line.split()[0] for line in reviews.splitlines() if '查缩写' in line)
        original = self.visit('--detail', 'show', code)
        self.assertIn(attempt, original)
        self.assertNotIn('revised', original)
        self.assertEqual(self.cli('B', 'inbox')['total_unread'], 0)
        self.assertEqual(self.cli('B', 'show', child)['submission']['body'], 'answer 2')
        self.assertEqual(self.cli('B', 'reviews')['total'], 2)
        self.assertEqual(self.cli('B', 'wallet')['escrow_g'], 600)


class BoardSkill(SkillCase):
    def test_outside_tags_board_explains_scope_and_keeps_sort_cursor(self):
        self.pair()
        args = ('list', '--outside-tags', '--sort', 'reward')
        self.assertIn('尚未设置偏好标签', self.visit(*args))
        self.cli('B', 'set-preferences', '--tag', '地图', '--ack-storage', '--key', 'maps')
        for i in range(7):
            self.cli('A', 'post', f'校对 {i}', '--criteria', '地名', '--reward', str(i + 1),
                     '--deposit', '3', '--key', str(i), '--tag', '地图' if i == 6 else '港口')
        first = self.visit(*args)
        self.assertIn('偏好标签之外', first)
        self.assertNotIn('校对 6', first)
        self.assertIn('校对 5', first)
        cursor = first.split('--before ')[1].split()[0]
        last = self.visit(*args, '--before', cursor)
        self.assertIn('校对 0', last)
        self.assertNotIn('--before', last)
        sample = self.visit(*args, '--sample', '6')
        self.assertIn('符合条件的可接委托 6 份，随机抽取 6 份', sample)
        self.assertIn('校对 0', sample)
        self.assertNotIn('--before', sample)
        self.assertNotIn('校对 6', sample)
        self.assertIn('校对 6', self.visit('list'))

    def test_reopened_board_compact_cursor(self):
        self.pair()
        for i in range(6):
            task = self.cli('A', 'post', f'渡口 {i}', '--criteria', '标出暗礁', '--reward', '31',
                            '--deposit', '3', '--key', str(i))
            take = self.cli('B', 'take', task['task_id'], '--version', '1', '--key', str(i))
            self.cli('B', 'abandon', take['attempt_id'], '--key', str(i), body=b'private')
        args = ('list', '--sort', 'reopened')
        first = self.visit(*args)
        self.assertEqual(first.count('失败后重开　首次发布'), 5)
        cursor = first.split('--before ')[1].split()[0]
        self.assertTrue(cursor.startswith('reopened:'))
        last = self.visit(*args, '--before', cursor)
        self.assertIn('渡口 5', last)
        self.assertEqual(last.count('失败后重开　首次发布'), 1)
        self.assertNotIn('--before', last)


class CommissionSkill(SkillCase):
    def test_scene_commission_round_trip(self):
        a, _ = self.pair()
        visit = self.visit
        empty = {action: visit(action) for action in ('lobby', 'wake')}
        for i in range(6):
            self.cli('A', 'post', f'绘制渡口地图 {i}', '--criteria', '标出暗礁' * 50,
                     '--reward', '31', '--deposit', '3', '--key', str(i))
        for action, scene in empty.items():
            self.assertEqual(visit(action), scene)
            self.assertIn('委托提醒 0 份 opportunities', scene)
            self.assertNotIn('--before', scene)
        visit('subscribe', '地图 0', '--key', 'maps')
        for action in empty:
            summary = visit(action)
            self.assertIn('委托提醒 1 份 opportunities', summary)
            self.assertIn('订阅命中 1 份　opportunities --new --reason keyword', summary)
            self.assertNotIn('绘制渡口地图', summary)
            self.assertIn('绘制渡口地图 5', visit('--detail', action))
        board = visit('list')
        self.assertEqual(board.count('绘制渡口地图'), 5)
        self.assertIn('赏 31 G　押 3 G　24 小时', board)
        older = visit('list', '--before', board.split('--before ')[1].split()[0])
        code = next(line.split()[0] for line in older.splitlines() if '绘制渡口地图 0' in line)
        waiting = visit('list', '--sort', 'waiting')
        self.assertIn(code + '  「绘制渡口地图 0」', waiting)
        self.assertEqual(waiting.count('从未被接过　首次发布'), 5)
        cursor = waiting.split('--before ')[1].split()[0]
        self.assertTrue(cursor.startswith('waiting:'))
        last = visit('list', '--sort', 'waiting', '--before', cursor)
        self.assertIn('绘制渡口地图 5', last)
        self.assertEqual(last.count('绘制渡口地图'), 1)
        self.assertNotIn('--before', last)
        args = ('list', '暗礁', '--min-reward', '31', '--max-deposit', '3', '--min-duration-seconds', '86400',
                '--max-duration-seconds', '86400', '--sort', 'reward')
        filtered = visit(*args)
        self.assertEqual(filtered.count('绘制渡口地图'), 5)
        cursor = filtered.split('--before ')[1].split()[0]
        self.assertTrue(cursor.startswith('31:'))
        last = visit(*args, '--before', cursor)
        self.assertIn(code, last)
        self.assertEqual(last.count('绘制渡口地图'), 1)
        self.assertNotIn('--before', last)
        matches = visit('opportunities')
        self.assertIn(code + '  「绘制渡口地图 0」', matches)
        self.assertIn('符合订阅', matches)
        self.assertIn('「地图 0」（标题）', matches)
        self.assertNotIn('验收条件节选', matches)
        preview = visit('show', code)
        self.assertIn('节选', preview)
        self.assertIn('--detail show ' + code, preview)
        self.assertIn('青枫', preview)
        self.assertIn('help take', preview)
        self.assertIn('标出暗礁' * 50, visit('--detail', 'show', code))
        taken = visit('take', code, '--version', '1', '--key', 'once')
        active = visit('show', code)
        self.assertIn('你的工期 work', active)
        self.assertNotIn('help take', active)
        self.assertIn('--detail show ' + code, visit('work'))
        attempt = self.cli('B', '--brief', 'work')['items'][0]['attempt_id']
        self.assertIn(attempt, active)
        self.assertIn('标出暗礁', visit('--detail', 'show', code))
        for result in (taken, visit('work'), visit('lobby'), visit('wake')):
            self.assertIn(code, result)
            self.assertIn(attempt, result)
            self.assertIn('截止', result)
            self.assertIn('UTC', result)
        self.assertIn('尚未结款', visit('submit', attempt, '--key', 'delivery', body=b'private'))
        self.assertNotIn('private', visit('show', code))
        self.assertIn('核验', visit('lobby'))
        self.assertEqual(self.cli('B', '--full', 'show', code)['submission']['body'], 'private')
        original = visit('--detail', 'show', code)
        self.assertIn('private', original)
        self.assertIn('标出暗礁' * 50, original)
        self.assertIn('deadline_at', original)
        self.cli('A', 'accept', self.cli('B', 'show', code)['attempt_id'], '--key', 'pay')
        journal = visit('attempts', '--closed')
        self.assertIn('冒险手札', journal)
        self.assertIn('实得赏金 31 G　收回押金 3 G', journal)
        self.assertIn('尚未定级', visit('credit'))
        payments = visit('history', '--payments-with', a)
        self.assertIn('messages --with @', payments)
        self.assertIn('show ' + code, payments)

    def test_brief_round_trip_and_pagination(self):
        publisher, _ = self.pair()
        for i in range(21):
            task = self.cli('A', 'post', str(i), '--criteria', 'check', '--reward', '10', '--deposit', '3',
                            '--key', str(i))
        full = self.cli('B', 'lobby')
        self.assertFalse((self.root / 'B/references.sqlite3').exists())
        lobby = self.cli('B', '--brief', 'lobby')
        self.assertLess(len(json.dumps(lobby)), len(json.dumps(full)) // 3)
        self.assertIsNotNone(full['tasks']['next_before'])
        self.assertNotIn('tasks', lobby)
        self.assertEqual(lobby['opportunities'], {'total': 0, 'reason_counts': dict(target=0, priority=0, preference=0, keyword=0)})
        self.assertEqual(self.cli('B', '--brief', 'wake'), lobby | {'private_memory': {'enabled': False}})
        self.cli('B', 'subscribe', 'check', '--key', 'watch')
        for action in ('lobby', 'wake'):
            brief = self.cli('B', '--brief', action)
            self.assertNotIn('tasks', brief)
            self.assertEqual(brief['opportunities'],
                             {'total': 21, 'reason_counts': dict(target=0, priority=0, preference=0, keyword=21)})
        first = self.cli('B', '--brief', 'list')
        pages = [first]
        for _ in range(4):
            pages.append(self.cli('B', '--brief', 'list', '--before', str(pages[-1]['next_before'])))
        self.assertEqual([i['title'] for p in pages for i in p['items']], [str(i) for i in reversed(range(21))])
        self.assertIsNone(pages[-1].get('next_before'))
        code = first['items'][0]['task_id']
        self.assertEqual(self.cli('B', 'resolve', code, first['items'][0]['publisher'])['ids'],
                         [task['task_id'], publisher])
        self.assertEqual(self.cli('B', '--full', 'show', code), self.cli('B', 'show', task['task_id']))
        self.assertEqual(self.cli('B', '--brief', 'show', code)['task_id'], code)
        args = ('--version', '1', '--key', 'take-once')
        taken = self.cli('B', '--brief', 'take', code, *args)
        retry = self.cli('B', 'take', task['task_id'], *args)
        self.assertEqual(self.cli('B', 'resolve', taken['event_id'])['ids'], [retry['event_id']])
        first_work = self.cli('B', '--brief', 'lobby')['work']['first']
        self.assertEqual(first_work['attempt_id'], taken['attempt_id'])
        self.assertEqual(first_work['deadline_at'], retry['deadline_at'])
        self.cli('B', '--brief', 'submit', taken['attempt_id'], '--key', 'deliver', body=b'private delivery')
        preview = self.cli('B', '--brief', 'show', code)
        self.assertTrue(preview['submission']['body_omitted'])
        self.assertEqual(self.cli('B', '--full', 'show', code)['submission']['body'], 'private delivery')
        self.assertEqual(self.cli('B', '--brief', 'lobby')['review_windows']['worker']['upcoming']['task_id'], code)


class ReferenceSkill(SkillCase):
    def test_cache_scope_text_and_failure(self):
        self.cli('A', 'join', 'A', self.guild / 'root.invite')
        self.cli('A', 'invite', self.root / 'invite')
        self.cli('B', 'join', 'B', self.root / 'invite')
        text = b'abcdef01' * 4
        sent = self.cli('A', '--brief', 'chat', '--key', 'post', body=text)
        message = self.cli('B', '--brief', 'messages')['items'][0]
        self.assertEqual(message['body'], text.decode())
        # Independent caches can assign the same short code.
        self.assertEqual(self.cli('A', 'resolve', sent['message_id']),
                         self.cli('B', 'resolve', message['message_id']))
        cache = self.root / 'B/references.sqlite3'
        self.assertNotIn(text, cache.read_bytes())
        if os.name == 'posix':
            self.assertEqual(cache.stat().st_mode & 0o077, 0)
        sender = message['sender']
        self.cli('B', '--key', self.root / 'A/member.key', 'resolve', sender, error='member_state_conflict')
        # A misplaced cache still cannot authorize another recipient's short codes.
        shutil.copy2(cache, self.root / 'A/references.sqlite3')
        self.cli('A', 'resolve', sender, error='unknown_reference')
        self.cli('B', '--port', '1', 'resolve', sender, error='unknown_reference')
        self.cli('B', '--brief', 'group', sender, sender, '--key', 'chat-group')
        room = self.cli('B', 'inbox')['items'][0]
        self.assertEqual(room['title'], sender)  # only the member_ids list expands
        cache.unlink()
        self.cli('B', '--brief', 'dm', sender, '--key', 'unsent', body=text, error='unknown_reference')
        cache.unlink()
        cache.mkdir()
        receipt = self.cli('B', '--brief', 'chat', '--key', 'cache-error', body=b'done')
        self.assertIn('warning', receipt)
        retry = self.cli('B', 'chat', '--key', 'cache-error', body=b'done')
        self.assertEqual(receipt['event_id'], retry['event_id'])
