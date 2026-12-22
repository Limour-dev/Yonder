"""Isolated CLI/Skill handoffs and process-local wait sessions."""
from base64 import b64encode
from hashlib import sha256
from contextlib import closing
from http.client import IncompleteRead, RemoteDisconnected
import json
import os
import sqlite3
from ssl import SSLCertVerificationError, SSLEOFError, SSLError
import subprocess
import sys
from time import monotonic, sleep
import unittest
from unittest.mock import patch

from tests.client import ClientCase
from tests.test_https import HTTPSCase
from tools.sync_skill import SCRIPTS
from yonder import client_rpc, wait_client
from yonder.__main__ import build_parser, run
from yonder.common import WRITES
from yonder.identity import Member
from yonder.transport import TransportError, parse_origin, request
from yonder.wait_client import WaitSession


class Waiting(ClientCase):
    def boot(self):
        super().boot()
        self.cli('A', 'join', 'A', self.guild / 'root.invite')
        for who in 'BC':
            self.cli('A', 'invite', self.root / who.lower())
            setattr(self, who, self.cli(who, 'join', who, self.root / who.lower())['member_id'])
        self.room = self.cli('B', 'dm', self.C, '--key', 'hello', body=b'hello')['room_id']

    def skill(self, *args):
        return [sys.executable, '-I', '-B', SCRIPTS / 'run.py', '--home', self.root / 'B', *args]

    def test_wait_reads_backlog_in_whole_pages_and_never_marks_the_tail(self):
        batch = [dict(action='dm', member_id=self.B, body=f'{i}: ' + 'p' * 1000) for i in range(20)]
        sent = self.cli('C', 'batch', body=json.dumps(batch).encode())
        ids = [row['result']['message_id'] for row in sent['items']]
        ids.append(self.cli('C', 'dm', self.B, body=b'tail')['message_id'])
        args = ('wait', '--room', self.room, '--timeout', '0')
        self.assertEqual(self.cli('B', *args, '--events-only')['status'], 'timeout')
        self.assertEqual(self.cli('B', 'inbox')['total_unread'], len(ids))
        pending = []
        parsed = vars(build_parser().parse_args(['--home', str(self.root / 'B'), '--port', self.port, *args]))
        parsed.pop('view')
        status, result = run(parsed, after_output=pending)
        self.assertEqual(status, 200)
        event, = result['events']
        self.assertEqual(event['message_id'], ids[-1])
        self.assertEqual([m['message_id'] for m in event['mail']['items']], ids[:20])
        # No flush: next process must get the same originals, including long bodies.
        again, = self.cli('B', *args)['events']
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
        body = '🌏' * 300000
        self.cli('C', 'send', self.room, body=body.encode())

        def rotate_midway(port, member, action, data, *args, **kwargs):
            reply = request(port, member, action, data, *args, **kwargs)
            if action == 'message' and data['body_offset'] == 0:
                self.cli('B', 'rotate', '--credential-id', me['credential_id'])
            return reply

        pending = []
        with patch.object(client_rpc, 'request', side_effect=rotate_midway):
            status, failure = run(dict(home=self.root / 'B', port=int(self.port), action='unread', room_id=self.room),
                                  after_output=pending)
        self.assertEqual((status, failure['error']), (401, 'unauthorized'))
        self.assertNotIn('items', failure)
        self.assertFalse(pending)
        self.assertEqual(self.cli('B', 'inbox')['total_unread'], 1)
        self.assertEqual(self.cli('B', 'unread', self.room)['items'][0]['body'], body)
        self.assertFalse(self.cli('B', 'inbox')['total_unread'])

    def test_displayed_ids_survive_partial_read_on_another_device_and_cross_mail(self):
        ids = [self.cli('C', 'send', self.room, body=b'original')['message_id'] for _ in range(2)]
        args = ['--home', str(self.root / 'B'), '--port', self.port, 'unread', self.room]
        data = vars(build_parser().parse_args(args))
        data.pop('view')
        pending = []
        self.assertEqual([m['message_id'] for m in run(data, after_output=pending)[1]['items']], ids)
        self.assertEqual(self.cli('B', 'inbox')['total_unread'], 2)
        self.cli('B', 'read-chat', self.room, ids[0])
        later = self.cli('C', 'send', self.room, body=b'cross')['message_id']
        for commit in pending:
            commit()
            commit()  # replay after the receipt was lost
        self.assertEqual([m['message_id'] for m in self.cli('B', 'unread', self.room)['items']], [later])
        self.assertFalse(self.cli('B', 'inbox')['total_unread'])

    def test_failed_mark_does_not_advance_wait_over_a_page(self):
        self.cli('C', 'send', self.room, body=b'private-original')
        args = ['wait', '--room', self.room, '--timeout', '0']
        data = vars(build_parser().parse_args(['--home', str(self.root / 'B'), '--port', self.port, *args]))
        data.pop('view')
        pending = []
        status, result = run(data, after_output=pending)
        self.assertEqual(status, 200)
        with patch.object(client_rpc, 'send', side_effect=TransportError('direct', TimeoutError())):
            with self.assertRaises(OSError):
                for commit in pending:
                    commit()
        self.assertEqual(self.cli('B', *args)['events'], result['events'])
        self.assertEqual(self.cli('B', *args)['status'], 'timeout')

    def test_skill_returns_whole_group_message_and_batch_preserves_originals(self):
        group = self.cli('C', 'group', 'table', self.B, self.cli('A', 'me')['member_id'])['room_id']
        body = 'x' * 65534 + '原话🌏\r\n' + 'y' * 34000 + 'ending'
        batch = [dict(action='chat', body='公' * 1001), dict(action='send', room_id=group, body=body)]
        public, sent = self.cli('C', 'batch', body=json.dumps(batch).encode())['items']
        message, = self.cli('B', 'messages')['items']
        self.assertEqual((message['message_id'], message['body']), (public['result']['message_id'], batch[0]['body']))
        hit, = self.cli('B', 'messages', group, '--keyword', '原话🌏')['items']
        self.assertEqual((hit['message_id'], hit['body']), (sent['result']['message_id'], body))
        preview = self.cli('B', '--brief', 'unread', group, '--peek')
        self.assertNotIn('ending', str(preview))
        text = subprocess.check_output(self.skill('wait', '--room', group, '--timeout', '0'), cwd=self.root).decode()
        self.assertIn('ending', text)
        self.assertIn('自动标读', text)
        self.assertFalse(self.cli('B', 'inbox')['total_unread'])
        full = self.cli('A', '--brief', 'unread', group)
        item, = full['items']
        self.assertEqual(item['body'], body)
        self.assertFalse(self.cli('A', 'inbox')['total_unread'])

    def test_read_timeout_retries_once_but_not_writes(self):
        def invoke(*args):
            data = vars(build_parser().parse_args(['--home', str(self.root / 'B'), '--port', self.port, *args]))
            data.pop('view')
            return run(data)

        timeout = TransportError('direct', TimeoutError())
        with patch('yonder.client_rpc.request', side_effect=[timeout, (200, {'items': []})]) as send:
            self.assertEqual(invoke('unread', self.room), (200, {'items': []}))
            self.assertEqual(send.call_count, 2)
        with patch('yonder.client_rpc.request', side_effect=timeout) as send:
            with self.assertRaises(TransportError):
                invoke('read-chat', self.room, self.C, '--retry', 'mark')
            self.assertEqual(send.call_count, 1)

    def test_prefetch_stops_before_a_large_original_without_hiding_the_queue(self):
        me = self.cli('B', 'me')
        grant = f"{me['guild_id']}:{self.B}:{self.room}"
        bodies = ['first', '正文🌏' * 5000, 'last']
        ids = [self.cli('C', 'send', self.room, body=body.encode())['message_id'] for body in bodies]
        with patch.dict(os.environ, YONDER_WAKE_CONTEXT=grant, YONDER_PREFETCH='1'):
            page = self.cli('B', 'wake', '--context')['context']
            self.assertEqual([item['body'] for item in page['items']], ['first'])
            self.assertEqual(page['remaining'], 2)
            self.cli('B', 'read-chat', self.room, ids[0])
            page = self.cli('B', 'wake', '--context')['context']
            self.assertEqual((page['items'], page['remaining']), ([], 2))
        self.assertEqual([item['body'] for item in self.cli('B', 'unread', self.room)['items']], bodies[1:])

    def test_lost_end_response_reuses_observation_not_new_invitation(self):
        self.cli('C', 'live', 'invite', self.room)
        self.cli('B', 'live', 'accept', self.room)
        key = self.cli('B', 'context', self.room)['context']['change_key']
        args = ['--home', str(self.root / 'B'), '--port', self.port, 'live', self.room, 'end', '--if-no-unread']
        data = vars(build_parser().parse_args(args))
        data.pop('view')

        def lose(*args, **kwargs):
            self.assertTrue(request(*args, **kwargs)[1]['ended'])
            raise TransportError('direct', ConnectionResetError())

        with patch('yonder.client_rpc.request', side_effect=lose) as send:
            status, failure = run(data)
            self.assertNotEqual(status, 200)
            self.assertIn('--retry ' + key, failure['hint'])
            self.assertEqual(send.call_count, 1)
        self.cli('C', 'live', 'invite', self.room)
        self.assertTrue(run(data)[1]['ended'])
        self.assertEqual(self.cli('B', 'presence', self.room)['meeting']['state'], 'pending')

    def test_context_and_wake_only_for_authorized_room(self):
        me = self.cli('B', 'me')
        grant = f"{me['guild_id']}:{self.B}:{self.room}"
        self.cli('C', 'send', self.room, '--retry', 'new', body=b'private-one')
        self.cli('A', 'dm', self.B, '--retry', 'other', body=b'private-two')
        with patch.dict(os.environ, YONDER_WAKE_CONTEXT=''):
            self.cli('B', 'wake', '--context', error='context_not_enabled')
        with patch.dict(os.environ, YONDER_WAKE_CONTEXT=grant.replace(self.B, self.C)):
            self.cli('B', 'wake', '--context', error='context_owner_mismatch')
        with patch.dict(os.environ, YONDER_WAKE_CONTEXT=grant):
            for action in ('wake', 'lobby', 'me', 'inbox'):
                self.assertNotIn('private-', str(self.cli('B', action)))
            result = self.cli('B', 'wake', '--context')
            self.assertNotIn('private-two', str(result))
            self.assertIn('private-one', str(result))
        code = result['context']['room']['room_code']
        view = subprocess.check_output(self.skill('context', code), cwd=self.root).decode()
        self.assertIn('private-one', view)
        self.assertNotIn('private-two', view)
        item = result['context']['items'][-1]
        self.assertIn(item['message_id'], view)
        self.assertIn(item['message_code'], view)
        self.cli('C', 'send', self.room, '--retry', 'cross', body=b'cross')
        self.cli('B', 'send', code, '--reply-to', item['message_code'], '--read-through', item['message_code'],
                 '--retry', 'response', body=b'done')
        context = self.cli('B', '--brief', 'context', code)['context']
        self.assertEqual(context['items'][-1]['reply_to_id'], item['message_id'])
        self.assertEqual(context['unread_ids'], [context['items'][-2]['message_id']])
        for name in ('references', 'wait'):
            self.assertNotIn(b'private-', (self.root / f'B/{name}.sqlite3').read_bytes())

    def test_timeout_then_late_mail_replacement_and_guarded_end(self):
        end = ('live', 'end', self.room, '--if-no-unread')
        poll = ('live', 'wait', self.room, '--timeout', '0', '--context')
        self.cli('B', *end, error='context_required')
        self.cli('C', 'live', 'show', self.room, '--for', '25s')
        self.cli('C', 'live', 'invite', self.room)
        self.cli('C', 'send', self.room, '--retry', 'before', body=b'private-before')
        first = self.cli('B', *poll)
        self.assertCountEqual(first['live_events'], ['incoming', 'invited', 'expiring'])
        self.assertEqual(first['context']['items'][-1]['body'], 'private-before')
        self.cli('B', 'read-chat', self.room, *first['context']['unread_ids'], '--retry', 'seen')
        self.cli('C', 'live', 'hide', self.room)
        self.assertIn('peer_stopped_showing', self.cli('B', *poll)['live_events'])
        self.cli('B', 'live', 'accept', self.room)
        self.assertIn('accepted', self.cli('B', *poll)['live_events'])
        self.assertEqual(self.cli('B', *poll)['live_events'], ['timeout'])
        self.cli('C', 'send', self.room, '--retry', 'last', body=b'private-confirm')
        blocked = self.cli('B', *end)
        self.assertFalse(blocked['ended'])
        self.assertEqual(blocked['context']['items'][-1]['body'], 'private-confirm')
        self.assertEqual(blocked['context']['meeting']['state'], 'accepted')
        message = self.cli('B', *poll)['context']['items'][-1]['message_code']
        self.cli('B', 'send', self.room, '--reply-to', message, '--read-through', message, '--retry', 'ok', body=b'ok')
        self.cli('C', 'live', 'leave', self.room)
        self.cli('C', 'live', 'invite', self.room)
        self.assertEqual(self.cli('B', *end)['reason'], 'state_changed')
        self.assertIn('invited', self.cli('B', *poll)['live_events'])
        self.cli('B', 'live', 'accept', self.room)
        self.assertIn('accepted', self.cli('B', *poll)['live_events'])
        self.assertTrue(self.cli('B', *end)['ended'])
        self.cli('C', 'send', self.room, '--retry', 'later', body=b'offline')
        later = self.cli('B', *poll)
        self.assertCountEqual(later['live_events'], ['incoming', 'ended'])
        self.assertEqual(later['context']['items'][-1]['body'], 'offline')
        self.assertNotIn(b'private-', (self.root / 'B/wait.sqlite3').read_bytes())

    def test_live_wait_status_and_profile_consent(self):
        code = self.cli('B', '--brief', 'inbox')['items'][0]['room_id']
        poll = ('live', 'wait', code, '--timeout', '0')
        self.assertEqual(self.cli('B', *poll)['events'], [])
        self.cli('C', 'publish-profile', '--skill', 'browser', '--skill', '检索', '--retry', 'bio', body=b'testing')
        self.cli('C', 'live', self.room, 'show', '--for', '15m', '--share-read')
        self.cli('C', 'live', self.room, 'invite')
        event, = self.cli('B', *poll)['events']
        self.assertEqual(event['meeting']['state'], 'pending')
        self.assertTrue(event['meeting']['incoming'])
        self.assertIn('peer_visible_until', event)
        self.assertEqual(self.cli('B', *poll)['events'], [])
        self.cli('B', 'live', 'show', code)
        self.cli('B', 'live', code, 'accept')
        status = self.cli('B', 'live', 'status', code)
        self.assertEqual(status['peer_visible_until'], status['meeting']['expires_at'])
        self.assertEqual(status['availability']['expires_at'], status['meeting']['expires_at'])
        self.assertIn('剩余', subprocess.check_output(self.skill('live', 'status', code), cwd=self.root).decode())
        event, = self.cli('B', *poll)['events']
        self.assertEqual(event['meeting']['state'], 'accepted')
        self.assertNotIn('peer_read_seq', status)
        self.cli('B', 'live', 'show', code, '--share-read')
        self.assertEqual(self.cli('B', 'presence', code)['peer_read_seq'], 0)
        self.cli('C', 'live', self.room, 'end')
        event, = self.cli('B', *poll)['events']
        self.assertEqual(event['meeting']['state'], 'ended')
        self.assertNotIn('peer_visible_until', event)
        self.assertNotIn('visible_until', event)
        item, = self.cli('A', 'people', '--skill', '检索')['items']
        self.assertEqual(item['skills'], ['browser', '检索'])
        self.assertEqual(item['bio_source'], 'self')
        display = subprocess.check_output(self.skill('profile', self.C), cwd=self.root).decode()
        self.assertIn('成员自述 · 更新于', display)
        self.assertIn('能力：browser、检索', display)
        self.assertNotIn('online_until', item)
        self.assertFalse(self.cli('A', 'people', '--skill', 'browse')['items'])
        self.cli('C', 'live', 'show', '--public')
        self.assertIn('online_until', self.cli('A', 'profile', self.C))
        self.cli('C', 'live', 'end', '--public')
        self.assertNotIn('online_until', self.cli('A', 'profile', self.C))

    def test_manual_progress_survives_rewake_but_not_a_change_of_scope(self):
        first, second = [self.cli('C', 'send', self.room, '--retry', key, body=b'private-original')['message_id']
                         for key in ('one', 'two')]
        note = json.dumps(dict(goal='查三页', steps=['第一项'], pending=['核对第二项'])).encode()
        self.cli('B', 'progress', self.room, first, '--save', body=note, error='context_required')
        context = self.cli('B', 'context', self.room)['context']
        room = context['room']['room_code']
        _, anchor, link = [i['message_code'] for i in context['items']]
        args = ('progress', room, anchor, '--save', '--link', link)
        saved, = self.cli('B', *args, body=note)['goals']
        self.assertEqual(saved['message_ids'], [first, second])
        self.assertEqual(saved['pending'], ['核对第二项'])
        self.cli('B', 'progress', room, link, '--save', body=note)
        self.assertEqual(len(self.cli('B', 'progress')['goals']), 2)
        other = self.cli('A', 'dm', self.B, '--retry', 'other', body=b'unrelated')
        self.cli('B', 'context', other['room_id'])
        self.cli('B', *args, '--link', other['message_id'], body=note, error='context_required')
        self.assertFalse(self.cli('B', 'progress', other['room_id'])['goals'])
        for raw in (b'{"goal":"x","transfer":"hidden"}', b'{"goal":"0123456789abcdef0123456789abcdef"}',
                    b'{"goal":"x","body":"private-original"}', b'{"goal":"x","steps":"text"}'):
            self.cli('B', *args, body=raw, error='invalid_progress')
        self.assertEqual(self.cli('B', 'context', room)['context']['unread_ids'], [first, second])
        self.cli('B', 'send', room, '--reply-to', anchor, '--read-through', anchor, '--retry', 'reply', body=b'ok')
        with patch.dict(os.environ, YONDER_SESSION='again', YONDER_MEMORY_OWNER=''):
            self.assertNotIn('查三页', str(self.cli('B', 'wake')))
            self.assertEqual(self.cli('B', 'progress', room, anchor)['goals'], [saved])
        self.assertNotIn('查三页', str(self.cli('B', 'lobby')))
        self.assertEqual(self.cli('B', 'unread', room)['items'][0]['message_id'], second)
        cache = self.root / 'B/progress.sqlite3'
        self.assertFalse(cache.stat().st_mode & 0o077)
        for marker in (b'private-original', b'0123456789abcdef', b'hidden'):
            self.assertNotIn(marker, cache.read_bytes())
        with closing(sqlite3.connect(self.guild / 'guild.sqlite3')) as db:
            self.assertNotIn('查三页', '\n'.join(db.iterdump()))
        self.cli('B', '--key', self.root / 'C/member.key', 'progress', self.room, error='member_state_conflict')
        # Simulate a copied cache without copying the original private key.
        (self.root / 'C/progress.sqlite3').write_bytes(cache.read_bytes())
        (self.root / 'C/progress.sqlite3').chmod(0o600)
        self.assertFalse(self.cli('C', 'progress', self.room)['goals'])
        for options in (('--port', '1'), ('--home', self.root / 'fresh', '--key', self.root / 'B/member.key')):
            self.assertFalse(self.cli('B', *options, 'progress', self.room)['goals'])
        self.stop()  # No network needed, even in a fresh Skill process.
        view = subprocess.check_output(self.skill('progress', room), cwd=self.root).decode()
        self.assertIn('核对第二项', view)
        self.assertIn('不代表验收', view)
        self.assertTrue(self.cli('B', 'progress', room, anchor, '--done')['goals'][0]['done'])
        pointer, = self.cli('B', 'progress')['goals']
        self.assertEqual(pointer['message_id'], second)
        self.assertNotIn('goal', pointer)
        self.assertTrue(self.cli('B', 'progress', room, anchor, '--forget')['forgotten'])
        self.assertEqual(len(self.cli('B', 'progress', room)['goals']), 1)
        self.cli('B', 'progress', room, link, '--forget')
        self.assertFalse(self.cli('B', 'progress', room)['goals'])

    def test_resident_rechecks_pending_mail_without_caching_body(self):
        message = self.cli('C', 'send', self.room, '--retry', 'mail', body=b'private-message')['message_id']
        with patch.dict(os.environ, YONDER_SESSION='test-only', YONDER_MEMORY_OWNER=''):
            def pending():
                return self.cli('B', 'wake')['chat']['pending_dms'][0].get('local_state')
            self.assertIsNone(pending())
            self.cli('B', 'unread', self.room, '--peek')
            self.assertEqual(pending(), 'displayed')
            self.cli('B', 'send', self.room, '--reply-to', message, '--retry', 'empty', error='invalid_text')
            self.assertEqual(pending(), 'check_failed_action')
            self.cli('B', 'send', self.room, '--reply-to', message, '--retry', 'answer', body=b'private-answer')
            self.cli('B', 'unread', self.room, '--peek')
            self.assertEqual(pending(), 'replied')
            self.cli('B', 'read-chat', self.room, message, '--retry', 'done')
            self.assertNotIn('pending_dms', self.cli('B', 'wake')['chat'])
            self.assertNotIn(b'private-', (self.root / 'B/progress.sqlite3').read_bytes())

    def test_interrupted_reply_resumes_after_restart_and_marks_only_on_commit(self):
        incoming = self.cli('C', 'send', self.room, body=b'question')['message_id']
        raw = ('月光\r\n🌏' * 13000).encode()
        data = dict(room_id=self.room, message_ids=[incoming], reply_to_id=incoming)
        sender = Member.load(self.root / 'B/member.key')

        def send(key, start, part):
            body = dict(bytes=len(raw), sha256=sha256(raw).hexdigest(), offset=start, part=b64encode(part).decode())
            return request(self.port, sender, 'send', data | dict(body=body), key)

        send('abandoned', 0, raw[:100])
        stale, = (self.guild / 'incoming').iterdir()
        os.utime(stale, (1, 1))
        send('reply', 0, raw[:40000])
        send('reply', 40000, raw[40000:80000])
        self.stop()
        self.start(self.guild)
        self.assertFalse(stale.exists())
        self.assertEqual(send('reply', 0, raw[:10]), (200, {'body_offset': 80000}))
        self.assertEqual(self.cli('B', 'inbox')['total_unread'], 1)
        self.assertEqual(self.cli('C', 'inbox')['total_unread'], 1)
        self.cli('B', 'send', self.room, '--reply-to', incoming, '--read-through', incoming, '--retry', 'reply', body=raw)
        self.assertFalse(list((self.guild / 'incoming').iterdir()))
        self.assertEqual(self.cli('B', 'inbox')['total_unread'], 0)
        _, reply = self.cli('C', 'unread', self.room)['items']
        self.assertEqual(reply['body'].encode(), raw)

    def test_reply_and_ack_exact_prefix_atomic_and_retry_safe(self):
        poll = ('wait', '--room', self.room, '--timeout', '0')
        self.cli('B', *poll)
        original = self.cli('B', 'messages', self.room)['items'][0]['message_id']
        first = self.cli('C', 'send', self.room, '--retry', 'one', '--reply-to', original, body=b'a\n' * 90)['message_id']
        second = self.cli('C', 'send', self.room, '--retry', 'two', body=b'b')['message_id']
        notice, = self.cli('B', *poll, '--reply-to', original)['events']
        self.assertEqual(notice['message_id'], first)
        self.assertIn('sent_at', notice)
        self.assertEqual(notice['seq'], 2)
        view = subprocess.check_output(self.skill('unread', self.room, '--peek'), cwd=self.root).decode()
        for hint in ('90 行 180 字', '查本条 message', '查看所引原话 message'):
            self.assertIn(hint, view)
        subprocess.check_output(self.skill('message', first, '--room-id', self.room, '--detail'), cwd=self.root)
        self.cli('B', 'send', self.room, '--read-through', second, '--retry', 'skip', body=b'x' * 1001, error='unread_changed')
        self.cli('B', 'send', self.room, '--read-through', first, '--reply-to', self.B,
                 '--retry', 'invalid', body=b'fail', error='not_found')
        self.assertEqual(self.cli('B', 'inbox')['total_unread'], 2)
        args = ('send', self.room, '--reply-to', first, '--read-through', first, '--retry', 'answer')
        body = (' ' + '答🌏\r\n' * 14000 + '尾\n').encode()
        result = self.cli('B', *args, body=body)
        self.assertEqual(result['read_seq'], 2)
        self.cli('B', *args, body=body + b'!', error='idempotency_conflict')
        again = subprocess.check_output(self.skill('--full', *args), input=body, cwd=self.root)
        self.assertEqual(json.loads(again), result)
        _, reply = self.cli('C', 'unread', self.room)['items']
        self.assertEqual((reply['message_id'], reply['reply_to_id'], reply['body'].encode()),
                         (result['message_id'], first, body))
        self.assertEqual(self.cli('B', 'inbox')['total_unread'], 1)
        self.cli('B', 'read-chat', self.room, second, '--retry', 'read')
        self.assertEqual(self.cli('B', *poll)['events'], [])
        progress = self.cli('B', 'presence', self.room)
        self.assertEqual(progress['recent_sent'][0]['reply_to_id'], first)
        self.assertEqual(progress['reply_metrics']['replied'], 1)
        self.assertEqual(progress['reply_metrics']['replied_unread'], 0)
        self.assertEqual(progress['peer_reply_metrics']['replied'], 1)
        display = subprocess.check_output(self.skill('presence', self.room), cwd=self.root).decode()
        self.assertIn('对方首次引用回复：1 条样本', display)
        self.assertIn('本人首次引用回复：1 条样本', display)
        self.assertIn('双方重新确认', display)

    def test_live_skill_and_cli_child_submission(self):
        options = ['--duration-seconds', '600', '--allow-subcontract']
        parent = self.cli('A', 'post', 'parent', '--criteria', 'text', '--reward', '500',
                          '--deposit', '100', *options, '--key', 'parent')['task_id']
        work = self.cli('B', 'take', parent, '--version', '1', *options, '--key', 'parent')['attempt_id']
        child = self.cli('B', 'post', 'child', '--criteria', 'text', '--reward', '200', '--deposit', '50',
                         '--parent-attempt-id', work, '--key', 'child')['task_id']
        attempt = self.cli('C', 'take', child, '--version', '1', '--key', 'child')['attempt_id']
        code = self.cli('B', '--brief', 'show', child)['task_id']
        room = self.cli('B', '--brief', 'inbox')['items'][0]['room_id']
        args = ['wait', '--events-only', '--room', room, '--task', code]
        initial = subprocess.check_output(self.skill(*args, '--timeout', '0'), cwd=self.root, timeout=10).decode()
        self.assertIn('新建位置', initial)
        self.assertIn('正常超时', initial)
        self.cli('C', 'wait', '--room', self.room, '--timeout', '0')
        self.cli('C', 'send', self.room, '--key', 'reply', body=b'private-reply')
        scene = subprocess.check_output(self.skill(*args), cwd=self.root, timeout=10).decode()
        self.assertIn('message @', scene)
        self.assertIn('--room-id ' + room, scene)
        self.assertNotIn('private-reply', scene)
        self.assertEqual(len(self.cli('B', 'unread', self.room)['items']), 1)
        self.cli('C', 'wait', '--room', self.room, '--timeout', '0')  # own message is ignored
        reply = self.cli('B', 'send', self.room, '--key', 'answer', body=b'private-answer')
        event, = self.cli('C', 'wait', '--room', self.room, '--timeout', '1')['events']
        self.assertEqual(event['message_id'], reply['message_id'])
        self.cli('B', *args, '--timeout', '0')
        with subprocess.Popen(self.skill(*args, '--timeout', '6'), stdout=subprocess.PIPE, cwd=self.root) as process:
            sleep(0.4)
            self.assertIsNone(process.poll())
            self.cli('C', 'submit', attempt, '--key', 'deliver', body=b'private-delivery')
            text = process.communicate(timeout=9)[0].decode()
            self.assertEqual(process.returncode, 0)
        self.assertIn('--detail show ' + code, text)
        self.assertNotIn('private-delivery', text)
        self.assertEqual(self.cli('B', 'show', child)['state'], 'submitted')
        self.assertEqual(self.cli('B', *args, '--timeout', '1')['status'], 'timeout')
        self.assertNotIn(b'private-', (self.root / 'B/wait.sqlite3').read_bytes())

    def test_interrupted_first_wait_resumes_each_source_without_partial_delivery(self):
        group = self.cli('B', 'group', 'team', self.C, '--key', 'group')['room_id']
        space = self.cli('B', 'create-space', group, 'team', '--key', 'space')['space_id']
        args = ['wait', '--room', self.room, '--public', '--room', group, '--space', space]
        with subprocess.Popen(self.skill(*args, '--timeout', '30'), stdout=subprocess.PIPE, cwd=self.root) as process:
            try:
                path = self.root / 'B/wait.sqlite3'
                for _ in range(100):
                    if path.exists():
                        with closing(sqlite3.connect(path)) as db:
                            if db.execute("SELECT 1 FROM sqlite_master WHERE name='cursors'").fetchone():
                                if db.execute('SELECT count(*) FROM cursors').fetchone()[0] == 4:
                                    break
                    sleep(0.05)
                else:
                    self.fail('no durable baseline')
            finally:
                process.kill()
                self.assertFalse(process.communicate(timeout=5)[0])
        sent = [self.cli('C', 'send', self.room, '--key', key, body=b'private')['message_id'] for key in ('one', 'two')]
        self.cli('C', 'chat', '--key', 'chat', body=b'public')
        self.cli('C', 'send', group, '--key', 'group', body=b'group')
        note = b'space' * 8000
        self.cli('B', 'send-space', space, '--version', '1', '--key', 'space-msg', body=note)
        item, = self.cli('B', 'space-messages', space)['items']
        self.assertEqual(item['body'].encode(), note)
        self.cli('B', *args, '--room', self.C, '--timeout', '0', error='not_found')
        result = self.cli('B', *args, '--timeout', '0')
        self.assertEqual(len(result['initialized']), 4)
        self.assertEqual([item['kind'] for item in result['events']], ['public', 'dm', 'group', 'space'])
        self.assertEqual(result['events'][1]['message_id'], sent[1])
        self.assertEqual(result['events'][1]['incoming_count'], 2)
        self.assertEqual(self.cli('B', 'wait', '--room', self.room, '--timeout', '0')['events'], [])
        self.assertEqual(self.cli('B', *args, '--timeout', '0')['events'], [])
        self.cli('C', 'chat', '--key', 'again', body=b'old')
        self.assertEqual(self.cli('B', 'wait', '--public', '--reset', '--timeout', '0')['initialized'], ['public'])
        self.cli('C', 'wait', '--space', space, '--timeout', '0', error='not_found')

    def test_cache_mismatch_requires_explicit_reset(self):
        args = ['wait', '--public', '--timeout', '0']
        self.cli('B', *args)
        path = self.root / 'B/wait.sqlite3'
        with closing(sqlite3.connect(path)) as db, db:
            value = json.loads(db.execute('SELECT position FROM cursors').fetchone()[0])
            value['owner'][-1] = self.C
            db.execute('UPDATE cursors SET position=?', (json.dumps(value).encode(),))
        self.cli('C', 'chat', '--key', 'old', body=b'other')
        self.cli('B', *args, error='cursor_lost')
        self.assertEqual(self.cli('B', *args, '--reset')['initialized'], ['public'])
        if os.name == 'posix':
            path.chmod(0o644)
            self.cli('B', *args, error='wait_cache_unavailable')

    def test_bounds_baseline_and_output_failure(self):
        for args in ([], ['--public', '--timeout', '-1'], ['--public', '--timeout', '3601'],
                     ['--room', self.room] * 2, ['--room', 'x'], ['--public'] + sum(
                         (['--task', f'{i:016x}'] for i in range(1, 9)), [])):
            self.cli('B', 'wait', *args, error='invalid_fields')
        member = Member.load(self.root / 'B/member.key')
        for data in (dict(baseline=['public'], timeout_seconds=1), dict(baseline=['public'], public_after='start'),
                     dict(baseline=[]), dict(baseline=['public'] * 2), dict(baseline=[dict(room_id=self.room, x=1)]),
                     dict(baseline=[dict(task_id=f'{i:016x}') for i in range(1, 10)])):
            self.assertEqual(request(int(self.port), member, 'wait', {'timeout_seconds': 0, **data}, '')[0], 400)
        args = ['wait', '--events-only', '--room', self.room, '--timeout', '0']
        self.cli('B', *args)
        first = self.cli('C', 'send', self.room, '--key', 'one', body=b'one')['message_id']
        callbacks = []
        with patch.object(wait_client, 'request', wraps=request) as send:
            parsed = vars(build_parser().parse_args(['--home', str(self.root / 'B'), '--port', self.port, *args]))
            parsed.pop('view')
            status, result = run(parsed, after_output=callbacks)
            self.assertEqual(status, 200)
            self.assertNotIn('read_session', send.call_args.args[3])
        self.assertEqual(result['events'][0]['message_id'], first)
        # Output not flushed: the next consumer sees it again. Stale commits cannot rewind the cursor.
        self.assertEqual(self.cli('B', *args)['events'], result['events'])
        with self.assertRaises(OSError):
            callbacks[0]()
        self.assertEqual(self.cli('B', *args)['events'], [])


class HTTPSWait(HTTPSCase):
    def boot(self):
        self.server_command('init', self.guild, '--grant', '1000')
        self.start(self.guild, '--https-proxy', '127.0.0.1')
        self.start_relay()
        self.enterContext(patch.dict(os.environ, SSL_CERT_FILE=str(self.cert)))
        self.remote('join', 'A', self.guild / 'root.invite')
        self.relay.requests.clear()

    def test_real_https_skill_reuse_and_logout(self):
        cmd = [sys.executable, '-I', '-B', SCRIPTS / 'run.py', '--home', self.root / 'A',
               '--full', 'wait', '--public', '--timeout', '0']
        result = subprocess.run(cmd, capture_output=True, cwd=self.root, timeout=10)
        output = self.client_reply(result, None)
        self.assertNotIn('access_token', output)
        self.assertNotIn('expires_in', output)
        self.assertEqual([p for p, _ in self.relay.requests], ['/v1/challenge', '/v1/wait', '/v1/wait', '/v1/end-session'])
        self.assertTrue(json.loads(self.relay.requests[1][1])['read_session'])
        self.assertNotIn('read_session', json.loads(self.relay.requests[2][1]))
        self.assertNotIn(b'access_token', (self.root / 'A/wait.sqlite3').read_bytes())

    def test_lost_https_event_is_retried_from_same_anchor(self):
        self.remote('wait', '--public', '--timeout', '0')
        sent = self.remote('chat', '--key', 'event', body=b'not in the notification')
        self.relay.requests.clear()
        self.relay.fault = 'drop_wait'
        result = self.remote('wait', '--public', '--timeout', '3')
        self.assertEqual(result['events'], [dict(kind='public', message_id=sent['message_id'])])
        polls = [json.loads(body) for path, body in self.relay.requests if path == '/v1/wait']
        self.assertEqual([p['public_after'] for p in polls], ['start', 'start'])
        self.assertLessEqual(polls[1]['timeout_seconds'], polls[0]['timeout_seconds'])
        self.assertEqual(self.remote('wait', '--public', '--timeout', '0')['events'], [])

    def test_restart_then_revocation(self):
        session = WaitSession(Member.load(self.root / 'A/member.key'), None, parse_origin(self.origin))
        self.addCleanup(session.close)
        query = {'public_after': 'start'}
        self.assertEqual(session.read(query, 0)[0], 200)
        self.stop()
        self.start(self.guild, '--https-proxy', '127.0.0.1', '--resume-timers')
        self.relay.requests.clear()
        self.assertEqual(session.read(query, 0)[0], 200)
        self.assertEqual([p for p, _ in self.relay.requests], ['/v1/wait', '/v1/challenge', '/v1/wait'])
        self.remote('rotate', '--credential-id', self.remote('me')['credential_id'])
        self.relay.requests.clear()
        status, result = session.read(query, 0)
        self.assertEqual((status, result['error']), (401, 'unauthorized'))
        self.assertEqual([p for p, _ in self.relay.requests], ['/v1/wait'])


class SessionTests(unittest.TestCase):
    def test_expiry_requires_visible_prior_invitation(self):
        pending = dict(invitation='old', state='pending', expires_at='2030-01-01T12:00:00.000+00:00')
        event = dict(kind='presence', as_of=pending['expires_at'])
        self.assertEqual(wait_client.live_events([event], {}), ['presence_changed'])
        self.assertEqual(wait_client.live_events([event], dict(meeting=pending)), ['invitation_expired'])
        replacement = pending | dict(invitation='new', incoming=True)
        self.assertEqual(wait_client.live_events([event | dict(meeting=replacement)], dict(meeting=pending)), ['invited'])

    def test_transient_read_retries_once_without_changing_route_or_signer(self):
        origin = parse_origin('https://test.invalid')
        member = object()
        for public in (None, object()):
            for cause in (TimeoutError(), ConnectionResetError(), RemoteDisconnected(), BrokenPipeError(),
                          ConnectionAbortedError(), IncompleteRead(b'secret'), SSLEOFError('secret')):
                fault = TransportError('tls' if isinstance(cause, SSLError) else 'direct', cause)
                with (self.subTest(cause=type(cause), rpc=bool(public)), patch.object(client_rpc, 'sleep') as pause,
                      patch.object(client_rpc, 'monotonic', side_effect=[0, 10, 10.25]),
                      patch.object(client_rpc, 'request') as http, patch.object(client_rpc, 'encrypted_request') as rpc):
                    route, other = (rpc, http) if public else (http, rpc)
                    route.side_effect = fault
                    with self.assertRaises(TransportError) as failed:
                        client_rpc.send(None, origin, public, member, 'unread', {'room_id': 'fixed'}, '')
                    self.assertNotIn('secret', str(failed.exception))
                    pause.assert_called_once_with(0.25)
                    other.assert_not_called()
                    first, second = route.call_args_list
                    self.assertEqual(first.args, second.args)
                    self.assertIn(member, first.args)
                    self.assertEqual([first.kwargs['timeout'], second.kwargs['timeout']], [10, 4.75])

    def test_fail_closed_and_no_retry_after_budget(self):
        eof = TransportError('tls', SSLEOFError())
        with patch.object(client_rpc, 'sleep') as pause, patch.object(client_rpc, 'request') as request:
            for action in (*WRITES, 'unknown', 'end-session'):
                request.reset_mock()
                request.side_effect = eof
                with self.assertRaises(TransportError):
                    client_rpc.send(1, None, None, 'same', action, {}, '')
                self.assertEqual(request.call_count, 1)
            for cause in (SSLCertVerificationError('hostname mismatch'), SSLError('protocol')):
                request.reset_mock()
                request.side_effect = TransportError('tls', cause)
                with self.assertRaises(TransportError):
                    client_rpc.send(1, None, None, 'same', 'me', {}, '')
                self.assertEqual(request.call_count, 1)
            for status in (401, 403, 503):
                request.reset_mock()
                request.side_effect = [(status, {})]
                self.assertEqual(client_rpc.send(1, None, None, 'same', 'me', {}, ''), (status, {}))
            pause.assert_not_called()
            with patch.object(client_rpc, 'monotonic', side_effect=[0, 14, 15]):
                request.reset_mock()
                request.side_effect = eof
                with self.assertRaises(TransportError):
                    client_rpc.send(1, None, None, 'same', 'me', {}, '')
                self.assertEqual(request.call_count, 1)

    def test_wait_tls_eof_shares_deadline_but_certificate_error_stops(self):
        session = WaitSession('member', None, parse_origin('https://test.invalid'))
        eof = TransportError('tls', SSLEOFError())
        cert = TransportError('tls', SSLCertVerificationError())
        with patch.object(wait_client, 'sleep') as pause, patch.object(session, '_exchange') as exchange:
            with patch.object(wait_client, 'monotonic', side_effect=[10, 11, 11.25, 11.25]):
                exchange.side_effect = [eof, (200, {})]
                self.assertEqual(session.read({'public_after': 'start'}, 14), (200, {}))
                self.assertEqual(exchange.call_args.args, ({'public_after': 'start', 'timeout_seconds': 2}, 2.75))
                pause.assert_called_once_with(0.25)
            for fault, times in [(cert, [10]), (eof, [10, 13.8]), (eof, [10, 11, 14])]:
                exchange.reset_mock()
                exchange.side_effect = fault
                with patch.object(wait_client, 'monotonic', side_effect=times), self.assertRaises(TransportError):
                    session.read({}, 14)
                self.assertEqual(exchange.call_count, 1)

    def test_expiry_no_issue_and_isolation(self):
        origins = [parse_origin('https://' + host + '.invalid') for host in ('first', 'second')]
        sessions = [WaitSession(who, None, origin) for who in ('a', 'b') for origin in origins]
        clock = self.enterContext(patch.object(wait_client, 'monotonic', return_value=10))
        expected = {}

        def exchange(port, member, action, data, key, origin, *, bearer, timeout):
            scope = (member, origin)
            if bearer:
                self.assertEqual(expected[scope], bearer)
                self.assertNotIn('read_session', data)
                return 200, {}
            self.assertIs(data['read_session'], True)
            if clock.return_value == 12:
                return 200, {}  # issuance declined
            expected[scope] = str(len(expected)) * 43
            return 200, dict(access_token=expected[scope], expires_in=2)

        with patch.object(wait_client, 'request', side_effect=exchange) as send:
            for session in sessions * 2:
                self.assertEqual(session.read({}, 10), (200, {}))
            self.assertEqual(len(expected), 4)
            sessions[0].close()
            self.assertEqual(send.call_args.args[2], 'end-session')
            clock.return_value = 12
            for _ in range(2):
                self.assertEqual(sessions[1].read({}, 12), (200, {}))
                self.assertIsNone(send.call_args.kwargs['bearer'])
            with patch.object(wait_client, 'encrypted_request', return_value=(200, {})) as rpc:
                WaitSession('a', None, origins[0], object()).read({}, 12)
                self.assertNotIn('read_session', rpc.call_args.args[4])

    def test_disconnect_reauth_and_timeout_share_deadline(self):
        session = WaitSession('a', None, parse_origin('https://test.invalid'))
        now = [100]
        calls = []
        query = dict(public_after='start')

        def exchange(data, timeout):
            calls.append(data['timeout_seconds'])
            self.assertEqual(data['public_after'], 'start')
            now[0] += [10, 2, 1, 4][len(calls) - 1]
            if len(calls) == 1:
                return 200, dict(status='timeout', events=[], access_token='x' * 43, expires_in=20)
            if len(calls) == 2:
                raise TransportError('direct', ConnectionResetError())
            if len(calls) == 3:
                return 401, dict(error='invalid_token')
            return 200, dict(status='timeout', events=[])

        with patch.object(wait_client, 'monotonic', side_effect=lambda: now[0]), patch.object(wait_client, 'sleep'), \
                patch.object(session, '_exchange', side_effect=exchange):
            self.assertEqual(session.poll(query, 117), (200, dict(status='timeout', events=[])))
        self.assertEqual(calls, [10, 7, 5, 4])
        with patch.object(session, '_exchange', side_effect=[
                (200, dict(access_token='x' * 43, expires_in=60)), (401, dict(error='invalid_token')),
                (401, dict(error='invalid_token', access_token='hidden'))]):
            session.read(query, monotonic())
            self.assertEqual(session.read(query, monotonic()), (401, dict(error='invalid_token')))
