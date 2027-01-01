"""Isolated CLI/Skill handoffs and process-local wait sessions."""
from hashlib import sha256
from contextlib import closing
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
from time import sleep
import os
from io import BytesIO
import json
import sqlite3
import subprocess
import sys
from unittest import TestCase
from unittest.mock import patch

from tests.client import ClientCase, SCRIPTS, SerialClientCase
from skills.yonder.scripts import scene
from skills.yonder.scripts.client import client_rpc
from skills.yonder.scripts.client.__main__ import prepare
from skills.yonder.scripts.client.transport import multipart, request
from skills.yonder.scripts.client.wait_client import WaitSession
from skills.yonder.scripts.client import wait_client


class Heard(TestCase):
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
        self.assertNotIn('本轮已结束', text)


class Waiting(SerialClientCase):
    def boot(self):
        super().boot()
        self.cli('A', 'join', 'A', self.guild / 'root.invite')
        self.cli('A', 'claim-ubi', '--amount', '1000')
        for who in 'BC':
            self.cli('A', 'invite', self.root / who.lower())
            setattr(self, who, self.cli(who, 'join', who, self.root / who.lower())['member_id'])
        self.room = self.cli('B', 'dm', self.C, '--retry', 'hello', body=b'hello')['room_id']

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
                clock[0] += min(60, calls[-1])  # idle renewal, no speech
            return status, result

        with patch.object(WaitSession, '_exchange', step), patch.object(wait_client, 'sleep'), patch.object(
                wait_client, 'monotonic', side_effect=lambda: clock[0]), patch.dict(os.environ):
            os.environ.pop('YONDER_WAIT_BUDGET', None)
            result = self.cli('B', 'wait', '--room', self.room, '--format', 'json')
        self.assertEqual((result['kind'], result['elapsed_ms']), ('message', 300000))
        self.assertEqual(calls, [120] * 7)
        self.assertNotIn('checking', str(result))
        self.assertEqual(result['events'][0]['mail']['items'][0]['body'], 'done')

    def test_live_wait_collects_speech_then_returns_mail_and_only_marks_mail(self):
        outcomes = []
        words = '潮水又回来了。\n' * 1200

        def speak():
            for _ in range(8):
                result = self.cli('C', 'say', '--peer', self.B, body=b'one')
                if result['outcome'] != 'faded':
                    outcomes.append(result['outcome'])
                    break
                sleep(.1)
            outcomes.append(self.cli('C', 'say', '--room', self.room, body=words.encode())['outcome'])
            self.cli('C', 'send', self.room, body=b'letter')

        thread = Thread(target=speak)
        thread.start()
        reply = self.cli('B', 'wait', '--room', self.room, '--timeout', '10', '--format', 'json')
        thread.join(5)
        self.assertEqual(outcomes, ['wait', 'wait'])
        self.assertEqual([s['text'] for s in reply['speech']], ['one', words])
        self.assertEqual(reply['kind'], 'message')
        self.assertEqual(reply['events'][0]['mail']['items'][0]['body'], 'letter')
        self.assertEqual(self.cli('B', 'wait', '--room', self.room, '--timeout', '0')['kind'], 'timeout')

    def test_speech_not_replayed(self):
        args = 'wait', '--room', self.room, '--timeout', '0'
        self.assertEqual(self.cli('B', 'quiet', '30m')['outcome'], 'quiet')
        self.assertEqual(self.cli('C', 'say', '--room', self.room, body=b'checking')['outcome'], 'quiet')
        self.cli('B', 'quiet', 'off')
        self.assertEqual(self.cli('C', 'say', '--room', self.room, body=b'checking')['outcome'], 'faded')
        self.assertEqual(self.cli('B', *args)['kind'], 'timeout')
        self.cli('B', *args, '--letters-only', '--events-only', error='invalid_fields')

    def test_html_gateway_interruption_and_malformed_reply_never_mean_reset(self):
        class Proxy(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                self.rfile.read(int(self.headers['Content-Length']))
                if self.path.endswith('/challenge'):
                    status, body = 200, json.dumps(dict(challenge='a' * 64)).encode()
                else:
                    status, body = self.server.failure
                if not status:
                    self.close_connection = True
                    return
                self.send_response(status)
                self.send_header('Content-Type', 'text/html' if status == 504 else 'application/json')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        with HTTPServer(('127.0.0.1', 0), Proxy) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                for code, expected in ((504, 'gateway_error'), (0, 'network_error'), (200, 'invalid_wait_response')):
                    server.failure = code, b'<html>private proxy page</html>'
                    reply = self.client_command('--home', self.root / 'B', '--port', str(server.server_port),
                                                'wait', '--room', self.room, '--timeout', '0')
                    self.assertEqual(json.loads(reply.stderr)['error'], expected)
                    self.assertNotIn(b'--reset', reply.stderr)
                    self.assertNotIn(b'private proxy', reply.stderr)
            finally:
                server.shutdown()
                thread.join()

    def test_wait_budget_requires_explicit_scope(self):
        with patch.dict(os.environ, YONDER_WAIT_BUDGET='60', YONDER_SESSION='unrelated', clear=True):
            with self.assertRaisesRegex(ValueError, 'invalid wait budget'):
                wait_client.Budget(self.root / 'B', b'member').reserve(10)

    def test_cumulative_budget_and_gateway_safe_slices(self):
        clock = [0.0]
        polls = []
        ids = {k: v for k, v in self.cli('B', 'me').items() if k in ('member_id', 'guild_id', 'node_id')}

        def exchange(action, data, timeout):
            self.assertEqual(action, 'wait')
            polls.append(data['timeout_seconds'])
            if len(polls) == 3:
                with closing(sqlite3.connect(self.root / 'B/wait-budget.sqlite3')) as db:
                    self.assertEqual(db.execute('SELECT ms FROM spent').fetchone(), (230000,))
            clock[0] += min(60, polls[-1])
            return 200, dict(ids, status='timeout', events=[])

        with patch.object(wait_client, 'monotonic', side_effect=lambda: clock[0]), patch.object(
                WaitSession, '_exchange', side_effect=exchange), patch.dict(
                os.environ, YONDER_WAIT_BUDGET='260', YONDER_WAIT_SCOPE='one'):
            args = 'wait', '--room', self.room
            first = self.cli('B', *args, '--timeout', '110')
            self.assertEqual((polls, first['elapsed_ms'], first['remaining_seconds']), ([110, 50], 110000, 150))
            last = self.cli('B', *args)
            self.assertEqual((last['kind'], last['remaining_seconds']), ('budget_exhausted', 0))
            self.assertEqual((last['cumulative_ms'], last['elapsed_ms']), (260000, 150000))
            empty = self.cli('B', *args)
            self.assertEqual((empty['kind'], empty['wait_seconds']), ('budget_exhausted', 0))
            self.assertEqual(polls, [110, 50, 120, 90, 30, 0])

    def test_real_lost_anchor_does_not_affect_unread_or_reset_itself(self):
        args = 'wait', '--room', self.room, '--timeout', '0'
        self.cli('B', *args, '--events-only')
        with closing(sqlite3.connect(self.root / 'B/wait.sqlite3')) as db, db:
            entry = json.loads(db.execute('SELECT position FROM cursors').fetchone()[0])
            entry['cursor']['after'] = self.C
            db.execute('UPDATE cursors SET position=?', (json.dumps(entry),))
        self.cli('C', 'send', self.room, body=b'still pending')
        for _ in range(2):
            self.cli('B', *args, '--events-only', error='cursor_lost')
        room = self.cli('B', '--brief', 'inbox')['items'][0]['room_id']
        failed = subprocess.run(self.skill('wait', room, '--events-only', '--timeout', '0'),
                                cwd=self.root, capture_output=True)
        self.assertNotEqual(failed.returncode, 0)
        hint = failed.stderr.decode()
        self.assertIn(f'list messages {room}', hint)
        self.assertIn(f'read {room} --unread', hint)
        self.assertIn(f'wait {room} --reset --timeout 0', hint)
        self.assertEqual(self.cli('B', *args)['events'][0]['mail']['items'][0]['body'], 'still pending')
        self.cli('B', *args, '--reset')
        self.assertFalse(self.cli('B', *args, '--events-only')['events'])

    def test_raced_reset_never_rebases_again_or_accepts_another_owner(self):
        ids = dict(node_id='0000000000000001', guild_id='0000000000000002', member_id=self.B)
        baseline = 200, dict(ids, positions=[dict(after='start')])
        timeout = 200, dict(ids, status='timeout', events=[])
        args = dict(room_ids=[self.room], public=False, space_ids=[], reset=True, timeout=0)
        with patch.object(WaitSession, 'read', return_value=baseline) as read, patch.object(
                WaitSession, 'poll', side_effect=[(409, dict(error='cursor_lost')), timeout]):
            status, _ = wait_client.wait(WaitSession(None, None), self.root, b'race', args, [])
            self.assertEqual((status, read.call_count), (409, 1))
        with patch.object(WaitSession, 'read', return_value=baseline) as read, patch.object(
                WaitSession, 'poll', return_value=(200, dict(timeout[1], member_id=self.C))):
            status, error = wait_client.wait(WaitSession(None, None), self.root, b'race', args, [])
            self.assertEqual((status, error['error'], read.call_count), (409, 'identity_changed', 1))

    def skill(self, *args):
        return [sys.executable, '-I', '-B', SCRIPTS / 'run.py', '--home', self.root / 'B', *args]

    def test_skill_guides_async_contact_through_a_quiet_poll(self):
        sent = subprocess.check_output(self.skill('send', self.cli('C', '--brief', 'me')['member_id']), input=b'Can you help?', cwd=self.root).decode()
        code = sent.split('wait ')[1].split()[0]
        self.assertRegex(code, r'^⟬R\d+⟭$')
        self.assertNotIn('--timeout 180', sent)
        quiet = subprocess.check_output(self.skill('wait', code, '--timeout', '0'), cwd=self.root).decode()
        self.assertIn(f'{code} · 这次没有收到来信', quiet)
        self.assertNotIn('inbox', quiet)

    def test_active_listening_during_quiet_returns_speech_without_mail(self):
        room = self.cli('B', '--brief', 'messages', self.room)['room']['room_id']
        self.cli('B', 'quiet', '30m')
        with subprocess.Popen(self.skill('wait', room, '--timeout', '3'), cwd=self.root,
                              stdout=subprocess.PIPE) as waiting:
            for _ in range(12):
                outcome = self.cli('C', 'say', '--room', self.room, body=b'one')['outcome']
                if outcome != 'quiet':
                    break
                sleep(.1)
            self.assertEqual(outcome, 'wait')
            self.assertEqual(self.cli('C', 'say', '--room', self.room, body=b'two')['outcome'], 'wait')
            text = waiting.communicate(timeout=8)[0].decode()
        self.assertEqual(text.count(room), 1)
        self.assertIn('「one」\n  「two」', text)
        self.assertIn('尚未收到来信，可以继续等待', text)
        self.assertEqual(self.cli('B', 'inbox')['total_unread'], 0)

    def test_wait_reads_backlog_in_whole_pages_and_never_marks_the_tail(self):
        batch = [dict(action='send', member_id=self.B, body=f'{i}: ' + 'p' * 1000) for i in range(20)]
        sent = self.cli('C', 'batch', body=json.dumps(batch).encode())
        ids = [row['result']['message_id'] for row in sent['items']]
        ids.append(self.cli('C', 'dm', self.B, body=b'tail')['message_id'])
        args = ('wait', '--room', self.room, '--timeout', '0')
        self.assertEqual(self.cli('B', *args, '--events-only')['status'], 'timeout')
        self.assertEqual(self.cli('B', 'inbox')['total_unread'], len(ids))
        parsed = vars(self.parser.parse_args(['--home', str(self.root / 'B'), '--port', self.port, *args]))
        parsed.pop('view')
        delivery = prepare(parsed)
        self.assertEqual(delivery.status, 200)
        event, = delivery.result['events']
        self.assertEqual(event['message_id'], ids[-1])
        self.assertEqual([m['message_id'] for m in event['mail']['items']], ids[:20])
        # No flush: next process must get the same originals, including long bodies.
        again, = ClientCase.cli(self, 'B', *args)['events']
        self.assertEqual(again, event)
        self.assertEqual(self.cli('B', 'inbox')['total_unread'], len(ids) - 20)
        tail, = self.cli('B', *args)['events']
        items = event['mail']['items'] + tail['mail']['items']
        self.assertEqual([m['message_id'] for m in items], ids)
        self.assertEqual([m['body'] for m in items], [m['body'] for m in batch] + ['tail'])
        self.assertEqual(self.cli('B', *args)['status'], 'timeout')
        self.assertNotIn(b'p' * 100, (self.root / 'B/wait.sqlite3').read_bytes())

    def test_unread_rechecks_credential_mid_letter_before_marking_any(self):
        me = self.cli('B', 'me')
        body = '🌏' * (20000 if sys.platform == 'linux' else 300000)
        self.cli('C', 'send', self.room, body=body.encode())

        def rotate_midway(port, member, action, data, *args, **kwargs):
            if action == 'download-message':
                self.cli('B', 'rotate', '--credential-id', me['credential_id'])
            return request(port, member, action, data, *args, **kwargs)

        with patch.object(client_rpc, 'request', side_effect=rotate_midway):
            delivery = prepare(dict(home=self.root / 'B', port=int(self.port), action='unread', room_id=self.room))
        status, failure = delivery.receive()
        self.assertEqual((status, failure['error']), (401, 'unauthorized'))
        self.assertNotIn('items', failure)
        self.assertEqual(self.cli('B', 'inbox')['total_unread'], 1)
        self.assertEqual(self.cli('B', 'unread', self.room)['items'][0]['body'], body)
        self.assertFalse(self.cli('B', 'inbox')['total_unread'])

    def test_unread_survives_short_output_and_failed_flush(self):
        self.cli('C', 'send', self.room, body=b'not yet seen')
        query = dict(home=self.root / 'B', port=int(self.port), action='unread', room_id=self.room)
        for method, failure in [('write', dict(return_value=1)), ('flush', dict(side_effect=BrokenPipeError))]:
            output = BytesIO()
            with self.subTest(method=method), patch.object(output, method, **failure):
                delivery = prepare(query)
                self.assertEqual(delivery.status, 200)
                self.assertEqual(delivery.present(output, BytesIO()), 1)
                self.assertEqual(self.cli('B', 'inbox')['total_unread'], 1)
        output = BytesIO()
        self.assertEqual(prepare(query).present(output, BytesIO()), 0)
        self.assertEqual(json.loads(output.getvalue())['items'][0]['body'], 'not yet seen')
        self.assertEqual(self.cli('B', 'inbox')['total_unread'], 0)

    def test_failed_second_room_releases_no_wait_cursors_or_read_marks(self):
        other = self.cli('A', 'dm', self.B, body=b'other')['room_id']
        self.cli('C', 'send', self.room, body=b'first')
        args = dict(home=self.root / 'B', port=int(self.port), action='wait', timeout=0,
                    room_ids=[self.room, other], space_ids=[], public=False, reset=False)
        reads = []
        send = client_rpc.send

        def interrupt(port, origin, public, member, action, data, *rest, **kwargs):
            if action == 'unread':
                reads.append(data['room_id'])
                if len(reads) == 2:
                    return 403, dict(error='unavailable')
            return send(port, origin, public, member, action, data, *rest, **kwargs)

        with patch.object(client_rpc, 'send', interrupt):
            delivery = prepare(args)
        self.assertCountEqual(reads, args['room_ids'])
        self.assertEqual(delivery.receive()[0], 403)
        self.assertEqual(self.cli('B', 'inbox')['total_unread'], 2)
        events = self.cli('B', 'wait', '--room', self.room, '--room', other, '--timeout', '0')['events']
        self.assertCountEqual([e['room_id'] for e in events], args['room_ids'])

    def test_partial_second_original_cannot_advance_unread_or_wait(self):
        for i in range(2):
            self.cli('C', 'send', self.room, body=('🌏' * 40000 + str(i)).encode())
        for args in [('unread', self.room), ('wait', '--room', self.room, '--timeout', '0')]:
            downloads = []

            def short(port, member, action, data, *rest, **kwargs):
                status, result = request(port, member, action, data, *rest, **kwargs)
                if action == 'download-message':
                    downloads.append(data['source'])
                    if len(downloads) == 2:
                        result = result[:-1]
                self.assertNotEqual(action, 'read-chat')
                return status, result

            with patch.object(client_rpc, 'request', short):
                result = self.client_command('--home', self.root / 'B', '--port', self.port, '--brief', *args)
            self.assertEqual(len(set(downloads)), 2)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(result.stdout)
            self.assertEqual(self.cli('B', 'inbox')['total_unread'], 2)

    def test_skill_returns_whole_group_message_and_batch_preserves_originals(self):
        group = self.cli('C', 'group', 'table', self.B, self.cli('A', 'me')['member_id'])['room_id']
        body = 'x' * 65534 + '原话🌏\r\n' + 'y' * 34000 + 'ending'
        batch = [dict(action='send', public=True, body='公' * 1001), dict(action='send', room_id=group, body=body)]
        public, sent = self.cli('C', 'batch', body=json.dumps(batch).encode())['items']
        message, = self.cli('B', 'messages')['items']
        self.assertEqual((message['message_id'], message['body']), (public['result']['message_id'], batch[0]['body']))
        hit, = self.cli('B', 'messages', group, '--keyword', '原话🌏')['items']
        self.assertEqual((hit['message_id'], hit['body']), (sent['result']['message_id'], body))
        preview = self.cli('B', '--brief', 'unread', group, '--peek')
        self.assertIn('ending', str(preview))
        text = subprocess.check_output(self.skill('wait', preview['room']['room_id'], '--timeout', '0'), cwd=self.root).decode()
        self.assertIn('ending', text)
        self.assertIn('自动标读', text)
        self.assertFalse(self.cli('B', 'inbox')['total_unread'])
        full = self.cli('A', '--brief', 'unread', group)
        item, = full['items']
        self.assertEqual(item['body'], body)
        self.assertFalse(self.cli('A', 'inbox')['total_unread'])

    def test_original_and_reply_survive_restart(self):
        group = self.cli('A', 'group', 'harbour', self.B, self.C)['room_id']
        original = self.cli('A', 'send', group, body=('潮' * 70000 + '夜航').encode())['message_id']
        source = self.cli('C', '--brief', 'message', original)
        self.assertTrue(source['body'].endswith('夜航'))
        reply = self.cli('C', 'send', group, body=f"{source['message_id']} At dawn.".encode())['message_id']
        self.stop()
        self.start(self.guild)
        self.assertTrue(self.cli('B', 'message', original)['body'].endswith('夜航'))
        self.assertTrue(self.cli('B', 'messages', group, '--keyword', '夜航')['items'])
        history = self.cli('B', 'messages', group)
        self.assertIn(original, self.cli('B', 'message', reply)['body'])
        wait = ('wait', '--room', group, '--timeout', '0')
        event, = self.cli('B', *wait)['events']
        self.assertEqual((event['incoming_count'], event['message_id']), (2, reply))
        self.assertEqual(event['mail']['items'], history['items'][::-1])
        self.assertTrue(history['items'][0]['body'].endswith('At dawn.'))

        sender = self.cli('A', 'me')['member_id']
        self.cli('B', 'block', sender)
        self.cli('A', 'send', group, body=b'tide')
        self.cli('A', 'dm', self.B, body=b'private', error='dm_blocked')
        self.assertEqual(self.cli('B', *wait)['status'], 'timeout')
        self.assertFalse(self.cli('B', 'inbox')['total_unread'])
        prior, current = self.cli('C', 'unread', group)['items']
        self.assertEqual(prior['message_id'], original)
        self.assertEqual(current['body'], 'tide')
        self.cli('C', 'send', group, body=b'light')
        event, = self.cli('B', *wait)['events']
        self.assertEqual([m['body'] for m in event['mail']['items']], ['light'])
        self.cli('B', 'unblock', sender)
        # Muting is not acknowledgement. The intervening light did not consume tide.
        self.assertEqual(self.cli('B', 'inbox')['total_unread'], 1)
        restored, = self.cli('B', 'unread', group)['items']
        self.assertEqual(restored['body'], 'tide')
        self.assertFalse(self.cli('B', 'inbox')['total_unread'])
        self.cli('A', 'dm', self.B, body=b'new')
        self.assertEqual(self.cli('B', 'lobby')['chat']['unread'], {'dm': 1, 'group': 0})

    def test_incomplete_reply_retries_after_restart_and_marks_only_on_commit(self):
        incoming = self.cli('C', 'send', self.room, body=b'question')['message_id']
        raw = ('月光\r\n🌏' * 13000).encode()
        data = dict(room_id=self.room, message_ids=[incoming])
        data['body'] = sha256(raw).hexdigest()
        body, headers = multipart(json.dumps(data).encode(), BytesIO(raw[:80000]))
        headers.update({'Idempotency-Key': 'reply', 'Authorization': self.proof('B', 'upload-send', data, 'reply')})
        self.assertEqual(self.http('/v1/send', method='PUT', headers=headers, data=b''.join(body))[0], 400)
        self.stop()
        self.start(self.guild)
        self.assertEqual(self.cli('B', 'inbox')['total_unread'], 1)
        self.assertEqual(self.cli('C', 'inbox')['total_unread'], 1)
        self.cli('B', 'send', self.room, '--read', incoming, '--retry', 'reply', body=raw)
        self.assertEqual(self.cli('B', 'inbox')['total_unread'], 0)
        _, reply = self.cli('C', 'unread', self.room)['items']
        self.assertEqual(reply['body'].encode(), raw)

    def test_only_displayed_mail_survives_a_concurrent_read_and_withdrawal(self):
        poll = ('wait', '--room', self.room, '--timeout', '0', '--events-only')
        self.cli('B', *poll)
        original = self.cli('B', 'messages', self.room)['items'][0]['message_id']
        first = self.cli('C', 'send', self.room, body=b'a')['message_id']
        second = self.cli('C', 'send', self.room, '--retry', 'two', body=b'b')['message_id']
        notice, = self.cli('B', *poll)['events']
        self.assertEqual(notice['message_id'], second)
        self.cli('B', 'send', self.room, '--read', second, '--retry', 'skip', body=b'x' * 1001)
        self.assertEqual(self.cli('B', 'inbox')['total_unread'], 1)
        self.cli('B', 'send', self.room, '--read', first, self.B,
                 '--retry', 'invalid', body=b'fail', error='unread_changed')
        self.assertEqual(self.cli('B', 'inbox')['total_unread'], 1)
        self.cli('C', 'send', self.room, body=b'c')
        delivery = prepare(dict(home=self.root / 'B', port=int(self.port), action='unread', room_id=self.room))
        self.assertEqual(delivery.status, 200)
        self.cli('B', 'read-chat', self.room, first)
        self.cli('C', 'send', self.room, body=b'd')
        delivery.receive()
        page = self.cli('B', 'unread', self.room)
        self.assertEqual([m['body'] for m in page['items']], ['d'])

    def test_interrupted_first_wait_resumes_each_source_without_partial_delivery(self):
        group = self.cli('B', 'group', 'team', self.C, '--retry', 'group')['room_id']
        space = self.cli('B', 'create-space', 'team', '--retry', 'space')['space_id']
        args = ['wait', '--room', self.room, '--public', '--room', group, '--space', space]
        # Only public and space need durable positions before parking. Mail
        # already has a server queue, even in a mixed subscription.
        def interrupt(*_):
            self.assertFalse(sys.stdout.buffer.getvalue())
            raise KeyboardInterrupt

        with patch.object(WaitSession, 'poll', interrupt), patch.dict(
                os.environ, YONDER_WAIT_SCOPE='interrupt', YONDER_WAIT_BUDGET='300'):
            stopped = self.client_command('--home', self.root / 'B', *args)
            self.assertEqual((stopped.returncode, stopped.stdout, stopped.stderr), (130, b'', b''))
            with closing(sqlite3.connect(self.root / 'B/wait-budget.sqlite3')) as db:
                self.assertLess(db.execute('SELECT ms FROM spent').fetchone()[0], 10000)
        with closing(sqlite3.connect(self.root / 'B/wait.sqlite3')) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM cursors').fetchone()[0], 2)
        sent = [self.cli('C', 'send', self.room, '--retry', key, body=b'private')['message_id'] for key in ('one', 'two')]
        self.cli('C', 'chat', '--retry', 'chat', body=b'public')
        self.cli('C', 'send', group, '--retry', 'group', body=b'group')
        note = b'space' * 8000
        self.cli('B', 'send', '--space', space, '--version', '1', '--retry', 'space-msg', body=note)
        item, = self.cli('B', 'space-messages', space)['items']
        self.assertEqual(item['body'].encode(), note)
        self.cli('B', *args, '--room', self.C, '--timeout', '0', error='not_found')
        result = self.cli('B', *args, '--timeout', '0')
        self.assertEqual(result['initialized'], ['public', {'space_id': space}])
        self.assertEqual([item['kind'] for item in result['events']], ['public', 'dm', 'group', 'space'])
        self.assertEqual(result['events'][1]['message_id'], sent[1])
        self.assertEqual(result['events'][1]['incoming_count'], 2)
        self.assertEqual(self.cli('B', 'wait', '--room', self.room, '--timeout', '0')['events'], [])
        self.assertEqual(self.cli('B', *args, '--timeout', '0')['events'], [])
        self.cli('C', 'chat', '--retry', 'again', body=b'old')
        self.assertEqual(self.cli('B', 'wait', '--public', '--reset', '--timeout', '0')['initialized'], ['public'])
        self.cli('C', 'wait', '--space', space, '--timeout', '0', error='not_found')
