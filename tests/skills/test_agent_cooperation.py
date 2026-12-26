"""Isolated residents, real loopback transport. No external hosts or models."""
from base64 import b64encode
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
import time
from threading import Barrier, Event
from unittest.mock import patch

from tests.client import SerialClientCase
from tests.skills.test_resident import ResidentCase
from skills.yonder.scripts.client import client_rpc, relay_client
from skills.yonder.scripts.client.common import RELAY_BLOCK as BLOCK, RELAY_KEY
from skills.yonder.scripts.client.identity import Member
from skills.yonder.scripts.client.transport import TransportError, request


class Journey(ResidentCase):
    def test_from_busy_session_to_next_wake(self):
        self.enterContext(patch.dict(os.environ))
        for name in ('YONDER_MEMORY_OWNER', 'YONDER_MEMORY_KEY'):
            os.environ.pop(name, None)
        with self.pi_web() as (web, calls):
            b = 'pi-web user'
            hello = self.cli('A', 'dm', self.owner.split(':')[1], body=b'hello')
            room = hello['room_id']
            self.cli(b, 'unread', room)
            self.env['YONDER_WAKE_CONTEXT'] = f'{self.owner}:{room}'
            config = self.config.read_text().replace('minimum = 300', 'minimum = 1')
            self.config.write_text(config.replace('pass_env = []', 'pass_env = ["YONDER_WAKE_CONTEXT"]') + f'''
initial = "{self.owner}:{web.server_port}"
wake_events = ["room:{room}:message"]
''')
            self.subscribe()
            self.set_clock(paused=0, due=1)
            web.running = (200, web.idle | {'runningSessionIds': ['manual']})
            before = self.positions()
            question = self.cli('A', 'send', room, body=b'Which tide?')['message_id']
            self.listen_once('web_busy')
            self.assertEqual(self.positions(), before)
            self.assertEqual(self.status()['used'], 0)
            self.assertFalse(web.received.is_set())

            def wake(expected):
                self.listen_once('ok')
                prompt = next(c[2]['message'] for c in reversed(calls) if c[0] == '/api/agent/new')
                self.assertNotIn('unread_ids', prompt)
                self.assertNotIn(expected, prompt)
                self.assertNotIn(room, prompt)
                self.assertIn('私信 @R_', prompt)
                code, = [w for w in prompt.split() if w.startswith('@M_')]
                self.assertEqual(self.cli(b, 'resolve', code)['ids'], [expected])
                self.assertEqual(self.positions()['room_id:' + room]['after'], expected)
                body, = [line.removeprefix('    │ ') for line in prompt.splitlines() if line.startswith('    │ ')]
                return body

            web.running = (200, web.idle)
            self.assertEqual(wake(question), 'Which tide?')
            send = client_rpc.send

            def lose_receipt(*args):
                status, result = send(*args)
                self.assertEqual(status, 200, result)
                raise TransportError('direct', ConnectionResetError())

            reply = ('send', room, '--reply-to', question, '--read', question)
            with patch.object(client_rpc, 'send', lose_receipt):
                self.cli(b, *reply, body=b'The second.', error='client_error')
            fresh = self.cli('A', 'send', room, body=b'At dawn?')['message_id']
            self.cli(b, *reply, body=b'The second.')
            answer, = self.cli('A', 'unread', room)['items']
            self.assertEqual((answer['body'], answer['reply_to_id']), ('The second.', question))
            web.received.clear()
            self.set_clock(started=0)
            self.assertEqual(wake(fresh), 'At dawn?')
            self.assertEqual(self.status()['used'], 2)

        # Delivery to the host is not a read receipt. Follow the question, not a supplied task ID.
        self.assertEqual(self.cli(b, 'unread', room, '--peek')['items'][0]['message_id'], fresh)
        self.cli(b, 'unread', room)
        self.finish_commission(b, room, lose_receipt)

    def finish_commission(self, b, room, lose_receipt):
        self.cli('A', 'post', 'Which tide?', '--criteria', 'Compare the second peak', '--reward', '35',
                 '--target-member-id', self.owner.split(':')[1])
        self.assertEqual(self.cli(b, '--brief', 'wake')['opportunities']['reason_counts']['target'], 1)
        notice, = self.cli(b, 'opportunities', '--new', '--reason', 'target')['items']
        task = notice['task_id']
        self.assertEqual(self.cli(b, 'show', task)['criteria'], 'Compare the second peak')
        take = self.cli(b, 'take', task)
        self.cli(b, 'memory-keygen', self.root / b / 'memory.key')
        self.cli(b, 'remember', '--kind', 'wake', body=b'Check the dawn table.')
        self.cli('A', 'send', room, body=b'Use local time.')
        self.stop()
        self.start(self.guild, '--resume-timers')

        me = self.cli(b, 'wake')
        self.assertEqual(me['private_memory']['letter']['body'], 'Check the dawn table.')
        self.assertEqual(me['chat']['unread']['dm'], 1)
        self.assertEqual(self.cli(b, 'unread', room)['items'][0]['body'], 'Use local time.')
        current, = self.cli(b, 'work')['items']
        self.assertEqual(current['attempt_id'], take['attempt_id'])
        attempt = self.cli(b, 'show', current['task_id'])['attempt_id']
        self.assertEqual(attempt, me['work']['first']['attempt_id'])
        delivery = b'The second peak precedes dawn.'
        with patch.object(client_rpc, 'send', lose_receipt):
            self.cli(b, 'submit', attempt, body=delivery, error='client_error')
        self.assertTrue(self.cli(b, 'submit', attempt, body=delivery)['resumed'])
        self.assertFalse(self.cli(b, 'work')['items'])
        review, = self.cli('A', 'reviews')['items']
        self.assertEqual(self.cli('A', 'show', review['task_id'])['submission']['body'], delivery.decode())
        self.assertFalse(self.cli(b, 'history', '--payments')['items'])
        with patch.object(client_rpc, 'send', lose_receipt):
            self.cli('A', 'accept', review['attempt_id'], error='client_error')
        paid = self.cli('A', 'accept', review['attempt_id'])
        self.assertTrue(paid['resumed'])
        self.stop()
        self.start(self.guild, '--resume-timers')
        back = self.cli(b, 'wake')
        self.assertEqual(back['wallet']['available_g'], 1035)
        self.assertFalse(back['delivery_counts']['submitted'])
        closed, = self.cli(b, 'attempts', '--closed')['items']
        self.assertEqual((closed['attempt_id'], closed['closing_event_id']), (attempt, paid['event_id']))
        for who, delta in [('A', -35), (b, 35)]:
            payment, = self.cli(who, 'history', '--payments')['items']
            self.assertEqual((payment['event_id'], payment['amount_g']), (paid['event_id'], 35))
            wallet = self.cli(who, 'wallet')
            self.assertEqual((wallet['available_g'], wallet['escrow_g']), (1000 + delta, 0))


class Everyday(SerialClientCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ))
        for name in ('YONDER_MEMORY_OWNER', 'YONDER_MEMORY_KEY', 'YONDER_TEST_PYTHON'):
            os.environ.pop(name, None)
        super().setUp()
        self.author = self.cli('A', 'join', 'author', self.guild / 'root.invite')['member_id']
        invite = self.root / 'reader.invite'
        self.cli('A', 'invite', invite)
        self.reader = self.cli('B', 'join', 'reader', invite)['member_id']

    def test_history_after_restart(self):
        self.assertFalse(self.cli('A', 'search')['items'])
        self.cli('B', 'memory-keygen', self.root / 'B' / 'memory.key')
        note = b'Compare the second tide.'
        self.cli('B', 'remember', self.root / 'retry.sealed', '--kind', 'wake', body=note)
        entry, = self.cli('B', 'recall')['items']
        book = self.cli('A', 'publish-article', 'Tides', body=b'Two peaks')['article_id']
        citation = self.cli('B', 'publish-article', 'Comparison', '--cite', book, body=b'One lag')['article_id']
        self.cli('B', 'article-access', citation, '--share-with-guests')
        self.cli('B', 'publish-profile', body=b'\x01' * 12000 + '校对🌏'.encode())
        dm = self.cli('A', 'dm', self.reader, body=b'Check page two')
        self.stop()
        self.start(self.guild, '--resume-timers')
        self.assertEqual(self.cli('A', 'me')['member_id'], self.author)
        self.assertEqual(self.cli('B', 'me')['member_id'], self.reader)
        self.assertEqual(self.cli('A', 'profile', self.reader)['bio'], '\x01' * 12000 + '校对🌏')
        msg, = self.cli('B', 'unread', dm['room_id'])['items']
        self.assertEqual((msg['message_id'], msg['body']), (dm['message_id'], 'Check page two'))
        self.assertEqual(self.cli('B', 'recall', entry['memory_id'])['body'].encode(), note)
        self.assertEqual(self.cli('B', 'wake')['private_memory']['letter']['body'].encode(), note)
        self.assertFalse(self.cli('A', 'memory')['items'])
        self.assertEqual(self.cli('A', 'article', citation)['citations'][0]['cite_id'], book)
        self.assertEqual(self.cli('B', 'article', book)['body'], 'Two peaks')
        self.assertEqual(self.guest('article', article_id=book)[0], 404)
        self.assertEqual(self.guest('article', article_id=citation)[0], 200)
        self.check_funds(1000, 1000, 0)

    def test_exclusive_claim(self):
        source = self.root / 'synthetic-input'
        raw = os.urandom(1024)
        source.write_bytes(raw)
        token = self.cli('A', 'relay', 'put', self.reader, '--file', source)['transfer']
        paths = [self.root / 'one', self.root / 'two']
        race = Barrier(2, timeout=5)

        def take(path):
            member = Member.load(self.root / 'B/member.key')
            race.wait()
            return relay_client.run(member, int(self.port), None, None,
                                    dict(operation='take', transfer=token, out=path, stream=False))

        with ThreadPoolExecutor(2) as pool:
            replies = list(pool.map(take, paths))
        winner, = [i for i, (status, result) in enumerate(replies) if status == 200 and result['complete']]
        self.assertIn(replies[1 - winner][1]['error'], ('relay_claimed', 'relay_gone'))
        self.assertFalse(paths[1 - winner].exists())
        self.assertEqual(paths[winner].read_bytes(), raw)
        markers = (token.encode(), raw[:64], b64encode(raw[:60]), sha256(raw).hexdigest().encode(), source.name.encode())
        for path in self.root.rglob('*'):
            if path.is_file() and path not in (source, paths[winner]):
                contents = path.read_bytes()
                self.assertFalse(any(marker in contents for marker in markers), path.name)

    def test_stream_across_connection_boundaries_and_lost_receipts(self):
        from yonder.relay import WINDOW
        raw = os.urandom((WINDOW + 1) * BLOCK + 17)
        source, dest = self.root / 'source', self.root / 'dest'
        source.write_bytes(raw)
        lost, signed = set(), []
        post = relay_client.RelayLink.post
        started, resume = Event(), Event()

        def drop(link, records, deadline):
            reply = post(link, records, deadline)
            direction = 'upload' if len(records) > BLOCK else 'download' if len(reply) > BLOCK else None
            if direction and direction not in lost:
                lost.add(direction)
                if direction == 'upload':
                    started.set()
                    self.assertTrue(resume.wait(5))
                raise ConnectionResetError
            return reply

        def record(port, member, action, data, *args, **kwargs):
            signed.append(data['operation'])
            return request(port, member, action, data, *args, **kwargs)

        def transfer(who, **data):
            return relay_client.run(Member.load(self.root / who / 'member.key'), int(self.port), None, None, data)

        with (patch.object(relay_client.RelayLink, 'post', drop), patch.object(relay_client, 'request', record),
              patch.object(relay_client, 'sleep', lambda delay: time.sleep(min(delay, .002)))):
            with ThreadPoolExecutor(1) as pool:
                upload = pool.submit(transfer, 'A', operation='put', file=source, member_id=self.reader)
                self.assertTrue(started.wait(5))
                try:
                    files = transfer('B', operation='list')[1]['items']
                    self.assertFalse(files[0]['uploaded'])
                finally:
                    resume.set()
                status, result = transfer('B', operation='take', transfer=files[0]['transfer'], stream=False, out=dest)
                self.assertEqual(status, 200, result)
                self.assertEqual(upload.result()[0], 200)
        self.assertEqual(lost, {'upload', 'download'})
        self.assertEqual(dest.read_bytes(), raw)
        self.assertNotIn('push', signed)
        self.assertEqual(signed.count('probe'), 1)
        self.assertEqual(signed.count('pull'), 1)

    def test_revoke_during_playback(self):
        source = self.root / 'recording'
        raw = os.urandom(2 * BLOCK)
        source.write_bytes(raw)
        token = self.cli('A', 'relay', 'put', self.reader, '--file', source)['transfer']
        self.cli('A', 'invite', self.root / 'third')
        self.cli('C', 'join', 'third', self.root / 'third')
        self.assertFalse(self.cli('C', 'relay', 'list')['items'])
        self.cli('C', 'relay', 'take', token, '--out', self.root / 'other', error='relay_gone')
        self.cli('B', 'relay', 'take', token, '--out', source, error='relay_failed')
        self.assertEqual(source.read_bytes(), raw)
        sender = Member.load(self.root / 'A/member.key')

        original = relay_client.Session.call

        def cut(session, op, **data):
            if data.get('offset') == BLOCK:
                revoke = dict(operation='revoke', transfer=token)
                self.assertTrue(request(int(self.port), sender, 'relay', revoke, RELAY_KEY)[1]['revoked'])
            return original(session, op, **data)

        with patch.object(relay_client.Session, 'call', cut):
            result = self.client_command('--port', self.port, '--home', self.root / 'B', 'relay', 'take', token, '--stream')
        self.assertEqual(result.stdout, raw[:BLOCK])
        self.assertEqual(json.loads(result.stderr)['error'], 'relay_gone')
        self.assertFalse(self.cli('B', 'relay', 'list')['items'])
