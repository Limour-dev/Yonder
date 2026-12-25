"""An independent facility and a standard client meet in an isolated guild."""
import json
import subprocess
import sys

from bridge.client import Client
from tests.client import ClientCase
from . import calculator


DESCRIBE = '{"protocol":"facility/1","action":"describe"}'
ADD = {'protocol': 'facility/1', 'action': 'invoke', 'request_id': '加法',
       'operation': 'math.add', 'arguments': {'a': 37, 'b': -5}}


class Calculator(ClientCase):
    def bridge(self, *args):
        result = subprocess.run([sys.executable, '-m', 'bridge', '--home', self.root / 'station', *args],
                                capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_no_default_facility(self):
        for command in ('publish', 'once', 'serve'):
            result = subprocess.run([sys.executable, '-m', 'bridge', '--home', self.root / 'station', command],
                                    capture_output=True, timeout=20)
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn(b'facility', result.stderr)

    def test_discover_describe_invoke(self):
        self.cli('A', 'join', 'A', self.guild / 'root.invite')
        invite = self.root / 'test.invite'
        self.cli('A', 'invite', invite)
        join = ('join', f'http://127.0.0.1:{self.port}', invite, '--name', '计算站')
        member = self.bridge(*join)['member_id']
        self.assertEqual(self.bridge(*join)['member_id'], member)
        with self.assertRaises(ValueError):
            Client(self.root / 'station', 'https://different.invalid')
        self.bridge('publish', calculator.__name__)
        station, = self.cli('A', 'people', '--skill', 'calculator')['items']
        self.assertEqual(station['member_id'], member)
        self.assertIn('ephemeral-dm', station['skills'])
        self.cli('A', 'dm', member, body=b'hello')
        describe = self.cli('A', 'dm', member, body=DESCRIBE.encode())
        invoke = self.cli('A', 'dm', member, body=json.dumps(ADD).encode())
        self.assertEqual(self.bridge('once', calculator.__name__), {'processed': 3})
        self.assertEqual(self.bridge('once', calculator.__name__), {'processed': 0})
        manifest, result = self.cli('A', 'unread', invoke['room_id'])['items']
        self.assertEqual(manifest['reply_to_id'], describe['message_id'])
        self.assertIn('math.add', json.loads(manifest['body'])['operations'])
        self.assertEqual(result['reply_to_id'], invoke['message_id'])
        self.assertEqual(json.loads(result['body']), {'protocol': 'facility/1', 'action': 'result',
                                                     'request_id': '加法', 'output': 32})
