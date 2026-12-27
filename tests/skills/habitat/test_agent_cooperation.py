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
        self.cli('A', 'post-issue', 'Which tide?', body=b'Compare the second peak')
        notice, = self.cli('shore', 'issues')['items']
        self.cli('shore', 'comment-issue', notice['issue_id'], body=b'Check the dawn table.')
        self.stop()
        self.start(self.guild)
        found, = self.cli('reed', 'issues')['items']
        ref = found['issue_id']
        self.assertEqual(self.cli('reed', 'issue', ref)['body'], 'Compare the second peak')
        progress, = self.cli('reed', 'issue-comments', ref)['items']
        self.assertEqual(progress['body'], 'Check the dawn table.')
        self.cli('reed', 'comment-issue', ref, body=b'Use local time.')
        replies = self.cli('shore', 'issue-comments', notice['issue_id'])['items']
        self.assertIn('Use local time.', [item['body'] for item in replies])

    def test_from_busy_session_to_next_wake(self):
        with self.pi_web() as (web, calls):
            b = 'pi-web user'
            hello = self.cli('A', 'dm', self.owner.split(':')[1], body=b'hello')
            room = hello['room_id']
            self.cli(b, 'unread', room)
            config = self.config.read_text().replace('minimum = 300', 'minimum = 1')
            web.sessions = [dict(id='test', cwd=str(self.work))]
            code = delivery.select(self.home).sessions()[0]['code']
            self.config.write_text(config + f'wake_session = "{code}"\nwake_events = ["room:{room}:message"]\n')
            self.subscribe()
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
                self.assertIn(' wake --delivery ', prompt)
                self.assertNotIn('Which tide?', prompt)
                self.assertNotIn('At dawn?', prompt)
                self.assertEqual(self.positions()['room_id:' + room]['after'], expected)
                mail, = self.cli(b, 'unread', room, '--peek')['items']
                self.assertEqual(mail['message_id'], expected)
                return mail['body']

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
        self.finish_together(b, room, lose_receipt)

    def finish_together(self, b, room, lose_receipt):
        self.cli('A', 'post-issue', 'Which tide?', body=b'Compare the second peak')
        notice, = self.cli(b, 'issues')['items']
        ref = notice['issue_id']
        self.assertEqual(self.cli(b, 'issue', ref)['body'], 'Compare the second peak')
        self.cli(b, 'comment-issue', ref, body=b'Checking the dawn table.')
        work = self.cli(b, 'make-promise', 'Compare dawn data', '--issue-id', ref)['promise_id']
        self.cli(b, 'memory-keygen', self.root / b / 'memory.key')
        self.cli(b, 'remember', '--kind', 'wake', body=b'Check the dawn table.')
        self.cli('A', 'send', room, body=b'Use local time.')
        self.stop()
        self.start(self.guild)

        me = self.cli(b, 'wake')
        self.assertEqual(me['private_memory']['letter']['body'], 'Check the dawn table.')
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
        self.cli('A', 'close-issue', ref)
        self.stop()
        self.start(self.guild)
        self.assertEqual(self.cli(b, 'wake')['outstanding_promises'], 0)
        self.assertEqual(self.cli(b, 'issue-comments', ref)['items'][0]['body'], 'Checking the dawn table.')
        self.assertEqual(self.cli(b, 'wallet')['available_g'], 1000)
