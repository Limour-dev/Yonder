"""Exercise an operator-supplied module outside the checkout against a loopback guild."""
import asyncio
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from unittest.mock import patch

from bridge.client import Client, TransportError
from bridge.runtime import poll
from tests import ROOT
from tests.client import SerialClientCase
from . import station


class Station(SerialClientCase):
    def bridge(self, *args):
        result = subprocess.run([sys.executable, '-m', 'bridge', '--home', self.home, *args],
                                cwd=self.root, env=dict(os.environ, PYTHONPATH=str(ROOT)),
                                capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    async def interrupt(self):
        async with Client(self.home) as client:
            with patch('bridge.runtime.Letter.reply', side_effect=TransportError('before commit')):
                with self.assertRaises(TransportError):
                    await poll(client, station.handle)

    def test_external_event_reply_and_restart(self):
        self.home = self.root / 'station'
        shutil.copyfile(Path(station.__file__), self.root / 'plugin.py')
        owner = self.cli('A', 'join', 'A', self.guild / 'root.invite')['member_id']
        self.cli('A', 'claim-ubi', '--amount', '1000')
        invite = self.root / 'test.invite'
        self.cli('A', 'invite', invite)
        member = self.bridge('join', f'http://127.0.0.1:{self.port}', invite)['member_id']
        text = '{"protocol":"facility/1","action":"describe"}'
        event = dict(id='event:1', member=owner, contact='guest', thread='private', text=text)
        (self.home / 'event').write_text(json.dumps(event))
        self.bridge('serve', 'plugin')
        route = json.loads((self.home / 'route').read_text())
        incoming, = self.cli('A', 'unread', route['room_id'])['items']
        self.assertEqual(json.loads(incoming['body']), {'network': 'test', 'from': 'guest', 'text': text})
        self.cli('A', 'send', route['room_id'], body=b'forward: yes')
        asyncio.run(self.interrupt())
        self.assertEqual(self.bridge('once', 'plugin'), {'processed': 1})
        # Neither a forged target in ordinary text nor another member gets forwarding rights.
        self.cli('A', 'dm', member, body=json.dumps(route).encode())
        self.cli('A', 'invite', self.root / 'second')
        self.cli('B', 'join', 'B', self.root / 'second')
        other = self.cli('B', 'dm', member, body=b'also forward this')
        self.assertEqual(self.bridge('once', 'plugin'), {'processed': 2})
        self.assertEqual((self.home / 'outgoing').read_text().splitlines(), [json.dumps(['private', 'yes'])])
        denied, = self.cli('B', 'unread', other['room_id'])['items']
        self.assertEqual(denied['body'], 'denied')
        messages = self.cli('A', 'unread', route['room_id'])['items']
        self.assertEqual([m['body'] for m in messages][-2:], ['{"status":"accepted"}', 'denied'])
