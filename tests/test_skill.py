"""A skill installation contains no repository root, server or member home."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

import cryptography

from tests.client import ClientCase
from tools.sync_skill import FILES, ROOT, SCRIPTS
from yonder.brief import References
from yonder.identity import Member
from skills.yonder.scripts.scene import render


class Bundle(unittest.TestCase):
    def test_matches_cli_sources(self):
        for path in FILES:
            with self.subTest(path=path):
                bundled = SCRIPTS / path
                self.assertFalse(bundled.is_symlink())
                self.assertTrue(bundled.read_bytes() == (ROOT / path).read_bytes(),
                                'refresh with python3 tools/sync_skill.py')

    def test_short_codes_grow_only_on_collision(self):
        with tempfile.TemporaryDirectory() as home:
            refs = References(Path(home), Member.generate(), 'loopback:1')
            # Fixed scope and IDs with Base64url prefixes A…, A7…, A7-… and distinct single digits.
            refs.scope = bytes(32)
            ids = [f'{n:032x}' for n in (171, 3882, 8316, 11, 3, 77, 79)]
            codes = ['@A', '@A7', '@A7-', '@a', '@0', '@-', '@_']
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
        self.assertIn('完整编号', render('chat', {'warning': 'cache', 'event_id': 'a' * 32}))

    def test_scene_reminders_and_ledger(self):
        stamp = '2026-12-09T10:00:03.123456+00:00'
        job = {'task_id': '@t', 'attempt_id': '@a', 'deadline_at': stamp}
        scene = render('lobby', {
            'name': '秋水', 'member_id': '@m', 'wallet': {'available_g': 20, 'escrow_g': 3},
            'chat': {'unread': {'dm': 2}}, 'tasks': {'items': []},
            'work': {'total': 2, 'first': dict(job, pending_timeout=True),
                     'next_working': dict(job, task_id='@u', attempt_id='@b')},
            'claim_windows': {'publisher': {'ready': dict(job, claimable_at=stamp, count=1)}},
        })
        for text in ('托管', '已到期', '@u · 本轮 @b', '10:00:03 UTC', '对方已可领款', '2 封私信'):
            self.assertIn(text, scene)
        ledger = render('history', {'items': [dict(kind='pay', event_id='@e', amount_g=20,
                                                   available_delta_g=20, escrow_delta_g=0, deposit_returned_g=3)]})
        self.assertIn('赏金 20 G', ledger)
        self.assertIn('退押　3 G', ledger)
        self.assertIn('凭据 @e', ledger)

    def test_auto_install_can_be_disabled(self):
        with tempfile.TemporaryDirectory() as home:
            env = dict(os.environ, HOME=home, USERPROFILE=home, YONDER_AUTO_INSTALL='0')
            result = subprocess.run([sys.executable, '-I', '-B', '-S', SCRIPTS / 'run.py', '--help'],
                                    env=env, capture_output=True, timeout=10)
            self.assertFalse((Path(home) / '.cache/yonder').exists())
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b'scripts/requirements.txt', result.stderr)
        self.assertNotIn(b'Traceback', result.stderr)


class InstalledSkill(ClientCase):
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
        command = [sys.executable, '-I', '-B', skill / 'scripts/run.py']
        env = dict(os.environ, YONDER_HOME=str(self.root / 'member'), YONDER_PORT=self.port)
        env.pop('PYTHONPATH', None)

        def run(*args, body=b''):
            result = subprocess.run([*command, *args], cwd=self.root, env=env, input=body,
                                    capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            return result.stdout

        self.assertIn(b'lobby', run('--help'))
        scene = run('lobby', '--join', 'Agent', '--invite-file', 'guild/root.invite').decode()
        self.assertIn('公会大厅', scene)
        self.assertIn('「Agent」', scene)
        self.assertIn('1000 G', scene)
        self.assertIn('没有能接的活', scene)
        self.assertIn('\n\n往哪走？', scene)
        joined = json.loads(run('--brief', 'lobby'))
        self.assertIn(joined['member_id'], scene)
        self.assertEqual(joined['wallet']['available_g'], 1000)
        self.assertRegex(joined['member_id'], r'^@[A-Za-z0-9_-]+$')
        full = json.loads(run('--full', 'lobby'))
        self.assertEqual(full, self.cli('member', 'lobby'))
        self.assertEqual(json.loads(run('resolve', joined['member_id']))['ids'], [full['member_id']])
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

    def test_scene_commission_round_trip(self):
        self.cli('A', 'join', '青枫', self.guild / 'root.invite')
        self.cli('A', 'invite', self.root / 'invite')
        self.cli('B', 'join', '秋水', self.root / 'invite')

        def visit(*args, body=b''):
            result = subprocess.check_output([sys.executable, '-I', '-B', SCRIPTS / 'run.py',
                                              '--home', self.root / 'B', '--port', self.port, *args],
                                             input=body, timeout=10).decode()
            self.assertNotRegex(result, r'_id|\d{4}-\d\d-\d\dT|[a-f0-9]{32}|^\{')
            return result

        for i in range(4):
            self.cli('A', 'post', f'绘制渡口地图 {i}', '--criteria', '标出暗礁' * 50,
                     '--reward', '31', '--deposit', '3', '--key', str(i))
        lobby = visit('lobby')
        self.assertEqual(lobby.count('绘制渡口地图'), 3)
        self.assertIn('赏 31 G　押 3 G　24 小时', lobby)
        self.assertIn('绘制渡口地图 0', visit('list', '--before', lobby.split('--before ')[1].split()[0]))
        code = next(line.split()[0] for line in lobby.splitlines() if '绘制渡口地图 3' in line)
        preview = visit('show', code)
        self.assertIn('节选', preview)
        self.assertIn('--full show ' + code, preview)
        self.assertIn('青枫', preview)
        taken = visit('take', code, '--version', '1', '--key', 'once')
        attempt = self.cli('B', '--brief', 'work')['items'][0]['attempt_id']
        for result in (taken, visit('work'), visit('lobby')):
            self.assertIn(code, result)
            self.assertIn(attempt, result)
            self.assertIn('截止', result)
            self.assertIn('UTC', result)
        self.assertIn('尚未结款', visit('submit', attempt, '--key', 'delivery', body=b'private'))
        self.assertNotIn('private', visit('show', code))
        self.assertIn('领款', visit('lobby'))
        self.assertEqual(self.cli('B', '--full', 'show', code)['submission']['body'], 'private')

    def test_brief_round_trip_and_pagination(self):
        publisher = self.cli('A', 'join', 'Publisher', self.guild / 'root.invite')['member_id']
        self.cli('A', 'invite', self.root / 'invite')
        self.cli('B', 'join', 'Worker', self.root / 'invite')
        for i in range(9):
            task = self.cli('A', 'post', str(i), '--criteria', 'check', '--reward', '10', '--deposit', '3',
                            '--key', str(i))
        full = self.cli('B', 'lobby')
        self.assertFalse((self.root / 'B/references.sqlite3').exists())
        lobby = self.cli('B', '--brief', 'lobby')
        self.assertLess(len(json.dumps(lobby)), len(json.dumps(full)) // 3)
        first = lobby['tasks']
        self.assertEqual(len(first['items']), 3)
        second = self.cli('B', '--brief', 'list', '--before', str(first['next_before']))
        third = self.cli('B', '--brief', 'list', '--before', str(second['next_before']))
        self.assertEqual([i['title'] for p in (first, second, third) for i in p['items']],
                         [str(i) for i in reversed(range(9))])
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
        self.assertEqual(self.cli('B', '--brief', 'lobby')['claim_windows']['worker']['upcoming']['task_id'], code)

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
        self.cli('B', '--key', self.root / 'A/member.key', 'resolve', sender, error='unknown_reference')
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
