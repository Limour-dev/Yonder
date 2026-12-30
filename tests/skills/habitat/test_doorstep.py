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
        self.cli('A', 'claim-ubi', '--amount', '1000')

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
        for body in ('  ', 'unknown ⟬D990⟭', 'valid start ' * 10000 + '⟬D990⟭'):
            failed = subprocess.run([self.yonder, 'send', u], input=body, text=True, capture_output=True, timeout=15)
            self.assertNotEqual(failed.returncode, 0)
            self.assertFalse((self.home / 'yonder/guilds').exists())
        failed = subprocess.run([self.yonder, 'send', u, '--ack', '⟬M990⟭'], input='Thanks', text=True,
                                capture_output=True, timeout=15)
        self.assertIn('unknown_reference', failed.stderr)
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

    def test_future(self):
        import time
        from skills.habitat.scripts.residency import settings, store, wishes
        x, u = self.letter('future')
        self.decide(x, '加入公会')
        y = self.yonder
        h = self.home / 'bin/habitat'
        g = re.search('⟬G[0-9]+⟭', self.run_cli(y, x))[0]
        self.run_cli(self.habitat, '--home', self.home, 'init')
        root = self.home / 'resident'
        with (root / 'resident.toml').open('a') as cfg:
            cfg.write('\nmail=true\nfuture=true\n')
        self.run_cli(self.habitat, '--home', self.home, 'resume')

        def pick(label, text):
            match = re.search(label + r'.*?(⟬[A-Z][0-9]+⟭)', text)
            self.assertIsNotNone(match, text)
            return match[1]

        def observe():
            with store.open_home(root) as db:
                wishes.observe(settings.Paths(self.home), db, settings.config(root), int(time.time()) + 3600, lambda: False)

        self.cli('A', 'publish-article', 'Archive', body=b'old')
        articles = self.run_cli(y, 'list', 'articles', g)
        authors = re.search('⟬Q[0-9]+:作者⟭', articles)[0]
        q = pick('发表的文献', self.run_cli(y, authors, '?'))
        start = pick('留意每一个新答案', self.run_cli(y, q, '?'))
        dm = pick('寄信', self.run_cli(y, u, '?'))
        fund = pick('建立基金', self.run_cli(y, g, '?'))
        refused = subprocess.run([h, start, '便=' + fund, '填金额=1', '!'], capture_output=True, timeout=15)
        self.assertNotEqual(refused.returncode, 0)
        schedule = self.run_cli(h, start, '准备=' + dm, '填正文=读读{这次.文献}', '!')
        w = pick('已建立', schedule)
        self.assertIn(q, self.run_cli(y, w))
        self.cli('A', 'publish-article', 'Spring', body=b'new')
        observe()
        observe()
        desk = pick('留给自己的东西', self.run_cli(h))
        letters = self.run_cli(y, desk)
        self.assertEqual(letters.count('书桌'), 1, letters)
        prepared = re.search('⟬C[1-9][0-9]*⟭', letters)[0]
        self.assertIn('读读', self.run_cli(h, prepared))
        self.assertFalse(self.cli('A', 'pending-mail')['items'])
        build = pick('建立一份安排', self.run_cli(h, '?'))
        self.run_cli(h, build, '延时=1s', '便=' + prepared, '!')
        observe()
        observe()
        self.assertTrue(self.cli('A', 'pending-mail')['items'], self.run_cli(h, pick('家中发生', self.run_cli(h))))
        recipe = pick('可随信传递', self.run_cli(h, start, '准备=' + dm, '填正文=读读{这次.文献}', '若作者=我', '?'))
        shared = pick('尚未寄出', self.run_cli(h, recipe, '公会=' + g, '!'))
        self.assertIn('尚未实施', self.run_cli(y, shared))
        self.run_cli(y, 'send', u, text='试试' + shared)
        # Lin can read both originals without a Habitat, but cannot establish an arrangement.
        lin = ['skills/yonder/yonder', '--home', self.root / 'A', '--port', self.port]
        guild = pick('', self.run_cli(*lin))
        mail = pick('', self.run_cli(*lin, 'list', 'mail', guild))
        proposal = pick('试试', self.run_cli(*lin, mail))
        enclosed = pick('准备:C', self.run_cli(*lin, proposal))
        self.assertIn('收件人', self.run_cli(*lin, enclosed))
        refused = subprocess.run([*lin, proposal, '!'], capture_output=True, timeout=15)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn('Habitat', refused.stderr.decode())
        # The same letter opens in a different home, even with a different code book.
        other = self.root / '.habitat' / 'North'
        self.run_cli(self.habitat, 'settle', 'North')
        self.run_cli('skills/yonder/yonder', 'install', other)
        with (other / 'resident/resident.toml').open('a') as cfg:
            cfg.write('\nfuture=true\n')
        invitation = self.root / 'north.invite'
        self.cli('A', 'invite', invitation)
        north = other / 'bin/yonder'
        self.run_cli(north, '--port', self.port, 'join', 'North', invitation, '--as', 'here')
        ng = self.run_cli(north).split()[0]
        self.run_cli(north, 'send', ng, '--public', text='north here')
        people = self.run_cli(y, 'list', 'messages', g)
        person = re.search('⟬U[0-9]+⟭', people)[0]
        self.run_cli(y, 'send', person, text='试试' + shared)
        inbox = self.run_cli(north, 'list', 'mail', ng)
        letter = re.search('⟬M[0-9]+⟭', inbox)[0]
        received = pick('试试', self.run_cli(north, letter))
        self.assertIn('尚未实施', self.run_cli(north, received))
        opened = self.run_cli(north, received, '?')
        nested = pick('准备=', opened)
        self.assertIn('收件人', opened)
        self.assertIn('收件人', self.run_cli(north, nested))
        same = self.run_cli(north, received, '便=' + nested)
        self.assertIn('届时直接实施', same)
        self.assertIn('填正文', same)
        self.assertIn('收件人', same)
        edited = self.run_cli(north, received, '便=留给我', '事物={这次.文献}')
        self.assertNotIn('填正文', edited)
        self.assertNotIn('收件人', edited)
        self.assertNotIn('准备=', edited)
        self.assertIn('留给我', edited)
        own = pick('已建立', self.run_cli(north, received, '!'))
        self.assertIn('等待中', self.run_cli(north, own))
        self.assertIn('若作者="我"', self.run_cli(north, own))
        self.run_cli(h, pick('结束这份', self.run_cli(h, w, '?')), '!')
        self.assertIn('等待中', self.run_cli(north, own))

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
