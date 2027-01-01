"""An independent facility and a standard client meet in an isolated guild."""
import asyncio
import json
import subprocess
import sys

from bridge.client import Client
from bridge.runtime import letters
from tests.client import ClientCase
from . import calculator


DESCRIBE = '{"protocol":"facility/1","action":"describe"}'
ADD = {'protocol': 'facility/1', 'action': 'invoke', 'request_id': '加法',
       'operation': 'math.add', 'arguments': {'a': 37, 'b': -5}}


class Calculator(ClientCase):
    def bridge(self, *args, home=None):
        result = subprocess.run([sys.executable, '-m', 'bridge', '--home', home or self.root / 'station', *args],
                                capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_module_must_be_chosen_explicitly(self):
        for command in ('publish', 'once', 'serve'):
            result = subprocess.run([sys.executable, '-m', 'bridge', '--home', self.root / 'station', command],
                                    capture_output=True, timeout=20)
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn(b'module', result.stderr)

    def test_return_to_first_guild_with_the_same_identity_and_description(self):
        other = ClientCase()
        self.addCleanup(other.doCleanups)
        other.setUp()
        origins = [f'http://127.0.0.1:{guild.port}' for guild in (self, other)]
        module = calculator.__name__
        members = []
        for guild, origin in zip((self, other), origins):
            guild.cli('A', 'join', 'A', guild.guild / 'root.invite')
            guild.cli('A', 'claim-ubi', '--amount', '1000')
            invite = guild.root / 'invite'
            guild.cli('A', 'invite', invite)
            home = guild.root / 'station'
            member = self.bridge('join', origin, invite, home=home)['member_id']
            members.append(member)
            self.bridge('publish', module, home=home)
            guild.cli('A', 'dm', member, body=DESCRIBE.encode())

        # Serving only B leaves A's mail untouched. Reopen both original identities.
        second = other.root / 'station'
        self.assertEqual(self.bridge('once', module, home=second), {'processed': 1})
        other.cli('A', 'dm', members[1], body=DESCRIBE.encode())
        both = ('--home', second)
        published = self.bridge(*both, 'publish', module)
        for origin, member in zip(origins, members):
            self.assertEqual(published[origin]['member_id'], member)
            self.assertTrue(published[origin]['unchanged'])
        self.assertEqual(self.bridge(*both, 'once', module), {o: {'processed': 1} for o in origins})
        self.assertEqual(self.bridge(*both, 'once', module), {o: {'processed': 0} for o in origins})

    def test_publish_and_exchange_private_letters(self):
        self.cli('A', 'join', 'A', self.guild / 'root.invite')
        self.cli('A', 'claim-ubi', '--amount', '1000')
        invite = self.root / 'test.invite'
        self.cli('A', 'invite', invite)
        join = ('join', f'http://127.0.0.1:{self.port}', invite, '--name', '计算站')
        member = self.bridge(*join)['member_id']
        self.assertEqual(self.bridge(*join)['member_id'], member)
        with self.assertRaises(ValueError):
            Client.create_or_open(self.root / 'station', 'https://different.invalid')
        asyncio.run(self.exchange(member))

    async def exchange(self, member):
        async with Client(self.root / 'station') as client:
            await self.check_exchange(client, member)

    async def check_exchange(self, client, member):
        self.bridge('set-dm-retention', 'temporary')
        alternate = '我在读一本关于月亮的书。'
        published = await client.publish(alternate, key='alternate')
        self.assertEqual(await client.publish(alternate, key='alternate'), published)
        reused = await client.publish(original_id=published['event_id'], key='reuse')
        self.assertTrue(reused['unchanged'])
        with self.assertRaises(ValueError):
            await client.publish(alternate, original_id=published['event_id'])
        station = self.bridge('publish', calculator.__name__)
        self.assertEqual(station['member_id'], member)
        self.assertFalse(station.get('unchanged', False))
        self.assertTrue((await client.publish(calculator.PROFILE))['unchanged'])
        self.assertEqual((await client.call('me', {}))['dm_retention'], 'temporary')
        self.cli('A', 'dm', member, body=b'hello')
        self.cli('A', 'dm', member, body=DESCRIBE.encode())
        invoke = self.cli('A', 'dm', member, body=json.dumps(ADD).encode())
        (event,), after = await client.wait(timeout=0)
        self.assertEqual(event['message_id'], invoke['message_id'])
        (events, cursor), first = await asyncio.gather(client.wait(after, timeout=0),
                                                       anext(letters(client, invoke['room_id'])))
        self.assertEqual(cursor, after)
        self.assertEqual(first.message['retention'], 'temporary')
        self.assertFalse(events)
        self.assertEqual((await first.details())['body'], 'hello')
        self.assertEqual(self.bridge('once', calculator.__name__), {'processed': 3})
        self.assertEqual(self.bridge('once', calculator.__name__), {'processed': 0})
        manifest, result = self.cli('A', 'unread', invoke['room_id'])['items']
        self.assertNotIn('reply_to_id', manifest)
        self.assertIn('math.add', json.loads(manifest['body'])['operations'])
        self.assertNotIn('reply_to_id', result)
        self.assertEqual(json.loads(result['body']), {'protocol': 'facility/1', 'action': 'result',
                                                     'request_id': '加法', 'output': 32})
        delivery = await client.dm(first.sender, 'done', key='job:' + first.message_id)
        self.assertEqual(delivery['room_id'], first.room_id)
        self.assertEqual(await client.dm(first.sender, 'done', key='job:' + first.message_id), delivery)
