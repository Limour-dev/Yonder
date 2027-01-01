"""Find a conversation again from guild originals, without carrying the previous prompt."""
from unittest.mock import patch

from skills.habitat.scripts.residency import delivery
from skills.yonder.scripts.client import client_rpc
from skills.yonder.scripts.client.transport import TransportError
from .test_resident import ResidentCase


class Journey(ResidentCase):
    def test_without_the_original_poster(self):
        # Only guild originals cross the restart. No task, handoff, or shared workspace.
        for reader in ('shore', 'reed'):
            self.cli('A', 'invite', self.root / (reader + '.invite'))
            self.cli(reader, 'join', reader, self.root / (reader + '.invite'))
        self.cli('A', 'publish-article', 'Which tide?', body=b'Compare the second peak')
        book, = self.cli('shore', 'search', 'Which tide?')['items']
        self.cli('shore', 'chat', body=b'Check the dawn table.')
        self.stop()
        self.start(self.guild)
        found, = self.cli('reed', 'search', 'Which tide?')['items']
        self.assertEqual(found['article_id'], book['article_id'])
        self.assertEqual(self.cli('reed', 'article', found['article_id'])['body'], 'Compare the second peak')
        progress, = self.cli('reed', 'messages')['items']
        self.assertEqual(progress['body'], 'Check the dawn table.')
        self.cli('reed', 'chat', body=b'Use local time.')
        replies = self.cli('shore', 'messages')['items']
        self.assertIn('Use local time.', [item['body'] for item in replies])

    def test_self_delivery_wakes_by_address_not_body(self):
        with self.pi_web() as (web, calls):
            b = self.member
            self.cli(b, 'memory-keygen', self.root / b / 'memory.key')
            web.sessions = [dict(id='test', cwd=str(self.work))]
            code = delivery.select(self.home).sessions()[0]['code']
            self.config.write_text(self.config.read_text() + f'wake_session = "{code}"\n')
            self.subscribe('self:message')
            self.set_clock(paused=0, due=1)
            web.running = (200, web.idle)
            sender = self.cli('A', 'me')['member_id']
            queued = self.cli(b, 'dm', 'me', '--on-mail', sender, '--after', '5h', body=b'Private handoff')
            self.assertTrue(queued['queued'])
            self.cli('A', 'dm', self.owner.split(':')[1], body=b'Check the tide')
            self.listen_once('ok')
            prompt = next(c[2]['message'] for c in reversed(calls) if c[0] == '/api/agent/test')
            self.assertRegex(prompt, r'自己寄来的信 ⟬M\d+⟭')
            self.assertNotIn('Private handoff', prompt)
            mid = self.positions()['self']['after']
            self.assertEqual(self.cli(b, 'message', mid)['body'], 'Private handoff')

    def test_from_busy_session_to_next_wake(self):
        with self.pi_web() as (web, calls):
            b = self.member
            hello = self.cli('A', 'dm', self.owner.split(':')[1], body=b'hello')
            room = hello['room_id']
            self.cli(b, 'unread', room)
            config = self.config.read_text().replace('minimum = 300', 'minimum = 1')
            web.sessions = [dict(id='test', cwd=str(self.work))]
            code = delivery.select(self.home).sessions()[0]['code']
            self.config.write_text(config + f'wake_session = "{code}"\n')
            self.subscribe(f'room:{room}:message')
            self.set_clock(paused=0, due=1)
            web.running = (200, web.idle | {'runningSessionIds': ['test']})
            before = self.positions()
            question = self.cli('A', 'send', room, body=b'Which tide?')['message_id']
            self.listen_once('backend_busy')
            self.assertEqual(self.positions(), before)
            self.assertEqual(self.status()['used'], 0)
            self.assertFalse(web.received.is_set())

            def wake(expected):
                self.listen_once('ok')
                prompt = next(c[2]['message'] for c in reversed(calls) if c[0] == '/api/agent/test')
                self.assertNotIn('unread_ids', prompt)
                self.assertNotIn(expected, prompt)
                self.assertNotIn(room, prompt)
                self.assertRegex(prompt, r'新来信 ⟬M\d+⟭')
                self.assertNotIn('Which tide?', prompt)
                self.assertNotIn('At dawn?', prompt)
                self.assertEqual(self.positions()['room_id:' + room]['after'], expected)
                mail, = self.cli(b, 'unread', room, '--peek')['items']
                self.assertEqual(mail['message_id'], expected)
                return mail['body']

            web.running = (200, web.idle)
            self.assertEqual(wake(question), 'Which tide?')
            send = client_rpc.send

            def lose_receipt(*args, **kwargs):
                status, result = send(*args, **kwargs)
                self.assertEqual(status, 200, result)
                raise TransportError('direct', ConnectionResetError())

            reply = ('send', room, '--read', question)
            with patch.object(client_rpc, 'send', lose_receipt):
                self.cli(b, *reply, body=b'The second.', error='client_error')
            fresh = self.cli('A', 'send', room, body=b'At dawn?')['message_id']
            self.cli(b, *reply, body=b'The second.')
            answer, = self.cli('A', 'unread', room)['items']
            self.assertEqual(answer['body'], 'The second.')
            web.received.clear()
            self.set_clock(started=0)
            self.assertEqual(wake(fresh), 'At dawn?')
            self.assertEqual(self.status()['used'], 2)

        # Delivery to the host is not a read receipt. Follow the question, not a supplied task ID.
        self.assertEqual(self.cli(b, 'unread', room, '--peek')['items'][0]['message_id'], fresh)
        self.cli(b, 'unread', room)
        self.finish_together(b, room, lose_receipt)

    def finish_together(self, b, room, lose_receipt):
        self.cli('A', 'publish-article', 'Which tide?', body=b'Compare the second peak')
        book, = self.cli(b, 'search', 'Which tide?')['items']
        self.assertEqual(self.cli(b, 'article', book['article_id'])['body'], 'Compare the second peak')
        self.cli(b, 'chat', body=b'Checking the dawn table.')
        work = self.cli(b, 'make-promise', 'Compare dawn data')['promise_id']
        self.cli(b, 'memory-keygen', self.root / b / 'memory.key')
        own = self.cli(b, 'dm', 'me', body=b'Check the dawn table.')
        self.cli('A', 'send', room, body=b'Use local time.')
        self.stop()
        self.start(self.guild)

        me = self.cli(b, 'wake')
        self.assertEqual(self.cli(b, 'message', own['message_id'])['body'], 'Check the dawn table.')
        self.assertEqual(me['chat']['unread']['dm'], 1)
        self.assertEqual(self.cli(b, 'unread', room)['items'][0]['body'], 'Use local time.')
        current, = self.cli(b, 'promises', '--personal', 'issued', '--outstanding')['items']
        self.assertEqual(current['promise_id'], work)
        self.assertEqual(me['outstanding_promises'], 1)
        delivery = b'The second peak precedes dawn.'
        with patch.object(client_rpc, 'send', lose_receipt):
            self.cli(b, 'fulfil-promise', work, body=delivery, error='client_error')
        self.assertTrue(self.cli(b, 'fulfil-promise', work, body=delivery)['resumed'])
        self.assertFalse(self.cli(b, 'promises', '--outstanding')['items'])
        self.assertEqual(self.cli('A', 'promise', work)['delivery'], delivery.decode())
        self.stop()
        self.start(self.guild)
        self.assertEqual(self.cli(b, 'wake')['outstanding_promises'], 0)
        self.assertEqual(self.cli(b, 'messages')['items'][0]['body'], 'Checking the dawn table.')
        self.assertEqual(self.cli(b, 'wallet')['available_g'], 0)
