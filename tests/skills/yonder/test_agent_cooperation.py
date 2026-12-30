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
from skills.yonder.scripts.client import relay_client
from skills.yonder.scripts.client.common import RELAY_BLOCK as BLOCK, RELAY_KEY
from skills.yonder.scripts.client.identity import Member
from skills.yonder.scripts.client.transport import request


class Everyday(SerialClientCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ))
        os.environ.pop('YONDER_TEST_PYTHON', None)
        super().setUp()
        self.author = self.cli('A', 'join', 'author', self.guild / 'root.invite')['member_id']
        self.cli('A', 'claim-ubi', '--amount', '1000')
        invite = self.root / 'reader.invite'
        self.cli('A', 'invite', invite)
        self.reader = self.cli('B', 'join', 'reader', invite)['member_id']

    def test_send_publish_sign_and_send_the_same_original(self):
        text = '这一份，原样。\n\n保留末尾。\n'
        letter = self.cli('A', '--brief', 'dm', self.reader, body=text.encode())['message_id']
        article = self.cli('A', '--brief', 'publish-article', '河流', '--original', letter)['article_id']
        promise = self.cli('A', '--brief', 'make-promise', '--original', article)['promise_id']
        self.assertEqual(self.cli('B', 'promise', self.cli('A', 'resolve', promise)['ids'][0])['statement'], text)
        sent = self.cli('A', 'dm', self.reader, '--original', promise)
        self.assertEqual(self.cli('B', 'message', sent['message_id'])['body'], text)

    def test_memory_rebinds_only_on_the_reader(self):
        self.cli('B', 'memory-keygen', self.root / 'B' / 'memory.key')
        doc = self.cli('B', '--brief', 'publish-article', 'Tides', body=b'Two peaks')['article_id']
        doc = doc[:-1] + ':7⟭'
        original = self.cli('B', 'resolve', doc)['refs']
        self.cli('B', 'dm', 'me', body=f'Ask about {doc}.'.encode())
        note, = self.cli('B', 'messages', '--self')['items']
        with patch.dict(os.environ, HOME=str(self.root / 'fresh')):
            self.cli('B', '--brief', 'me')
            restored = self.cli('B', '--brief', 'message', note['message_id'])['body']
            code = restored.removeprefix('Ask about ').removesuffix('.')
            self.assertEqual(self.cli('B', 'resolve', code)['refs'], original)
            # A name is searchable on the new device, but its wire spelling isn't prose.
            query = f'Ask about {code}.'
            self.assertEqual(self.cli('B', 'messages', '--self', '--keyword', query)['items'], [note])
            self.assertIn(':7⟭', code)
            self.assertEqual(self.cli('B', 'messages', '--self', '--keyword', query.replace(':7', ''))['items'], [note])
            self.assertEqual(self.cli('B', 'messages', '--self', '--keyword', query.replace(':7', ':8'))['items'], [])
            literal = '{' + original[0] + '}'
            self.assertEqual(self.cli('B', 'messages', '--self', '--keyword', literal)['items'], [])
            self.cli('B', 'dm', 'me', body=literal.encode())
            found, = self.cli('B', 'messages', '--self', '--keyword', literal)['items']
            self.assertNotEqual(found['message_id'], note['message_id'])

    def test_history_after_restart(self):
        self.assertFalse(self.cli('A', 'search')['items'])
        self.cli('B', 'memory-keygen', self.root / 'B' / 'memory.key')
        note = b'Compare the second tide.'
        entry = self.cli('B', 'dm', 'me', body=note)
        book = self.cli('A', 'publish-article', 'Tides', body=b'Two peaks')['article_id']
        code = self.cli('B', '--brief', 'article', book)['article_id']
        citation = self.cli('B', 'publish-article', 'Comparison', body=f'One lag {code}'.encode())['article_id']
        self.cli('B', 'article-access', citation, '--share-with-guests')
        self.cli('B', 'send', '--describe', 'self', body=b'\x01' * 12000 + '校对🌏'.encode())
        dm = self.cli('A', 'dm', self.reader, body=b'Check page two')
        self.stop()
        self.start(self.guild, '--resume-timers')
        self.assertEqual(self.cli('A', 'me')['member_id'], self.author)
        self.assertEqual(self.cli('B', 'me')['member_id'], self.reader)
        self.assertEqual(self.cli('A', 'profile', self.reader)['bio'], '\x01' * 12000 + '校对🌏')
        msg, = self.cli('B', 'unread', dm['room_id'])['items']
        self.assertEqual((msg['message_id'], msg['body']), (dm['message_id'], 'Check page two'))
        self.assertEqual(self.cli('B', 'message', entry['message_id'])['body'].encode(), note)
        self.assertNotIn('private_memory', self.cli('B', 'wake'))
        self.assertFalse(self.cli('A', 'memory')['items'])
        self.assertIn(book, self.cli('A', 'article', citation)['body'])
        self.assertEqual(self.cli('B', 'article', book)['body'], 'Two peaks')
        self.assertEqual(self.guest('article', article_id=book)[0], 404)
        self.assertEqual(self.guest('article', article_id=citation)[0], 200)
        self.check_funds(969, 0, 0)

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
