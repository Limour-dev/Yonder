"""Client-managed writes, lost replies and private local state."""
from io import BytesIO
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from skills.yonder.scripts.client import client_rpc, letters, memory_client, receipts
from skills.yonder.scripts.client.cache import private_database
from skills.yonder.scripts.client.marks import Marks
from skills.yonder.scripts.client.addresses import Address, AddressBook, address_scope
from skills.yonder.scripts.client.__main__ import run
from skills.yonder.scripts.client.transport import TransportError
from .command import SkillCase


class Outgoing(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(TemporaryDirectory()))
        self.session = SimpleNamespace(paths=SimpleNamespace(home=home), member=object(), scope=b'test', send=self.send)
        self.session.marks = Marks(home, self.session.scope)
        self.sent = []

    def send(self, member, action, data, key, **options):
        if source := options.get('source'):
            source.seek(0)
            data = dict(data, body=source.read().decode())
        self.sent.append((action, data, key))
        return 200, dict(event_id='3' * 16)

    def test_self_letter_survives_interrupted_receipt_cleanup_as_one_decision(self):
        home = self.session.paths.home
        memory_client.generate(home / 'memory.key')
        self.session.membership = 200, dict(guild_id='1' * 16, member_id='2' * 16)

        def post():
            receipts_ = []
            letter = letters.compose('dm', BytesIO(b'only for tomorrow'), member_id='me')
            status, result = letter.post(self.session, None, receipts_)
            self.assertEqual(status, 200, result)
            return receipts_

        first = post()
        path = home / 'cache/writes.sqlite3'
        with private_database(path) as db:
            db.execute("""CREATE TRIGGER interrupt BEFORE DELETE ON sealed
                          BEGIN SELECT RAISE(ABORT, 'interrupted'); END""")
        with self.assertRaises(OSError):
            for receive in first:
                receive()
        with private_database(path) as db:
            db.execute('DROP TRIGGER interrupt')
        for receive in post():
            receive()
        post()
        original, retry, repeat = self.sent
        self.assertEqual(original, retry)
        self.assertNotEqual(original[1]['memory_id'], repeat[1]['memory_id'])
        self.assertNotEqual(original[2], repeat[2])
        self.assertNotIn(b'only for tomorrow', path.read_bytes())


class Writes(SkillCase):
    def boot(self):
        self.server_command('init', self.guild, '--ubi-cap', '1000')
        self.start(self.guild)
        joined = self.cli('A', 'join', 'A', self.guild / 'root.invite')
        self.a, self.obj = joined['member_id'], joined['object_id']
        self.cli('A', 'claim-ubi', '--amount', '1000')
        self.cli('A', 'invite', self.root / 'inv')
        self.b = self.cli('B', 'join', 'B', self.root / 'inv')['member_id']
        self.state = self.root / 'A' / 'cache/writes.sqlite3'

    def skill(self, who, *args, body=b''):
        reply = self.skill_command('--home', self.root / who, '--port', self.port, *args, body=body)
        reply.check_returncode()
        return reply.stdout.decode()

    def invoke(self, *args, body=b'', call=run):
        options = vars(self.parser.parse_args(['--home', str(self.root / 'A'), '--port', self.port, *args]))
        options.pop('view')
        with patch.object(run.__globals__['sys'], 'stdin') as stdin:
            stdin.buffer.read.side_effect = [body, b'']
            return call(options)

    def lose(self, *args, body=b'', before=False):
        original = client_rpc.send
        sent = []

        def disconnect(*request, **options):
            if request[-3] == 'me':
                return original(*request, **options)
            sent.append(request[-1])
            if not before:
                status, reply = original(*request, **options)
                self.assertEqual(status, 200, reply)
            raise TransportError('direct', ConnectionResetError())

        with patch.object(client_rpc, 'send', side_effect=disconnect):
            status, error = self.invoke(*args, body=body)
        self.assertEqual(status, 1)
        self.assertNotIn('retry', error)
        self.assertEqual(len(sent), 1)
        return sent[0]

    def test_lost_receipt_and_deleted_cache_do_not_schedule_a_second_write(self):
        self.lose('chat', body=b'unconfirmed')
        self.state.unlink()
        self.cli('A', 'me')
        page = self.cli('A', 'messages')
        self.assertEqual([m['body'] for m in page['items']].count('unconfirmed'), 1)

    def test_one_dm_survives_a_lost_reply_without_another_command(self):
        request = client_rpc.request
        sent = []

        def disconnect(port, member, action, data, key, *args, **kwargs):
            response = request(port, member, action, data, key, *args, **kwargs)
            if action == 'send':
                sent.append((key, data.copy()))
                if len(sent) == 1:
                    self.assertEqual(response[0], 200)
                    raise TransportError('direct', ConnectionResetError())
            return response

        body = b'one complete letter\n' * 10000
        with patch.object(client_rpc, 'request', side_effect=disconnect):
            receipt = self.skill('A', 'send', self.cli('B', '--brief', 'me')['member_id'], body=body)
        self.assertIn('已发送', receipt)
        first, second = sent
        self.assertEqual(first, second)
        letter, = self.cli('B', 'messages', '--with', self.a)['items']
        self.assertEqual(letter['body'].encode(), body)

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
        self.cli('A', '--key', self.root / 'B/member.key', 'chat', body=body, error='member_state_conflict')
