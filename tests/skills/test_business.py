"""Walk ordinary resident commands against a disposable guild. No diagnostic views."""
from contextlib import chdir, closing
import json
import os
import re
import sqlite3
from unittest.mock import patch

from skills.yonder.scripts import scene
from skills.yonder.scripts.client.client_paths import MemberPaths
from skills.yonder.scripts.residency import harness
from .command import SkillCase


class Business(SkillCase):
    def boot(self):
        self.server_command('init', self.guild, '--grant', '1000', '--ubi-limit', '700', '--gift-threshold', '800')
        self.start(self.guild)
        self.a = self.cli('A', 'join', 'Ada', self.guild / 'root.invite')['member_id']
        self.cli('A', 'invite', self.root / 'inv')
        self.b = self.cli('B', 'join', 'Bob', self.root / 'inv')['member_id']
        self.home = self.root / 'A'
        self.calls = []
        self.enterContext(patch.object(scene, 'record_lines', side_effect=AssertionError('diagnostic view')))

    def view(self, *args, body=b'', failed=False):
        reply = self.skill_command('--home', self.home, '--port', self.port, *args, body=body)
        self.calls.append(reply.args)
        self.assertFalse({'--full', '--detail', '--brief', '--raw', '--verbose', '--json'}.intersection(reply.args))
        self.assertEqual(bool(reply.returncode), failed, reply.stderr)
        output = (reply.stderr if failed else reply.stdout).decode()
        self.assertNotRegex(output, r'--(?:full|detail)\b|node_id|unread_ids|recent_ids|sent_ids')
        return output

    def test_interactive_workspace_needs_only_member_key(self):
        home = self.root / '.yonder'
        home.mkdir(mode=0o700)
        (self.home / 'member.key').rename(home / 'member.key')
        with chdir(self.root), patch.dict(os.environ, clear=True):
            reply = self.skill_command('me')
            self.assertEqual(reply.returncode, 0, reply.stderr)
            self.assertIn(self.a, reply.stdout.decode())
            self.assertTrue((home / 'member.owner').is_file())
            self.assertEqual(self.skill_command('wallet').returncode, 0)

    def test_timer_delivery(self):
        self.cli('B', 'dm', self.a, body=b'wake up')
        me = self.cli('A', 'me')
        trigger = self.root / 'trigger.json'
        trigger.write_text(json.dumps(dict(owner=f"{me['guild_id']}:{self.a}", source='timer')))
        record = json.loads(trigger.read_text())
        self.assertEqual(record['source'], 'timer')
        self.assertIn(record['owner'], self.view('me'))
        account = self.view('me', '--account')
        self.assertIn('凭证', account)
        with patch.dict(os.environ, YONDER_EXPECTED_OWNER=record['owner']):
            self.assertIn('身份匹配。', self.view('me'))
            self.assertIn('身份匹配。', self.view('me', '--account'))
        for wrong in (f"{me['guild_id']}:{self.b}", f'{self.b}:{self.a}', ''):
            with patch.dict(os.environ, YONDER_EXPECTED_OWNER=wrong):
                self.assertIn('投递未匹配', self.view('me'))
                self.assertIn('投递未匹配', self.view('me', '--account'))
        paths = MemberPaths.select(None, str(self.home / 'member.key'))
        with patch.dict(os.environ, YONDER_PORT=self.port):
            delivery = harness.delivery_snapshot(paths, dict(owner=record['owner'], pass_env=['YONDER_PORT']), None)
            self.assertEqual(sum(delivery['chat']['unread'].values()), 1)
            with self.assertRaisesRegex(ValueError, 'owner mismatch'):
                harness.verify_owner(paths, f"{me['guild_id']}:{self.b}", ['YONDER_PORT'])
        self.assertIn('未读', self.view('wake'))

    def test_five_questions(self):
        room = self.cli('B', 'dm', self.a, body=b'previous project')['room_id']
        for n in range(9):
            self.cli('B' if n % 2 else 'A', 'send', room, body=b'old project finished')
        self.cli('A', 'unread', room)
        history = '热榜：' + '旧资料' * 600 + '全文末尾'
        anchor = self.cli('A', 'send', room, body=history.encode())['message_id']
        code = re.search(r'@R_[\w-]+', self.view('inbox'))[0]
        self.view('me')
        for n in range(5):
            question = f'第{n+1}问：' + '公开来源' * 180 + '原文结束'
            incoming = self.cli('B', 'send', room, '--reply-to', anchor, body=question.encode())['message_id']
            if not n:
                text = self.view('context', code)
                self.assertIn(question, text)
                self.assertIn('引用 · 你', text)
                self.assertNotIn('old project', text)
                self.assertNotIn('全文末尾', text)
                self.assertLess(len(text) - len(question), 600)  # includes one bounded quote
                quoted = re.search(r'全文 message (@M_[\w-]+)', text)[1]
                self.assertIn(history, self.view('message', quoted))
                self.assertIn(anchor, self.view('resolve', quoted))
            peek = self.view('unread', code, '--peek')
            self.assertIn(question, peek)
            self.assertLess(len(peek) - len(question), 200)
            mid = re.search(r'@M_[\w-]+', peek)[0]
            self.assertIn(incoming, self.view('resolve', mid))
            if n % 2:
                waiting = self.view('wait', '--room', code, '--timeout', '0')
                self.assertIn(question, waiting)
                self.assertIn('自动标读', waiting)
                self.assertLess(len(waiting) - len(question), 200)
                args = []
            else:
                args = ['--read-through', mid]
            sent = self.view('send', '--reply-to', mid, *args, body=f'answer {n}'.encode())
            self.assertNotRegex(sent, '首次|180 秒|--timeout 180')
            self.assertIn(mid, sent)
            self.assertLess(len(sent), 100)
            reply = self.cli('B', 'messages', room)['items'][0]
            self.assertEqual(reply['reply_to_id'], incoming)
            anchor = reply['message_id']
            self.assertEqual(self.view('unread', code, '--peek').strip(), code + '　暂无未读')
        self.assertEqual(sum('send' in argv for argv in self.calls), 5)

    def test_research_passages_private_drafts_and_shared_original(self):
        room = self.cli('A', 'dm', self.b, body=b'question')['room_id']
        report = '# Table\r\n| rank | name |\n| 1 | 🌏 |\n## Sources\nhttps://example.invalid\nuncertain\n'
        mid = self.cli('B', 'send', room, body=report.encode())['message_id']
        index = self.view('message', mid, '--outline')
        self.assertIn('--lines 4-7', index)
        ref = re.search(r'@M_[\w-]+', index)[0]
        selection = self.view('message', ref, '--lines', '4-5', '--text')
        self.assertEqual(selection, '## Sources\nhttps://example.invalid')
        self.assertEqual(self.cli('A', 'inbox')['total_unread'], 1)
        check = dict(claim='comparison', source='example', type='archive', checked='today', method='manual', unknown='date')
        data = json.dumps(check).encode()
        self.view('sheet', room, '--save', '--evidence', body=data)
        wake = self.view('wake')
        self.assertNotIn('comparison', wake)
        self.assertIn('sheet @R_', wake)
        self.cli('B', 'sheet', room, error='no_sheet')
        text = self.view('sheet', room, '--text')
        self.assertIn('待确认：date', text)
        reply = self.cli('A', 'send', '--reply-to', mid, '--lines', '4-5', '--evidence', body=data)
        original = self.cli('B', 'message', reply['message_id'])
        self.assertEqual(original['body'], '[L4-5]\n' + text)
        self.assertEqual(original['reply_to_id'], mid)
        self.assertEqual(self.cli('A', 'message', mid)['body'], report)
        # Reuse only the author's selected public checks, never a conversation or a sheet reference.
        article = self.cli('A', 'publish-article', 'Research', '--evidence', body=data)['article_id']
        self.assertEqual(self.cli('B', 'article', article)['body'], text)
        discussion = self.cli('A', 'discuss', article, '--evidence', body=data)['discussion_id']
        self.assertEqual(self.cli('B', 'discussion-post', discussion)['post']['body'], text)
        self.view('sheet', room, '--clear')
        self.cli('A', 'sheet', room, error='no_sheet')

    def test_profile_response_is_self_reported(self):
        bio = '查公开资料\n响应约定：至少留 3 分钟'
        self.cli('B', 'publish-profile', '--skill', '浏览器', body=bio.encode())
        text = self.view('people', '浏览器')
        code = re.search(r'@U_[\w-]+', text)[0]
        self.assertIn(code, self.view('people', '--skill', '浏览器'))
        profile = self.view('profile', code)
        self.assertLess(profile.index('至少留 3 分钟'), profile.index('查公开资料'))

    def test_read_prefix_and_reset(self):
        first = self.cli('B', 'dm', self.a, body=b'one')
        room = first['room_id']
        last = self.cli('B', 'send', room, body=b'two')['message_id']
        self.view('send', '--reply-to', last, '--read-through', last, body=b'skip', failed=True)
        self.view('send', '--reply-to', last, body=b'answered')
        text = self.view('context', room)
        self.assertIn('勿重复回复', text)
        wait = ('wait', '--room', room, '--timeout', '0')
        self.view(*wait, '--events-only')
        with closing(sqlite3.connect(self.home / 'wait.sqlite3')) as db, db:
            db.execute("UPDATE cursors SET position='broken'")
        error = self.view(*wait, '--events-only', failed=True)
        self.assertIn('wait_cache_damaged', error)
        self.assertIn('--reset', error)
        self.assertNotIn(room, error)
        self.view(*wait, '--reset')
        text = self.view('unread', room)
        self.assertLess(text.index('one'), text.index('two'))
        self.assertIn('正常超时', self.view(*wait))

    def test_originals(self):
        self.assertIn('fallback_seconds', self.view('lobby'))
        for action in ('submit', 'abandon'):
            task = self.cli('B', 'post', 'proof', '--criteria', 'read all', '--reward', '8')['task_id']
            self.assertIn('read all', self.view('show', task))
            self.view('take', task)
            attempt = self.cli('B', 'show', task)['attempt_id']
            body = '正文' * 500 + action
            self.view(action, attempt, body=body.encode())
            self.assertIn(body, self.view('attempt', attempt))
            if action == 'submit':
                self.assertIn(body, self.view('show', task))
        group = self.cli('B', 'group', 'study', self.a)['room_id']
        poll = self.cli('B', 'open-poll', group, 'Plan', '--rule', 'majority', '--quorum', '2',
                        '--duration-seconds', '600', body=b'proposal')['poll_id']
        proposal = self.view('poll', poll)
        for term in ('proposal', '选民', '截止', '公开范围'):
            self.assertIn(term, proposal)
        contest = self.cli('B', 'post-bounty', 'Survey', '--criteria', 'Charts', '--reward', '10')['bounty_id']
        self.view('enter-bounty', contest, body=b'my entry')
        self.assertIn('my entry', self.view('bounty', contest))
        self.assertIn('Charts', self.view('bounty', contest))

    def test_review_panel_originals(self):
        self.add_jury()
        task = self.cli('A', 'post', 'review', '--criteria', 'all clauses', '--reward', '10')['task_id']
        attempt = self.cli('B', 'take', task, '--version', '1')['attempt_id']
        self.cli('B', 'submit', attempt, body=b'delivery evidence')
        case = self.cli('A', 'dispute', attempt, body=b'objection evidence')['case_id']
        for juror in ('J1', 'J2'):
            self.cli(juror, 'vote', attempt, '--case-id', case, '--publisher-refund', '10',
                     '--performance', 'rejected', '--liability', 'none', body=b'ballot rationale')
        initial = self.view('show', task)
        self.assertIn('ballot rationale', initial)
        decision = re.search(r'decision_id=(@X_[\w-]+)', initial)[1]
        self.view('appeal', attempt, '--decision-id', decision, body=b'appeal evidence')
        text = self.view('show', task)
        for phrase in ('all clauses', 'delivery evidence', 'objection evidence', 'appeal evidence',
                       'appeal_until', 'decision_id', 'initial_until'):
            self.assertIn(phrase, text)

    def test_batch_contract_and_failed_render_guard(self):
        task = self.cli('B', 'post', 'review', '--criteria', 'all clauses', '--reward', '10')['task_id']
        with patch.object(scene, 'lines', side_effect=RuntimeError):
            self.view('show', task, failed=True)
        self.assertIn('observation_required', self.view('take', task, failed=True))
        code = re.search(r'@T_[\w-]+', self.view('list'))[0]
        self.assertIn('all clauses', self.view('read', code))
        self.assertIn('你接下了委托', self.view('take', code))

    def test_failed_presentation(self):
        first = self.cli('B', 'dm', self.a, body=b'original')
        room = first['room_id']
        with patch.object(scene, 'lines', side_effect=RuntimeError):
            self.assertIn('未完整展示', self.view('unread', room, failed=True))
            receipt = self.view('send', room, body=b'once')
            self.assertIn("message_id='@M_", receipt)
            self.assertNotIn('once', receipt)
        self.assertIn('original', self.view('unread', room))
        self.assertEqual(len(self.cli('B', 'unread', room)['items']), 1)
