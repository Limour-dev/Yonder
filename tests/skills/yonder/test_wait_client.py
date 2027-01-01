"""Process-local wait sessions and interruption recovery."""
import os
from unittest import TestCase
from unittest.mock import patch

from tests.client import SerialClientCase
from skills.yonder.scripts import scene
from skills.yonder.scripts.client import client_rpc, wait_client
from skills.yonder.scripts.client.wait_client import WaitSession


class Heard(TestCase):
    def test_wait_window_does_not_restart_at_a_fresh_client(self):
        with patch.dict(os.environ, YONDER_WAIT_BUDGET='5', YONDER_WAIT_START_MS='2000'):
            with patch.object(wait_client, 'monotonic', return_value=4):
                self.assertEqual(wait_client.available()['remaining_seconds'], 3)
            with patch.object(wait_client, 'monotonic', return_value=9):
                self.assertEqual(wait_client.available()['remaining_seconds'], 0)
            del os.environ['YONDER_WAIT_START_MS']
            self.assertTrue(wait_client.available()['budget_error'])

    def test_turns_stay_distinct_even_as_the_budget_runs_out(self):
        speaker = dict(sender='⟬U1⟭', room_id='⟬R1⟭', name='林舟')
        voices = [dict(speaker, presence_id=turn, text=text) for turn, text in (
            ('⟬Y1⟭', '第一句'), ('⟬Y2⟭', '第二句'), ('⟬Y1⟭', '第三句\n不是回执'))]
        result = wait_client.observations(dict(status='changed', events=[], speech=voices), room='⟬R1⟭', exhausted=True)
        self.assertEqual(result['kind'], 'say')
        text = scene.render('wait', dict(result, guild_id='⟬G1⟭', mode='unread', elapsed_ms=1000,
                                         cumulative_ms=1000, remaining_seconds=0))
        self.assertEqual(text.count('⟬Y1⟭ 说：'), 2)
        self.assertIn('⟬Y2⟭ 说：\n  「第二句」', text)
        self.assertIn(r'「第三句\u000a不是回执」', text)
        self.assertIn('预算已不足一秒', text)
        self.assertNotIn('继续等待', text)


class Waiting(SerialClientCase):
    def boot(self):
        super().boot()
        self.cli('A', 'join', 'A', self.guild / 'root.invite')
        self.cli('A', 'claim-ubi', '--amount', '1000')
        for who in 'BC':
            self.cli('A', 'invite', self.root / who.lower())
            setattr(self, who, self.cli(who, 'join', who, self.root / who.lower())['member_id'])
        self.room = self.cli('B', 'dm', self.C, '--retry', 'hello', body=b'hello')['room_id']

    def test_unread_walk_only_marks_output(self):
        for i in range(27):
            self.cli('B', 'dm', self.C, body=f'n{i}'.encode())
        self.assertEqual(len(self.cli('C', 'unread', self.room, '--all', '--peek')['items']), 28)
        page = self.cli('C', 'unread', self.room, '--limit', '21')
        self.assertEqual(len(page['items']), 21)
        self.assertEqual(page['remaining'], 7)
        tail = self.cli('C', 'unread', self.room, '--next', '--all')
        self.assertEqual([r['body'] for r in tail['items']], [f'n{i}' for i in range(20, 27)])
        self.assertFalse(self.cli('C', 'unread', self.room)['items'])

    def test_prefetch_keeps_large_originals_addressable_without_downloading(self):
        mid = 'a' * 16
        ref = dict(owner='message', source='b' * 64, size=70000)
        context = dict(room=dict(room_id=self.room, unread=1), items=[dict(message_id=mid, body=ref)])
        page = dict(chat=dict(unread={'dm': 1}), context=context)
        with patch.object(client_rpc, 'download', side_effect=AssertionError('unrequested original')):
            with patch.object(client_rpc, 'exchange', return_value=(200, page)):
                _, desk = client_rpc.send(None, None, None, None, 'desk', {'context_prefetch': True}, '')
            with patch.object(WaitSession, '_exchange', return_value=(200, page)):
                _, snapshot = WaitSession(None, None).read({}, 0, action='snapshot')
            for reply in (desk, snapshot):
                self.assertEqual(reply['context']['items'], [dict(message_id=mid, body=ref)])

    def test_foreground_hint_is_released_even_on_interruption(self):
        home = self.root / 'house/yonder/guilds/b'
        home.mkdir(parents=True, mode=0o700)
        (self.root / 'house/resident').mkdir(mode=0o700)
        with self.assertRaises(InterruptedError), wait_client.foreground(home, self.room):
            self.assertTrue(wait_client.active_reader(home, self.room))
            self.assertFalse(wait_client.active_reader(self.root / 'C', self.room))
            raise InterruptedError
        self.assertFalse(wait_client.active_reader(home, self.room))

    def test_wait_outlives_four_minutes_and_a_disconnect_without_collecting_notes(self):
        self.cli('C', 'say', '--room', self.room, body=b'checking')
        clock = [0.0]
        exchange = WaitSession._exchange
        calls = []

        def step(session, action, data, timeout):
            self.assertEqual([s['kind'] for s in data['sources']], ['unread', 'resolution'])
            calls.append(data['timeout_seconds'])
            if len(calls) == 1:
                error = wait_client.TransportError('direct', OSError())
                error.transient = True
                raise error
            if len(calls) == 7:
                self.cli('C', 'send', self.room, body=b'done')
            status, result = exchange(session, action, dict(data, timeout_seconds=0), timeout)
            if not result['events']:
                clock[0] += min(60, calls[-1])
            return status, result

        with patch.object(WaitSession, '_exchange', step), patch.object(wait_client, 'sleep'), patch.object(
                wait_client, 'monotonic', side_effect=lambda: clock[0]), patch.dict(os.environ):
            os.environ.pop('YONDER_WAIT_BUDGET', None)
            result = self.cli('B', 'wait', '--room', self.room, '--format', 'json')
        self.assertEqual((result['kind'], result['elapsed_ms']), ('message', 300000))
        self.assertEqual(calls, [120] * 7)
        self.assertNotIn('checking', str(result))
        self.assertEqual(result['events'][0]['mail']['items'][0]['body'], 'done')
