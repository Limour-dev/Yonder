"""From a fresh home into correspondence, before membership."""
import re
import subprocess
from pathlib import Path

from tests.client import ClientCase


class Doorstep(ClientCase):
    def setUp(self):
        super().setUp()
        self.home = self.root / '.habitat' / 'Alice'
        self.yonder = self.home / 'bin/yonder'
        self.habitat = Path('skills/habitat/habitat').absolute()
        self.run_cli(self.habitat, 'settle', 'Alice')
        self.run_cli('skills/yonder/yonder', 'install', self.home)
        self.cli('A', 'join', 'Lin', self.guild / 'root.invite')

    def run_cli(self, *argv, text=''):
        result = subprocess.run(argv, capture_output=True, input=text, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        return result.stdout

    def letter(self, name, kind='--letter'):
        path = self.root / name
        self.cli('A', 'invite', path, kind, '--title', '山', body=b'river')
        x = self.run_cli(self.habitat, 'deliver', 'Alice', path).split()[-1]
        self.assertIn(x, self.run_cli(self.yonder))
        shown = self.run_cli(self.yonder, x)
        self.assertIn('river', shown)
        return x, re.search('⟬U[0-9]+⟭', shown)[0]

    def decide(self, x, label):
        choices = self.run_cli(self.yonder, x, '?')
        command = re.search(label + '.*?(⟬C[0-9]+⟭)', choices)[1]
        self.assertIn('尚未实施', self.run_cli(self.yonder, command))
        return self.run_cli(self.yonder, command, '!')

    def test_only_correspondence(self):
        article = self.cli('A', 'publish-article', 'Map', body=b'River bends')['article_id']
        self.cli('A', 'article-access', article, '--share-with-guests')
        ref = self.cli('A', '--brief', 'article', article)['article_id']
        path = self.root / 'contact'
        self.cli('A', 'invite', path, '--contact', body=f'Look at {ref}'.encode())
        x = self.run_cli(self.habitat, 'deliver', 'Alice', path).split()[-1]
        choices = self.run_cli(self.yonder, x, '?')
        self.assertNotIn('加入公会，', choices)
        text = self.run_cli(self.yonder, x)
        paper = re.search('⟬D[0-9]+⟭', text)[0]
        self.assertIn('River bends', self.run_cli(self.yonder, paper))
        self.assertFalse((self.home / 'yonder/guilds').exists())
        self.assertIn('没有加入', self.decide(x, '建立私人往来'))
        self.run_cli(self.yonder, 'send', re.search('⟬U[0-9]+⟭', text)[0], text=f'About {paper}')

    def test_no_contact_by_accident(self):
        x, u = self.letter('first')
        for body in ('  ', 'unknown ⟬D990⟭'):
            failed = subprocess.run([self.yonder, 'send', u], input=body, text=True, capture_output=True, timeout=15)
            self.assertNotEqual(failed.returncode, 0)
            self.assertFalse((self.home / 'yonder/guilds').exists())
        self.decide(x, '谢绝')
        self.assertNotIn('私人往来', self.run_cli(self.yonder))
        self.assertNotIn('写信', self.run_cli(self.yonder, x, '?'))
        self.assertIn('已谢绝', self.run_cli(self.yonder, u))
        fresh, same = self.letter('second', '--contact')
        self.assertEqual(u, same)
        self.run_cli(self.yonder, 'send', u, text='Hello again')
        self.assertIn('已建立私人往来', self.run_cli(self.yonder, fresh))
        self.assertNotIn('已建立私人往来', self.run_cli(self.yonder, x))
        self.assertIn('Hello again', self.run_cli(self.yonder, 'list', 'messages', u))

    def test_two_invitations_do_not_choose_for_me(self):
        first, u = self.letter('admission')
        second, _ = self.letter('introduction', '--contact')
        reply = subprocess.run([self.yonder, 'send', u], input='Hello', text=True, capture_output=True, timeout=15)
        self.assertNotEqual(reply.returncode, 0)
        self.assertFalse((self.home / 'yonder/guilds').exists())
        for x in (first, second):
            self.assertIn(x, reply.stderr)
        self.decide(second, '建立私人往来')
        self.run_cli(self.yonder, 'send', u, text='Hello')
        self.assertIn('加入公会，', self.run_cli(self.yonder, first, '?'))
        self.assertNotIn('首次回信', self.run_cli(self.yonder, first, '?'))

    def test_withdrawn_invitation_remains_readable(self):
        x, u = self.letter('unused')
        issued = self.cli('A', 'invites')['items'][0]['invite_id']
        self.cli('A', 'revoke-invite', issued)
        self.assertIn('已撤回', self.decide(x, '核验'))
        self.assertIn('river', self.run_cli(self.yonder, x))
        self.assertNotIn('加入公会，', self.run_cli(self.yonder, x, '?'))
        self.assertNotIn('写信', self.run_cli(self.yonder, u, '?'))
        self.assertFalse((self.home / 'yonder/guilds').exists())

    def test_knock_only_after_consent(self):
        from skills.habitat.scripts.residency import store
        lin = self.root / '.habitat' / 'Lin'
        self.run_cli(self.habitat, 'settle', 'Lin')
        self.run_cli('skills/yonder/yonder', 'install', lin)
        for home in (self.home, lin):
            self.run_cli(self.habitat, '--home', home, 'init')
            with (home / 'resident/resident.toml').open('a') as cfg:
                cfg.write('\ndoorbell=true\n')
        sender = lin / 'bin/yonder'
        invite = self.root / 'lin.invite'
        self.cli('A', 'invite', invite)
        self.run_cli(sender, '--port', self.port, 'join', 'Host', invite, '--as', 'here')
        g = self.run_cli(sender).split()[0]
        path = self.root / 'private.invite'
        self.run_cli(sender, 'invite', g, path, '--contact', text='river')
        x = self.run_cli(self.habitat, 'deliver', 'Alice', path).split()[-1]
        u = re.search('⟬U[0-9]+⟭', self.run_cli(self.yonder, x))[0]
        self.run_cli(self.yonder, 'send', u, text='hi')
        knock = [self.home / 'bin/habitat', 'self', 'knock', u]
        reply = self.run_cli(*knock)
        with store.open_home(lin / 'resident', readonly=True) as db:
            self.assertIsNone(store.get(db, 'knock'))
        self.run_cli(lin / 'bin/habitat', 'self', 'plan', '--knocks', 'on')
        self.assertEqual(reply, self.run_cli(*knock))
        with store.open_home(lin / 'resident', readonly=True) as db:
            self.assertRegex(store.get(db, 'knock')[0], '^⟬U[0-9]+⟭$')

    def test_meeting(self):
        x, u = self.letter('first')
        self.assertFalse((self.home / 'yonder/guilds').exists())
        self.assertIn('已核验', self.decide(x, '核验'))
        self.assertIn('公会已核验署名', self.run_cli(self.yonder, x))
        original = re.search('⟬M[0-9]+⟭', self.run_cli(self.yonder, 'send', u, text='upstream'))[0]
        self.assertIn('river', self.run_cli(self.home / 'bin/habitat', x))
        self.run_cli(self.habitat, '--home', self.home, 'init')
        with (self.home / 'resident/resident.toml').open('a') as cfg:
            cfg.write('\nmail=true\n')
        plan = [self.home / 'bin/habitat', 'self', 'plan']
        self.assertIn(u, self.run_cli(*plan, '--once', u))
        sent = self.cli('A', 'pending-mail')['items'][0]
        room = sent['room_id']
        first = self.cli('A', 'messages', room)['items'][0]
        peer = first['sender']
        self.assertIn('尚未加入', self.run_cli(self.yonder))
        g = re.search('⟬G[0-9]+⟭', self.run_cli(self.yonder, x))[0]
        self.assertIn('尚未加入', self.run_cli(self.yonder, 'me', g))
        conversation = re.search('⟬R[0-9]+⟭', self.run_cli(self.yonder, u))[0]
        self.assertIn('已谢绝', self.decide(x, '谢绝'))
        self.assertIn(conversation, self.run_cli(self.yonder, u))
        self.assertIn('已建立私人往来', self.run_cli(self.yonder, x))
        their_ref = self.cli('A', '--brief', 'message', first['message_id'])['message_id']
        self.cli('A', 'dm', peer, body=f'map {their_ref}'.encode())
        self.assertIn(u, self.run_cli(*plan, '--once', u))  # Repeating it must not swallow the reply.
        notice = self.decide(original, '等这封信的回音')
        self.assertIn('已经有回音了', notice)
        self.assertNotIn(original, self.run_cli(*plan))
        self.assertIn('map', self.run_cli(self.yonder, 'list', 'messages', u))
        from skills.habitat.scripts.residency import life, settings, store
        with store.open_home(self.home / 'resident') as db, db:
            pending = life.reminders.pending(settings.Paths(self.home), db, settings.config(self.home / 'resident'), life.choices(db).plan)
            consume, snapshot = pending()
            self.assertIn('新来信 ⟬M', snapshot['notice'])
            self.assertNotIn('map', snapshot['notice'])
            consume()
        self.assertNotIn(u, self.run_cli(*plan))
        again, same = self.letter('again')
        self.assertEqual(same, u)
        self.assertIn('你加入了', self.decide(again, '加入公会'))
        self.assertIn(conversation, self.run_cli(self.yonder, u))
        self.assertNotIn('door-', self.run_cli(self.yonder))
        self.run_cli(self.yonder, 'send', u, text='dawn')
        self.assertEqual(self.cli('A', 'messages', room)['items'][0]['sender'], peer)
        self.assertIn('river', self.run_cli(self.yonder, x))
        self.assertIn('已安排', self.decide(u, '只为下一封'))
        self.assertIn(u, self.run_cli(*plan))
