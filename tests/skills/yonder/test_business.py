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

    def test_write_read_share_and_cancel_by_address(self):
        guild = self.guild_code
        draft = self.view('create', 'draft', guild, body=b'private writing')
        code = re.search(r'⟬F\d+⟭', draft)[0]
        self.assertIn('private writing', self.view('read', code))
        bob = self.cli('B', '--brief', 'me')['member_id']
        self.view('access', code, '--member', bob, '--set', 'read', 'cite')
        self.view('access', code, '--guild', '--set', 'read')
        self.view('access', code, '--guild', '--set')
        event = re.search(r'⟬E\d+⟭', self.view('list', 'originals', guild, '--keyword', 'writing'))[0]
        self.assertIn('private writing', self.view('read', 'original', event))
        self.assertIn('署明出处', self.view('list', 'grants', code))
        queued = self.view('send', guild, '--public', '--after', '5h', body=code.encode())
        ref = re.search(r'⟬E\d+⟭', queued)[0]
        self.assertIn(ref, self.view('list', 'outbox', guild))
        self.view('cancel', 'send', ref)
        self.assertNotIn(ref, self.view('list', 'outbox', guild))

    def test_inlet_work_and_query_wait(self):
        guild = self.guild_code
        work = 'return set-inlet(名称="来信", 寄件="resident", 历史="public", 通知="owner");'
        command = json.loads(self.view('ydr', 'import', guild, body=work.encode()))['export']['command_id']
        receipt = self.view(command, '确认=开放', '!')
        ref = re.search(r'⟬R[0-9]+⟭', receipt)[0]
        preview = self.view('inlet', ref)
        self.assertIn('尚未寄出', preview)
        owner = re.search(r'⟬U[0-9]+⟭', preview)[0]
        source = 'return ask("SELECT 信件 FROM 公开来信");'.encode()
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
                                        '受益人=' + bob, '金额=30', '期限秒=3600', '确认人=' + alice,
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
        self.assertEqual(self.cli('A', 'wallet')['available_g'], balance - 30)
        self.assertEqual(self.cli('B', 'wallet')['available_g'], payee)
