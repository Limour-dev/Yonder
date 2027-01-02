"""Representative resident workflows through the rendered Skill client."""
import json
import re
from unittest.mock import patch

from skills.yonder.scripts import scene
from .command import SkillCase


class Business(SkillCase):
    def boot(self):
        self.server_command('init', self.guild, '--ubi-cap', '1000')
        self.start(self.guild)
        self.a = self.cli('A', 'join', 'Ada', self.guild / 'root.invite')['member_id']
        self.cli('A', 'claim-ubi', '--amount', '1000')
        self.cli('A', 'invite', self.root / 'inv')
        self.b = self.cli('B', 'join', 'Bob', self.root / 'inv')['member_id']
        self.home = self.root / 'A'
        self.enterContext(patch.object(scene, 'record_lines', side_effect=AssertionError('diagnostic view')))

    @property
    def guild_code(self):
        return re.search(r'⟬G\d+⟭', self.view('list', 'guilds'))[0]

    def view(self, *args, body=b'', failed=False):
        reply = self.skill_command('--home', self.home, '--port', self.port, *args, body=body)
        self.assertFalse({'--full', '--detail', '--brief', '--raw', '--verbose', '--json'}.intersection(reply.args))
        self.assertEqual(bool(reply.returncode), failed, reply.stderr)
        output = (reply.stderr if failed else reply.stdout).decode()
        self.assertNotRegex(output, r'--(?:full|detail)\b|node_id|unread_ids|recent_ids|sent_ids')
        return output

    def test_correspondence_from_blank_card_to_old_letter(self):
        guild = self.guild_code
        public = re.search(r'⟬R\d+⟭', self.view(guild))[0]
        self.assertIn('还没有留言', self.view(public))
        self.assertIn(public, self.view('send', public, body=b'public'))
        self.assertIn('public', self.view('list', 'messages', guild))
        self.view('wait', public, '--timeout', '0')
        for i in range(5):
            self.cli('B', 'chat', body=f'new{i}'.encode())
        self.assertIn(public, self.view('wait', public, '--timeout', '0'))
        self.assertIn('--next', self.view(public))
        self.assertIn('public', self.view(public, '--next'))
        bob = self.cli('B', '--brief', 'me')['member_id']
        private = re.search(r'⟬R\d+⟭', self.view(bob))[0]
        self.assertIn('还没有通信', self.view(private))
        first = self.view('send', private, body=b'first')
        mid = re.search(r'⟬M\d+⟭', first)[0]
        self.assertIn(private, first)
        self.cli('B', 'dm', self.a, body=b'answer')
        self.assertIn('answer', self.view(private))
        self.assertIn(private, self.view(mid))
        self.assertIn(private, self.view(mid, '--context'))
        self.assertIn('answer', self.view('wait', private, '--timeout', '0'))
        self.assertIn(private, self.view('send', bob, body=b'next'))
        self.cli('A', 'invite', self.root / 'new')
        self.cli('C', 'join', 'Kim', self.root / 'new')
        kim = self.cli('C', '--brief', 'me')['member_id']
        fixed = re.search(r'⟬R\d+⟭', self.view('send', bob, kim, body=b'fixed'))[0]
        self.assertIn(kim, self.view(fixed))
        self.assertIn(fixed, self.view('send', kim, bob, body=b'again'))
        self.assertNotIn('fixed', self.view(private))

    def test_different_doorways_for_one_work(self):
        guild = self.guild_code
        book = self.view('create', 'object', guild)
        obj = re.search(r'⟬O\d+⟭', book)[0]
        self.assertIn('公开说明', self.view('send', obj, body='借给一人'.encode()))
        place = re.search(r'⟬S\d+⟭', self.view('open', 'interior', obj, '--title', '书'))[0]
        self.assertIn('借给一人', self.view('read', obj))
        self.assertIn(obj, self.view('read', place))
        self.view('send', place, body=b'inside')
        self.assertNotIn('inside', self.view('list', 'messages', guild))
        receipt = self.view('publish', 'article', guild, 'holder', '--object', obj, body=b'private text')
        work = re.search(r'⟬D\d+⟭', receipt)[0]
        self.assertIn('直接持有', self.view('read', work))
        self.assertNotIn(work, self.view('list', 'articles', guild, '--space', place))
        self.view('access', work, '--space', place)
        self.assertIn(work, self.view('list', 'articles', guild, '--space', place))
        self.assertEqual(self.cli('B', 'search')['items'], [])
        self.view('access', work, '--world')
        self.assertEqual(len(self.cli('B', 'search')['items']), 1)
        self.assertIn(work, self.view('list', 'uses', work))

    def test_explicit_amount_and_complete_traversal(self):
        for i in range(43):
            self.cli('A', 'chat', body=f'read-{i}'.encode())
        first = self.cli('B', 'messages', '--limit', '23')
        rest = self.cli('B', 'messages', '--next', '--all')
        self.assertEqual(len(first['items']), 23)
        self.assertEqual([m['body'] for m in first['items'] + rest['items']],
                         [f'read-{i}' for i in reversed(range(43))])
        self.assertIn('read-0', self.view('list', 'messages', self.guild_code, '--limit', '1000'))
        self.assertEqual(len(self.cli('B', 'lobby', '--chat-limit', '100')['chat']['public']), 43)

    def test_resuming_a_verified_file_after_client_exit(self):
        import ssl
        if not getattr(ssl, 'HAS_PSK', False):
            self.skipTest('requires TLS PSK')
        from skills.yonder.scripts.client import relay_client
        source, dest = self.root / 'source', self.root / 'dest'
        block = b'a' * relay_client.RELAY_BLOCK
        source.write_bytes(block * 3 + b'end')
        ticket = self.cli('B', 'relay', 'put', self.a, '--file', source)['transfer']
        take = ('A', 'relay', 'take', ticket)
        def interrupt(session, event):
            if event == 'downloaded' and session.offset == 2 * len(block):
                raise OSError('simulated exit')
        with patch.object(relay_client.Session, 'progress', interrupt):
            self.cli(*take, '--out', dest, error='relay_failed')
        self.assertEqual(dest.read_bytes(), block * 2)
        dest.write_bytes(b'x' * len(block) * 2)
        self.cli(*take, '--resume', dest, error='relay_conflict')
        dest.write_bytes(block * 2)
        self.assertTrue(self.cli(*take, '--resume', dest)['complete'])
        self.assertEqual(dest.read_bytes(), source.read_bytes())
        self.cli(*take, '--resume', dest, error='relay_gone')

    def test_write_read_share_by_address(self):
        guild = self.guild_code
        draft = self.view('create', 'draft', guild, body=b'private writing')
        code = re.search(r'⟬F\d+⟭', draft)[0]
        self.assertIn('private writing', self.view('read', code))
        bob = self.cli('B', '--brief', 'me')['member_id']
        self.view('access', code, '--member', bob, '--set', 'read', 'cite')
        self.view('access', code, '--guild', '--set', 'read')
        event = re.search(r'⟬E\d+⟭', self.view('list', 'originals', guild, '--keyword', 'writing'))[0]
        self.assertIn('private writing', self.view('read', 'original', event))
        self.assertIn('署明出处', self.view('list', 'grants', code))
        queued = self.view('send', guild, '--public', '--after', '5h', body=code.encode())
        ref = re.search(r'⟬E\d+⟭', queued)[0]
        self.assertIn(ref, self.view('list', 'outbox', guild))

    def test_inlet_work_and_query_wait(self):
        guild = self.guild_code
        work = 'return set-inlet(名称="来信", 寄件="resident", 历史="public", 通知="owner");'
        command = json.loads(self.view('ydr', 'import', guild, body=work.encode()))['export']['command_id']
        receipt = self.view(command, '确认=开放', '!')
        ref = re.search(r'⟬R[0-9]+⟭', receipt)[0]
        preview = self.view('inlet', ref)
        self.assertIn('尚未寄出', preview)
        owner = re.search(r'⟬U[0-9]+⟭', preview)[0]
        source = 'return ask("SELECT 信件 FROM 可读来信");'.encode()
        baseline = json.loads(self.view('ydr', 'wait', guild, body=source))
        self.assertEqual(baseline['count'], 0)
        self.view('send', ref, '--owner', owner, '--audience', ref, '--edition', '1', '--accept-history', 'public', body=b'new')
        changed = json.loads(self.view('ydr', 'wait', guild, '--state', baseline['state'], '--seconds', '0', body=source))
        self.assertEqual((changed['count'], changed['status']), (1, 'changed'))



    def test_a_backing_uses_its_real_terms_and_only_the_payers_decision(self):
        guild = self.guild_code
        alice, bob = (self.cli(who, '--brief', 'me')['member_id'] for who in 'AB')
        balance = self.cli('A', 'wallet')['available_g']
        self.home = self.root / 'B'
        work = re.search(r'⟬V\d+⟭', self.view('sign', '译稿', guild))[0]
        menu = json.loads(self.view(work, '--format=json', '?'))['paths']
        back = next(p['ref'] for p in menu if p['title'].startswith('出资保障'))
        proposed = json.loads(self.view(back, '--write', '给{受益人}保管{金额} G，限{期限秒}秒，由{确认人}确认{标准}。',
                                        '受益人=' + bob, '永恒费用=2', '金额=30', '期限秒=3600', '确认人=' + alice,
                                        '--format=json', '?'))['command_id']
        self.view(proposed, '确认=出资', '?', failed=True)
        self.view('send', alice, body=proposed.encode())
        payee = self.cli('B', 'wallet')['available_g']
        self.home = self.root / 'A'
        ready = json.loads(self.view(proposed, '标准=首段', '--format=json', '?'))
        statement = f'给{bob}保管30 G，限3600秒，由{alice}确认首段。'
        self.assertEqual(ready['written'], statement)
        self.view(ready['command_id'], '!', failed=True)
        self.assertEqual(self.cli('A', 'wallet')['available_g'], balance)
        self.assertEqual(len(self.cli('A', 'promises')['items']), 1)
        receipt = self.view(ready['command_id'], '确认=出资', '!')
        self.assertIn(statement, self.view(re.search(r'⟬V\d+⟭', receipt)[0]))
        self.assertEqual(self.cli('A', 'wallet')['available_g'], balance - 32)
        self.assertEqual(self.cli('B', 'wallet')['available_g'], payee)
