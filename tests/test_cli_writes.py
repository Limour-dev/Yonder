"""Client-managed writes against real loopback receipts, including lost replies."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
from threading import Barrier
from unittest.mock import patch

from yonder import client_rpc
from yonder.__main__ import run
from yonder.transport import TransportError
from .client import ClientCase, SerialClientCase


class Writes(SerialClientCase):
    def boot(self):
        self.server_command('init', self.guild, '--grant', '1000', '--ubi-limit', '700', '--gift-threshold', '800')
        self.start(self.guild)
        self.a = self.cli('A', 'join', 'A', self.guild / 'root.invite')['member_id']
        self.cli('A', 'invite', self.root / 'inv')
        self.b = self.cli('B', 'join', 'B', self.root / 'inv')['member_id']
        self.state = self.root / 'A' / 'writes.sqlite3'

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

    def test_lost_gift_restarts_in_skill_and_deliberate_repeat_is_new(self):
        gift = ('gift', self.b, '--amount', '17')
        self.lose(*gift)
        self.assertEqual(self.cli('B', 'wallet')['available_g'], 1017)
        # A refusal before receipt lookup must not discard the key.
        with patch.object(client_rpc, 'send', return_value=(403, {'error': 'forbidden'})):
            self.assertEqual(self.invoke(*gift)[0], 403)
        script = Path(__file__).resolve().parents[1] / 'skills/yonder/scripts/run.py'
        recovered = json.loads(subprocess.check_output([sys.executable, '-I', '-B', script, '--full', '--home',
                                                        self.root / 'A', *gift], cwd=self.root, timeout=10))
        self.assertTrue(recovered['resumed'])
        self.assertEqual(self.cli('B', 'wallet')['available_g'], 1017)
        second = self.cli('A', *gift)
        self.assertNotIn('resumed', second)
        self.assertNotEqual(second['event_id'], recovered['event_id'])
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
        original = ('潮汐 🧭\r\n' * 80000 + 'Last night').encode()
        start = self.cli('A', 'write-draft', space, body=original)['draft_id']
        offer = self.cli('A', 'offer-space', space, 'invite', self.b, '--version', '1')['offer_id']
        self.cli('B', 'decide-space', offer, 'accept')
        copy = self.client_command('--home', self.root / 'B', '--port', self.port, 'draft', start, '--text')
        self.assertEqual(copy.stdout, original)
        shared = self.cli('B', 'write-draft', space, '--from', start, body=b'The lantern went out.')['draft_id']
        write = ('write-draft', space, '--from', shared)
        with ThreadPoolExecutor(2) as pool:
            left, right = pool.map(lambda who: self.cli(who, *write, body=who.encode()), ('A', 'B'))
        self.cli('B', 'leave-space', space, '--version', '2')
        self.cli('B', 'draft', right['draft_id'], error='not_found')
        elsewhere = self.cli('B', 'create-space', 'At sea')['space_id']
        self.cli('B', 'write-draft', elsewhere, '--from', shared, body=b'copy', error='not_found')
        self.stop()
        self.start(self.guild, '--resume-timers')
        endings = self.cli('A', 'drafts', space, '--from', shared)['items']
        self.assertEqual({(v['draft_id'], v['author_id']) for v in endings},
                         {(left['draft_id'], self.a), (right['draft_id'], self.b)})
        diff = self.cli('A', 'draft', right['draft_id'], '--compare-with', left['draft_id'])
        self.assertIn('-A\n+B', diff['diff'])
        self.assertEqual(self.cli('A', 'draft', diff['parent_draft_id'])['parent_draft_id'], start)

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
        work = self.cli('A', 'open-work', space, 'test', body=b'note')['work_id']
        self.cli('A', 'work-item', work)
        self.cli('A', 'claim-work', work, '--duration-seconds', '60')
