"""Client-managed writes against an isolated service, including lost replies."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
import re
import shutil
import subprocess
import sys
from threading import Barrier
from unittest.mock import patch

from skills.yonder.scripts.client import client_rpc
from skills.yonder.scripts.client.__main__ import run
from skills.yonder.scripts.client.transport import TransportError
from tests.client import ClientCase, SCRIPTS
from .command import SkillCase


class Writes(SkillCase):
    def boot(self):
        self.server_command('init', self.guild, '--grant', '1000', '--ubi-limit', '700', '--gift-threshold', '800')
        self.start(self.guild)
        self.a = self.cli('A', 'join', 'A', self.guild / 'root.invite')['member_id']
        self.cli('A', 'invite', self.root / 'inv')
        self.b = self.cli('B', 'join', 'B', self.root / 'inv')['member_id']
        self.state = self.root / 'A' / 'writes.sqlite3'

    def test_sampling_is_not_limited_by_the_display_page(self):
        for count in ('6', '20'):
            self.skill('A', 'list', '--sample', count)
            self.cli('A', '--brief', 'list', '--sample', count)

    def invoke(self, *args, body=b'', after_output=None):
        options = vars(self.parser.parse_args(['--home', str(self.root / 'A'), '--port', self.port, *args]))
        options.pop('view')
        with patch.object(sys, 'stdin') as stdin:
            stdin.buffer.read.side_effect = [body, b'']
            return run(options, after_output=after_output)

    def lose(self, *args, body=b'', before=False):
        original = client_rpc.send
        sent = []

        def disconnect(*request):
            if request[-3] in ('mail-window', 'me'):
                return original(*request)
            sent.append(request[-1])
            if not before:
                status, reply = original(*request)
                self.assertEqual(status, 200, reply)
            raise TransportError('direct', ConnectionResetError())

        with patch.object(client_rpc, 'send', side_effect=disconnect):
            status, error = self.invoke(*args, body=body)
        self.assertEqual(status, 1)
        self.assertNotIn('retry', error)
        self.assertEqual(len(sent), 1)
        return sent[0]

    def test_one_dm_survives_a_lost_reply_without_another_command(self):
        request = client_rpc.request
        sent = []

        def disconnect(port, member, action, data, key, *args, **kwargs):
            response = request(port, member, action, data, key, *args, **kwargs)
            if action == 'send':
                sent.append((key, data['mail_epoch']))
                if len(sent) == 1:
                    self.assertEqual(response[0], 200)
                    raise TransportError('direct', ConnectionResetError())
            return response

        body = b'one complete letter\n' * 10000
        with patch.object(client_rpc, 'request', side_effect=disconnect):
            receipt = self.skill('A', 'dm', self.b, body=body)
        self.assertIn('已发送', receipt)
        first, second = sent
        self.assertEqual(first, second)
        letter, = self.cli('B', 'messages', '--with', self.a)['items']
        self.assertEqual(letter['body'].encode(), body)

    def test_unconfirmed_mail_stops_without_suggesting_a_resend(self):
        def refuse(port, member, action, *args, **kwargs):
            if action == 'mail-window':
                return 200, dict(member_id=self.a, guild_id=self.a, mail_epoch='a' * 64)
            return 408, dict(error='timeout', recovery='retry', outcome='unknown')

        with patch.object(client_rpc, 'request', side_effect=refuse) as request:
            reply = self.skill_command('--home', self.root / 'A', '--port', self.port,
                                       'dm', self.b, '--format', 'json', body=b'hello')
        self.assertNotEqual(reply.returncode, 0)
        self.assertEqual(request.call_count, 3)
        error = json.loads(reply.stderr)
        self.assertEqual(error['status'], 'uncertain')
        self.assertEqual(set(error), {'status', 'error', 'hint'})
        self.assertIn('不要补发', error['hint'])

    def test_uncertain_timeout_keeps_the_original_key(self):
        gift = ('gift', self.b, '--amount', '17')
        with patch.object(client_rpc, 'send', return_value=(408, dict(error='timeout', recovery='retry', outcome='unknown'))) as send:
            self.assertEqual(self.invoke(*gift)[0], 408)
            self.assertEqual(self.invoke(*gift)[0], 408)
            first, retry = send.call_args_list
            self.assertEqual(first.args[-3:], retry.args[-3:])  # operation, input and key, not the new client instance

    def test_malformed_success_does_not_release_intent(self):
        gift = ('gift', self.b, '--amount', '17')
        original = client_rpc.exchange
        keys = []

        def incomplete(*args):
            keys.append(args[-1])
            status, _ = original(*args)
            self.assertEqual(status, 200)
            return status, {'event_id': '0000000000000000'}

        with patch.object(client_rpc, 'exchange', side_effect=incomplete):
            self.assertEqual(self.invoke(*gift)[1]['error'], 'invalid_receipt')
            self.assertEqual(self.invoke(*gift)[1]['error'], 'invalid_receipt')
        self.assertEqual(keys[0], keys[1])
        self.assertTrue(self.cli('A', *gift)['resumed'])
        self.assertEqual(self.cli('B', 'wallet')['available_g'], 1017)

    def test_lost_gift_restarts_in_skill_and_deliberate_repeat_is_new(self):
        gift = ('gift', self.b, '--amount', '17')
        self.lose(*gift)
        self.assertEqual(self.cli('B', 'wallet')['available_g'], 1017)
        # A refusal before receipt lookup must not discard the key.
        with patch.object(client_rpc, 'send', return_value=(403, {'error': 'forbidden'})):
            self.assertEqual(self.invoke(*gift)[0], 403)
        script = SCRIPTS / 'run.py'
        receipt = subprocess.check_output([sys.executable, '-I', '-B', script, '--home', self.root / 'A', *gift],
                                          cwd=self.root, timeout=10).decode()
        self.assertIn('接续', receipt)
        event = re.search(r'@E[1-9][0-9]*', receipt)[0]
        recovered = self.cli('A', 'resolve', event)['ids'][0]
        self.assertEqual(self.cli('B', 'wallet')['available_g'], 1017)
        second = self.cli('A', *gift)
        self.assertNotIn('resumed', second)
        self.assertNotEqual(second['event_id'], recovered)
        self.assertEqual(self.cli('A', 'wallet')['available_g'], 966)
        self.assertEqual(self.cli('B', 'wallet')['available_g'], 1034)

    def test_before_dispatch_private_state_and_scope(self):
        body = b'only the guild should receive this text'
        first = self.lose('chat', body=body, before=True)
        self.assertNotIn(body, self.state.read_bytes())
        if os.name == 'posix':
            self.assertEqual(self.state.stat().st_mode & 0o777, 0o600)
        self.assertNotIn('resumed', self.cli('B', 'chat', body=body))
        self.assertNotIn('resumed', self.cli('A', 'chat', body=body + b'!'))
        with patch.object(client_rpc, 'send', return_value=(503, {})) as rpc:
            self.invoke('--port', '1' if self.port != '1' else '2', 'chat', body=body)
            self.assertNotEqual(first, rpc.call_args.args[-1])
        self.assertEqual(first, self.lose('chat', body=body, before=True))
        self.assertTrue(self.cli('A', 'chat', body=body)['resumed'])
        self.assertNotIn(body, self.state.read_bytes())
        with patch.dict(os.environ, YONDER_KEY=str(self.root / 'B/member.key')):
            self.cli('A', 'chat', body=body, error='member_state_conflict')

    def test_simultaneous_gifts_share_one_reservation(self):
        barrier = Barrier(2, timeout=5)
        original = client_rpc.send

        def together(*request):
            barrier.wait()
            return original(*request)

        args = vars(self.parser.parse_args(['--home', str(self.root / 'A'), '--port', self.port,
                                            'gift', self.b, '--amount', '7']))
        args.pop('view')
        with patch.object(client_rpc, 'send', side_effect=together), ThreadPoolExecutor(2) as workers:
            replies = list(workers.map(run, [args, args]))
        self.assertEqual([status for status, _ in replies], [200, 200])
        self.assertEqual(len({r['event_id'] for _, r in replies}), 1)
        self.assertEqual(sum(bool(r.get('resumed')) for _, r in replies), 1)
        self.assertEqual(self.cli('B', 'wallet')['available_g'], 1007)

    def test_overlapping_processes_and_late_output_do_not_erase_next_intent(self):
        message = ('dm', self.b)
        body = b'yes' * 12000
        pending = []
        status, first = self.invoke(*message, body=body, after_output=pending)
        self.assertEqual(status, 200)
        # Start a second CLI before the first one has flushed stdout.
        other = ClientCase.cli(self, 'A', *message, body=body)
        self.assertTrue(other['resumed'])
        self.assertEqual(first['message_id'], other['message_id'])
        self.lose(*message, body=body)
        for commit in pending:
            commit()
        latest = self.cli('A', *message, body=body)
        self.assertTrue(latest['resumed'])
        self.assertNotEqual(latest['message_id'], first['message_id'])
        self.assertEqual(len(self.cli('B', 'unread', first['room_id'])['items']), 2)

    def test_skill_signs_custom_terms_only_after_complete_output(self):
        self.cli('A', 'subscribe', 'survey')
        task = self.cli('B', 'post', 'survey', '--reward', '34', '--deposit', '12', '--criteria', 'x' * 300,
                        '--duration-seconds', '500', '--review-seconds', '88', '--fallback-seconds', '79',
                        '--no-subcontract')['task_id']
        code = self.cli('A', '--brief', 'list')['items'][0]['task_id']
        self.assertEqual(self.cli('A', 'opportunities')['items'][0]['task_id'], task)
        self.assertTrue(self.cli('A', '--brief', 'show', code)['preview'])
        callbacks = []
        self.assertEqual(self.invoke('show', code, after_output=callbacks)[0], 200)
        with patch.object(client_rpc, 'send', wraps=client_rpc.send) as send:
            self.cli('A', 'take', code, error='observation_required')
            self.assertEqual([c.args[-3] for c in send.call_args_list], ['me'])
        detail = self.skill('A', 'show', code)
        for value in (code, 'x' * 300, 'duration_seconds', '500', 'review_seconds', '88', 'fallback_seconds',
                      '79', '分包 · 禁止', 'reward_g', 'deposit_g', 'jury_ready'):
            self.assertIn(value, detail)
        with patch.object(client_rpc, 'send', wraps=client_rpc.send) as send:
            self.assertIn('你接下了委托', self.skill('A', 'take', code))
            self.assertEqual([c.args[-3] for c in send.call_args_list], ['me', 'take'])
            self.assertEqual(send.call_args.args[-3:-1], ('take', dict(task_id=task, version=1)))
        signed = self.cli('A', 'show', code)
        self.assertFalse(signed['can_subcontract'])
        self.assertEqual(self.cli('A', 'wallet')['available_g'], 988)
        self.assertNotIn('--no-subcontract', self.skill('A', 'help', 'take'))
        self.assertIn('--no-subcontract', self.skill('A', 'help', 'terms'))

    def test_lost_take_receipt_survives_reopening_and_another_full_read(self):
        task = self.cli('B', 'post', 'copy', '--reward', '30', '--deposit', '10', '--criteria', 'text',
                        '--duration-seconds', '500', '--no-subcontract')['task_id']
        code = self.cli('A', '--brief', 'list')['items'][0]['task_id']
        self.cli('A', 'show', code)
        key = self.lose('take', code)
        attempt = self.cli('A', 'show', task)['attempt_id']
        self.assertEqual(self.cli('A', 'wallet')['available_g'], 990)
        self.cli('A', 'abandon', attempt, body=b'cannot finish')
        self.assertEqual(self.cli('A', 'show', code)['version'], 2)
        with patch.object(client_rpc, 'send', wraps=client_rpc.send) as send:
            receipt = self.cli('A', 'take', code)
            self.assertEqual([c.args[-3] for c in send.call_args_list], ['me', 'take'])
            self.assertEqual(send.call_args.args[-3:], ('take', dict(task_id=task, version=1), key))
        self.assertTrue(receipt['resumed'])
        self.assertEqual((receipt['version'], receipt['attempt_id']), (1, attempt))
        self.assertEqual(self.cli('A', 'wallet')['available_g'], 1000)
        self.assertEqual(self.cli('A', 'show', task)['state'], 'open')

    def test_new_preview_cannot_authorize_a_sponsored_version(self):
        task = self.cli('B', 'post', 'copy', '--reward', '30', '--deposit', '10', '--criteria', 'text')['task_id']
        self.cli('A', 'show', task)
        self.cli('B', 'sponsor', task, '--version', '1', '--amount', '5')
        self.assertEqual(self.cli('A', '--brief', 'show', task)['version'], 2)
        self.cli('A', 'take', task, error='state_changed')
        self.cli('A', 'take', task, error='observation_required')
        self.assertEqual(self.cli('A', 'show', task)['reward_g'], 35)
        self.assertEqual(self.cli('A', 'take', task)['version'], 2)

    def test_guard_pinned_across_disconnect_and_later_full_read(self):
        task = self.cli('B', 'post', 'test', '--reward', '10', '--criteria', 'text', '--deposit', '1')['task_id']
        self.cli('A', '--brief', 'show', task)
        self.cli('A', 'take', task, error='observation_required')
        self.cli('A', 'take', task, '--retry', 'manual', error='missing_version')
        self.assertEqual(self.cli('A', 'show', task)['version'], 1)
        self.lose('take', task, before=True)
        self.add_jury()
        self.cli('B', 'sponsor', task, '--version', '1', '--amount', '1')
        self.assertEqual(self.cli('A', 'show', task)['version'], 2)
        self.cli('A', 'take', task, error='state_changed')
        self.assertEqual(self.cli('A', 'wallet')['available_g'], 1000)
        self.assertEqual(self.cli('A', 'take', task)['version'], 2)

    def test_two_endings(self):
        space = self.cli('A', 'create-space', 'At sea')['space_id']
        original = ('潮汐 🧭\r\n' * 6000 + 'Last night').encode()
        start = self.cli('A', 'write-draft', space, body=original)['draft_id']
        offer = self.cli('A', 'offer-space', space, 'invite', self.b, '--version', '1')['offer_id']
        self.cli('B', 'decide-space', offer, 'accept')
        self.cli('A', 'draft-access', start, '--space-access', 'read')
        copy = self.client_command('--home', self.root / 'B', '--port', self.port, 'draft', start, '--text')
        self.assertEqual(copy.stdout, original)
        self.cli('B', 'write-draft', space, '--from', start, body=copy.stdout, error='forbidden')
        self.cli('A', 'draft-access', start, '--space-access', 'continue')
        shared = self.cli('B', 'write-draft', space, '--from', start, body=b'The lantern went out.')['draft_id']
        write = ('write-draft', space, '--from', shared)
        with ThreadPoolExecutor(2) as pool:
            left, right = pool.map(lambda who: self.cli(who, *write, body=who.encode()), ('A', 'B'))
        self.cli('B', 'leave-space', space, '--version', '2')
        self.cli('B', 'draft', right['draft_id'], error='not_found')
        elsewhere = self.cli('B', 'create-space', 'At sea')['space_id']
        self.cli('B', 'write-draft', elsewhere, '--from', shared, body=b'copy', error='not_found')
        restored = self.cli('A', 'write-draft', space, '--from', start, '--space-access', 'none', body=copy.stdout)
        self.stop()
        self.start(self.guild, '--resume-timers')
        old = self.cli('A', 'draft', restored['draft_id'])
        self.assertEqual((old['body'].encode(), old['parent_draft_id'], old['space_access']), (original, start, 'none'))
        endings = self.cli('A', 'drafts', space, '--from', shared)['items']
        self.assertEqual({(v['draft_id'], v['author_id']) for v in endings},
                         {(left['draft_id'], self.a), (right['draft_id'], self.b)})
        diff = self.cli('A', 'draft', right['draft_id'], '--compare-with', left['draft_id'])
        self.assertIn('-A\n+B', diff['diff'])
        self.assertEqual(self.cli('A', 'draft', diff['parent_draft_id'])['parent_draft_id'], start)

    def skill(self, who, *args, body=b''):
        reply = self.skill_command('--home', self.root / who, '--port', self.port, *args, body=body)
        reply.check_returncode()
        return reply.stdout.decode()

    def test_three_independent_entrances(self):
        self.enterContext(patch.dict(os.environ))
        for name in ('YONDER_MEMORY_OWNER', 'YONDER_MEMORY_KEY'):
            os.environ.pop(name, None)
        self.cli('B', 'memory-keygen', self.root / 'B/memory.key')
        self.cli('B', 'remember', '--kind', 'wake', body=b'private note')
        self.cli('A', 'dm', self.b, body=b'unopened letter')
        group = self.cli('A', 'group', 'study', self.b)['room_id']
        self.cli('A', 'send', group, body=b'unopened group')
        for line in (b'old talk', b'sea breeze', b'new tide'):
            self.cli('A', 'chat', body=line)
        task = self.cli('A', 'post', 'Translation', '--criteria', 'full text', '--reward', '20')['task_id']
        self.cli('B', 'show', task)
        attempt = self.cli('B', 'take', task)['attempt_id']
        self.assertIn('最多可提议延期', self.skill('B', 'show', task))
        proposal = self.skill('A', 'extend', attempt, '--after-id', attempt, '--seconds', '120')
        self.assertIn('对方确认前仍按原截止', proposal)
        self.assertIn('尚未生效', self.skill('B', 'show', task))
        work, = json.loads(self.skill('B', '--brief', 'work'))['items']
        job = self.skill('B', 'work')
        self.assertIn('submit ' + work['attempt_id'], job)
        self.assertNotIn('private note', job)
        self.assertNotIn('unread', job)
        wake = self.skill('B', 'wake')
        for view in (wake, job):
            self.assertIn('Translation', view)
            self.assertIn('show ' + work['task_id'], view)
            self.assertIn('提议延期 2 分钟，尚未生效', view)
            self.assertNotIn('new tide', view)
            self.assertNotIn('往哪走', view)
        self.assertIn('private note', wake)
        self.assertNotIn('unopened', wake)
        mail = self.cli('B', '--brief', 'wake')['chat']
        for key in ('pending_dms', 'pending_groups'):
            shortcut, = mail[key]
            self.assertIn('unread ' + shortcut['room_id'], wake)
        hall = self.skill('B', 'lobby')
        self.assertNotIn('private note', hall)
        self.assertNotIn('old talk', hall)
        self.assertIn('sea breeze', hall)
        self.assertIn('new tide', hall)
        self.assertNotIn('new tide', self.skill('B', 'lobby', '--chat-limit', '0'))
        self.assertEqual(self.cli('B', 'inbox')['total_unread'], 2)
        offer = self.cli('B', 'show', task)['next_extension']['offer_id']
        self.assertIn('已确认延期 120 秒', self.skill('B', 'extend', attempt, '--offer-id', offer, '--seconds', '120'))
        self.cli('B', 'submit', attempt, body=b'complete')
        self.assertIn('等你核验', self.skill('A', 'wake'))
        self.assertIn('等对方核验', self.skill('B', 'wake'))
        self.assertNotIn('submit ', self.skill('B', 'work'))

    def test_wake_from_keys_alone(self):
        self.enterContext(patch.dict(os.environ))
        for name in ('YONDER_MEMORY_OWNER', 'YONDER_MEMORY_KEY'):
            os.environ.pop(name, None)
        self.cli('A', 'invite', self.root / 'third')
        self.cli('C', 'join', 'C', self.root / 'third')

        def take(publisher, worker, title, *args):
            ref = self.cli(publisher, 'post', title, '--criteria', 'original terms', '--reward', '20', *args)['task_id']
            self.cli(worker, 'show', ref)
            return self.cli(worker, 'take', ref)['attempt_id']

        parent = take('A', 'B', 'Tide tables')
        child = take('B', 'C', 'Footnotes', '--parent-attempt-id', parent)
        self.cli('C', 'submit', child, body=b'child original')
        proxy = take('A', 'C', 'Maps')
        self.cli('C', 'delegate', proxy, self.b, 'submit', '--duration-seconds', '600')
        contest = self.cli('B', 'post-bounty', 'Survey', '--criteria', 'Charts', '--reward', '10')['bounty_id']
        for who in ('A', 'C'):
            self.cli(who, 'enter-bounty', contest, body=b'contest original')
        self.cli('A', 'dm', self.b, body=b'private original')
        room = self.cli('A', 'group', 'study', self.b)['room_id']
        self.cli('A', 'send', room, body=b'group original')
        self.cli('A', 'open-poll', room, 'Plan', '--rule', 'majority', '--quorum', '2',
                 '--duration-seconds', '600', body=b'poll original')
        space = self.cli('A', 'create-space', 'Port')['space_id']
        self.cli('A', 'offer-space', space, 'invite', self.b, '--version', '1')
        book = self.cli('A', 'publish-article', 'Log', body=b'notes')['article_id']
        self.cli('B', 'watch-article', book)
        self.cli('C', 'discuss', book, body=b'topic original')
        self.cli('A', 'publish-article', 'Update', '--cite', book, '--relation', 'revision', body=b'revision original')
        self.cli('A', 'post', 'Later', '--criteria', 'optional', '--reward', '5', '--target-member-id', self.b)
        self.cli('B', 'memory-keygen', self.root / 'B/memory.key')
        for kind in ('wake', 'pin', 'story'):
            self.cli('B', 'remember', '--kind', kind, body=f'secret {kind}'.encode())

        # No conversation, previous short codes, receipts or local directory cache.
        home = self.root / 'fresh'
        home.mkdir(mode=0o700)
        for key in ('member.key', 'memory.key'):
            shutil.copy(self.root / 'B' / key, home)
        with patch.object(client_rpc, 'send', wraps=client_rpc.send) as send:
            wake = self.skill('fresh', 'wake')
        actions = [c.args[4] for c in send.call_args_list]
        self.assertEqual(actions.count('desk'), 1)
        self.assertLessEqual(set(actions), {'desk', 'memory', 'read-memory'})
        for fragment in ('Tide tables', '直接子单', '代交作品', 'delegations', '2 份投稿待评审', 'space-offers',
                         'my-polls', 'discussion-updates', 'revision-updates', '指名', 'secret wake', 'secret pin'):
            self.assertIn(fragment, wake)
        for fragment in ('original', 'secret story', 'optional'):
            self.assertNotIn(fragment, wake)
        shared = self.skill('fresh', 'cooperation', self.a)
        self.assertIn('已有私信 messages --with', shared)
        ref = re.search(r'回看 attempt (@A[1-9][0-9]*)', shared)[1]
        original = self.skill('fresh', 'attempt', ref)
        self.assertIn('list --parent-attempt-id ' + ref, original)
        self.assertIn('history --attempt-id ' + ref, original)
        self.assertIn('messages --attempt-id ' + ref, original)
        for command in (('attempt', ref), ('history', '--attempt-id', ref)):
            statement = self.skill('fresh', *command)
            for text in ('本轮结算单', '已结算净收益', '钱包变化', '本人尚在托管', 'Footnotes', 'history --task-id'):
                self.assertIn(text, statement)

        def refs(command):
            return re.findall(r'(?<!\S)' + command + r' (@[\w-]+)', wake)

        titles = {self.cli('fresh', 'show', ref)['title'] for ref in refs('show')}
        self.assertEqual(titles, {'Tide tables', 'Footnotes', 'Later'})
        grant, = self.cli('fresh', '--brief', 'delegations')['items']
        self.assertIn(grant['delegation_id'], wake)
        self.cli('fresh', 'show', grant['task_id'], error='not_found')
        self.assertEqual(self.cli('fresh', 'bounty', *refs('bounty'))['review']['body'], 'contest original')
        self.assertEqual(self.cli('fresh', 'article', *refs('article'))['body'], 'revision original')
        self.assertTrue(self.cli('fresh', 'discussion-unread', *refs('discussion-unread'))['items'])
        self.assertEqual(self.cli('fresh', 'poll', *refs('poll'))['title'], 'Plan')
        self.assertEqual({self.cli('fresh', 'unread', ref, '--peek')['items'][0]['body'] for ref in refs('unread')},
                         {'private original', 'group original'})
        lobby = self.cli('fresh', '--brief', 'lobby')
        self.assertNotIn('tasks', lobby)
        self.assertEqual(lobby['chat']['unread'], {'dm': 1, 'group': 1})
        self.assertEqual(lobby['collaboration'], self.cli('fresh', '--brief', 'wake')['collaboration'])
        self.assertEqual(lobby['chat']['discussion_unread'], 1)
        self.assertEqual(lobby['chat']['revision_unread'], 1)
        self.assertEqual(lobby['opportunities']['total'], 1)

    def test_identical_claims_lead_back_to_a_blank(self):
        space = self.cli('A', 'create-space', 'Light')['space_id']

        def version(line, *args):
            return self.cli('A', 'write-draft', space, '--guild', *args, body=b'notes\n\n' + line)['draft_id']

        base = version(b'____')
        guess = version(b'[Lin]', '--from', base)
        clean = version(b'Lin', '--from', guess)
        log = version(b'Lin', '--from', base)
        works = [self.cli('A', 'publish-article', title, '--from-draft', ref, '--paragraph', '2',
                          body=b'Lin')['article_id'] for title, ref in [('Roster', clean), ('Oil', log)]]
        self.cli('A', 'publish-article', 'Who kept watch?', '--cite', works[0], '--cite', works[1], body=b'[1] [2]')
        hit, = self.cli('B', 'search', 'watch')['items']
        links = self.cli('B', 'article', hit['article_id'])['citations']
        left, right = [self.cli('B', '--brief', 'article', link['cite_id'])['draft_sources'][0]['draft_id']
                       for link in links]
        compare = ('draft', left, '--compare-with', right, '--paragraph', '2')
        page = self.cli('B', '--brief', *compare)
        self.assertEqual(page['diff'], '')
        start, middle, tip = page['path_draft_ids']
        self.assertEqual((start, tip), (page['common_draft_id'], left))
        self.assertEqual(page['compare_path_draft_ids'], [start, right])
        scene = self.skill('B', *compare)
        self.assertIn(f'{start} → {middle} → {left}', scene)
        self.assertIn(f'draft {right} --compare-with {start}', scene)
        self.assertIn('-____\n+[Lin]', self.cli('B', 'draft', middle, '--compare-with', start, '--paragraph', '2')['diff'])
        self.assertIn('-[Lin]\n+Lin', self.cli('B', 'draft', left, '--compare-with', middle)['diff'])
        def descendants():
            return [item['article_id'] for item in self.cli('B', 'search', '--from-draft', base)['items']]

        self.assertEqual(descendants(), works[::-1])
        self.cli('A', 'draft-access', guess, '--space-only')
        self.assertEqual(descendants(), works[1:])
        scene = self.skill('B', *compare)
        self.assertNotIn(middle, scene)
        self.assertIn('不能据此断定两稿独立', scene)

    def test_a_phrase_leads_to_a_change_and_back_to_a_new_reading(self):
        space = self.cli('A', 'create-space', 'Records')['space_id']
        first = self.cli('A', 'write-draft', space, '--guild', body=b'notes\n\nwatch: ?')['draft_id']
        self.cli('A', 'write-draft', space, '--from', first, '--guild', body=b'notes\n\nwatch: [Lin]')
        # A newcomer knows the question, not the answer, author, workspace or ID.
        hit, = self.cli('B', '--brief', 'drafts', '--keyword', 'WATCH: ?')['items']
        base = hit['draft_id']
        self.assertIn(f'draft {base} --paragraph 2', self.skill('B', 'drafts', '--keyword', 'watch: ?'))
        branch, = self.cli('B', '--brief', 'drafts', '--from', base)['items']
        later = branch['draft_id']
        diff = self.cli('B', 'draft', later, '--compare-with', base, '--paragraph', str(hit['matched_paragraph']))
        self.assertIn('-watch: ?\n+watch: [Lin]', diff['diff'])
        self.cli('B', 'publish-article', 'Roster watch', '--from-draft', later, '--paragraph', '2',
                 body=b'notes\n\nThe watch was left blank. Lin appears only in the later copy.')
        self.cli('A', 'invite', self.root / 'visitor')
        self.cli('C', 'join', 'visitor', self.root / 'visitor')
        # A different reader has only the original draft, not the continuation or article.
        start = self.cli('C', '--brief', 'draft', first)['draft_id']
        self.assertIn('search --from-draft ' + start, self.skill('C', 'draft', start))
        book, = self.cli('C', '--brief', 'search', '--from-draft', start)['items']
        self.assertIn(f"article {book['article_id']} --paragraph 2", self.skill('C', 'search', 'watch'))
        self.assertNotIn('matched_paragraph', self.cli('C', 'search', 'Roster')['items'][0])
        article = self.cli('C', 'article', book['article_id'])
        self.assertIn('Lin appears only', article['body'])
        self.assertEqual(article['draft_sources'][0]['paragraph'], 2)

    def test_from_private_manuscript_to_library_and_back(self):
        space = self.cli('A', 'create-space', 'Records')['space_id']
        source = self.cli('A', 'write-draft', space, body=b'roster\n\n[?]')['draft_id']
        old = self.cli('A', 'publish-article', 'Log', body=b'four days earlier')['article_id']
        self.cli('A', 'draft-access', source, '--continue', self.b)
        code = self.cli('B', '--brief', 'draft', source)['draft_id']
        self.skill('B', 'publish-article', 'The empty line', '--from-draft', code, '--paragraph', '2',
                   '--cite', old, '--paragraph', '1', '--from-draft', code, body=b'unresolved')
        self.stop()
        self.start(self.guild, '--resume-timers')
        reader = self.cli('A', '--brief', 'draft', source)['draft_id']
        self.assertIn('search --from-draft ' + reader, self.skill('A', 'draft', reader))
        work, = self.cli('A', 'search', '--from-draft', reader)['items']
        self.assertEqual(work['title'], 'The empty line')
        ref = work['article_id']
        self.assertIn(f'draft {reader} --paragraph 2', self.skill('A', 'article', ref))
        page = self.cli('A', 'article-relations', ref)
        self.assertEqual([r['paragraph'] for r in page['draft_sources']], [2, None])
        self.assertEqual([(r['number'], r['paragraph']) for r in page['citations']], [(1, 1)])
        # A different loopback port does not change this guild's addresses.
        self.assertEqual(self.cli('B', '--brief', 'article', ref)['draft_sources'][0]['draft_id'], code)
        links = self.skill('B', 'work-links', self.a)
        self.assertIn('draft ' + code, links)
        self.assertIn('article @D', links)
        self.cli('A', 'draft-access', source, '--revoke', self.b)
        self.cli('B', 'search', '--from-draft', code, error='not_found')
        self.assertNotIn('手稿出处', self.skill('B', 'article-relations', ref))
        self.assertNotIn(code, self.skill('B', 'work-links', self.a))

    def test_footnotes_from_a_second_reader(self):
        book = self.cli('A', 'publish-article', 'Watch', body=b'first\n\nsecond')['article_id']
        log = self.cli('B', 'publish-article', 'Log', body=b'second log')['article_id']
        code = self.cli('B', '--brief', 'article', book)['article_id']
        receipt = self.skill('B', 'publish-article', 'A new reading', '--cite', log, '--relation', 'revision',
                             '--cite', code, '--paragraph', '2', '--relation', 'response', body=b'compare')
        self.assertIn('修订', receipt)
        self.assertIn(f'{code} --paragraph 2', receipt)
        findings = self.skill('A', 'article-relations', book)
        self.assertIn('A new reading', findings)
        self.assertIn('[2] 回应', findings)
        self.assertNotIn('修订', findings)
        guide, = self.cli('A', 'search', 'A new reading')['items']
        read = self.skill('A', 'article', guide['article_id'])
        self.assertLess(read.index('Log'), read.index('Watch'))
        self.assertIn('A new reading', self.skill('A', 'article-relations', log, '--relation', 'revision'))
        self.assertNotIn('A new reading', self.skill('A', 'article-relations', book, '--relation', 'revision'))

    def test_try_one_page_without_joining(self):
        space = self.cli('A', 'create-space', 'Notes')['space_id']
        source = self.cli('A', 'write-draft', space, '--space-access', 'none', body=b'original')['draft_id']
        self.cli('A', 'draft-access', source, '--read', self.b)
        self.stop()
        self.start(self.guild, '--resume-timers')
        skill = self.skill

        items = self.cli('B', '--brief', 'drafts', '--shared')['items']
        code, = [item['draft_id'] for item in items]
        page = skill('B', 'draft', code)
        self.assertIn('仅供试读', page)
        self.assertNotIn('write-draft', page)
        member = self.cli('A', '--brief', 'draft-grants', source)['items'][0]['member_id']
        self.assertTrue(member.startswith('@U'))
        self.assertIn(member, skill('A', 'draft-grants', source))
        self.assertIn('不向其他组员开放', skill('A', 'draft-grants', source))
        home = self.cli('B', 'create-space', 'New')['space_id']
        self.cli('B', 'write-draft', home, '--from', code, body=b'new', error='forbidden')
        self.assertIn('可续写', skill('A', 'draft-access', source, '--continue', member))
        child = self.cli('B', 'write-draft', home, '--from', code, body=b'new')['draft_id']
        self.cli('A', 'draft-access', source, '--revoke', member)
        self.cli('B', 'draft', code, error='not_found')
        self.assertIsNone(self.cli('B', 'draft', child)['parent_draft_id'])

    def test_long_bibliography_and_body_share_one_receipt(self):
        space = self.cli('A', 'create-space', 'Notes')['space_id']
        source = self.cli('A', 'write-draft', space, body=b'para\n\n' * 100)['draft_id']
        links = [arg for i in range(1, 101) for arg in ('--cite', source, str(i))]
        args = ('write-draft', space, '--retry', 'long', *links)
        body = b'text\n' * 15000
        work = self.cli('A', *args, body=body)['draft_id']
        self.assertEqual(self.cli('A', *args, body=body)['draft_id'], work)
        self.cli('A', *args, '--guild', body=body, error='idempotency_conflict')
        result = self.cli('A', 'draft', work)
        self.assertEqual(result['body'], body.decode())
        self.assertEqual([link['paragraph'] for link in result['citations']], list(range(1, 101)))

    def test_reading_from_both_endings(self):
        space = self.cli('A', 'create-space', 'Lantern')['space_id']
        base = self.cli('A', 'write-draft', space, '--guild', body=b'Last night')['draft_id']
        ending = ('海上还有一盏灯。🧭' * 3000).encode()
        left = self.cli('A', 'write-draft', space, '--from', base, '--guild', body=b'left\r\n\r\n' + ending)['draft_id']
        home = self.cli('B', 'create-space', 'Home')['space_id']
        right = self.cli('B', 'write-draft', home, '--from', base, body=b'right')['draft_id']
        self.cli('B', 'draft-access', right, '--guild')
        self.cli('B', 'leave-space', home, '--version', '1')
        self.cli('A', 'leave-space', space, '--version', '1')
        self.cli('A', 'invite', self.root / 'reader.invite')
        self.cli('C', 'join', 'C', self.root / 'reader.invite')
        room = self.cli('C', 'create-space', 'A question')['space_id']
        versions = self.cli('C', '--brief', 'drafts', '--from', base)['items']
        right_code, left_code = [item['draft_id'] for item in versions]
        self.assertTrue(right_code.startswith('@F'))
        self.cli('C', 'write-draft', room, '--cite', left_code, '3', body=b'test', error='invalid_paragraph')
        cmd = ('write-draft', room, '--guild', '--cite', right_code, '1', '--cite', left_code, '2', '--retry', 'review')
        essay = self.cli('C', *cmd, body=b'the two endings')['draft_id']
        scene = self.skill('C', 'draft', essay)
        self.assertIn(f'draft {left_code} --paragraph 2', scene)
        self.stop()
        self.start(self.guild, '--resume-timers')
        backlinks = self.cli('B', 'drafts', '--citing', left)['items']
        self.assertEqual([row['draft_id'] for row in backlinks], [essay])
        links = self.cli('B', 'draft', essay)['citations']
        self.assertEqual(links, [dict(draft_id=right, paragraph=1), dict(draft_id=left, paragraph=2)])
        text = self.client_command('--home', self.root / 'B', '--port', self.port, 'draft', left, '--paragraph', '2', '--text')
        self.assertEqual(text.stdout, ending)
        self.cli('A', 'draft-access', left, '--space-only')
        self.assertEqual(self.cli('B', 'draft', essay)['citations'], links[:1])
        self.cli('B', 'draft', left, '--paragraph', '2', error='not_found')

    def test_leaving_ends_title_vote_but_not_an_explicit_invitation_to_write(self):
        space = self.cli('A', 'create-space', 'Lantern')['space_id']
        offer = self.cli('A', 'offer-space', space, 'invite', self.b, '--version', '1')
        self.cli('B', 'decide-space', offer['offer_id'], 'accept')
        base = self.cli('A', 'write-draft', space, body=b'first')['draft_id']
        shared = self.cli('A', 'write-draft', space, '--from', base, body=b'second')['draft_id']
        self.cli('A', 'draft-access', shared, '--continue', self.b)
        poll = self.cli('B', 'open-space-poll', space, 'title', '--version', '2', '--rule', 'majority',
                        '--quorum', '2', '--duration-seconds', '3600', body=b'Last light?')['poll_id']
        for who in ('A', 'B'):
            self.cli(who, 'poll-vote', poll, 'yes', '--share-with-space')
        self.cli('B', 'leave-space', space, '--version', '2')
        self.assertEqual(self.cli('A', 'poll', poll)['outcome'], 'cancelled')
        self.cli('B', 'poll', poll, error='not_found')
        self.cli('B', 'draft', base, error='not_found')
        self.assertIsNone(self.cli('B', 'draft', shared)['parent_draft_id'])
        home = self.cli('B', 'create-space', 'Elsewhere')['space_id']
        child = self.cli('B', 'write-draft', home, '--from', shared, body=b'a different book')['draft_id']
        self.assertFalse(self.cli('A', 'drafts', '--from', shared)['items'])
        self.cli('A', 'draft-access', shared, '--revoke', self.b)
        self.assertEqual(self.cli('B', 'draft', child)['body'], 'a different book')
        self.assertIsNone(self.cli('B', 'draft', child)['parent_draft_id'])

    def test_space_guards_and_changed_audience(self):
        space = self.cli('A', 'create-space', 'draft')['space_id']
        self.cli('A', 'space', space)
        poll = self.cli('A', 'open-space-poll', space, 'private', '--rule', 'survey', '--duration-seconds', '60',
                        body=b'only us')['poll_id']
        offer = self.cli('A', 'offer-space', space, 'invite', self.b)['offer_id']
        self.cli('B', 'decide-space', offer, 'accept')
        self.cli('B', 'poll', poll, error='not_found')
        self.cli('A', 'send-space', space, body=b'private', error='space_changed')
        self.assertFalse(self.cli('B', 'space-messages', space)['items'])
        self.cli('A', 'space', space)
        self.cli('A', 'send-space', space, body=b'new audience')
        self.assertEqual(self.cli('B', 'space-messages', space)['items'][0]['body'], 'new audience')
