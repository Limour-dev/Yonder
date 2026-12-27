"""Real runner processes, isolated loopback guild and simulated pi-web; no model calls."""
import argparse
from contextlib import chdir, contextmanager, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from tests.skills.habitat.web import pi_web
from tests.skills.yonder.command import SkillCase
from skills.habitat.scripts import resident
from skills.habitat.scripts.residency import perception, policy, settings


@unittest.skipUnless(hasattr(os, 'WNOWAIT') and hasattr(os, 'waitid'), 'requires POSIX waitid')
class ResidentCLI(SkillCase):
    def setUp(self):
        super().setUp()
        self.addCleanup(os.umask, os.umask(0o077))  # Same private files as resident.run().
        # Exercise the host protocol in-process; the delivery worker still runs.
        def output(args, paths, port, *, client_home=None):
            self.assertIsNone(client_home)  # Only the isolated worker restores HOME.
            from skills.yonder.scripts.host import query
            self.assertIn(args['action'], ('me', 'attention', 'poll'))
            self.assertNotIn('delivery', args)
            return json.dumps(query(args, paths.home, port)).encode()

        self.enterContext(patch.object(resident.harness, 'client_output', output))

    def init_resident(self, home, owner, work):
        paths = settings.Paths(home, guild=owner != 'standalone')
        if paths.guild:
            self.install_entry(home)
        resident.init(paths, owner, str(work) if work else None)
        return paths

    def install_entry(self, home):
        from skills.yonder.scripts.entry import install
        with redirect_stdout(StringIO()):
            install(['--member', str(home)])



class HomeSignals(ResidentCLI):
    def subscribe(self, db, cfg, which):
        with db:
            resident.life.schedule(db, cfg, argparse.Namespace(reset=False, after=None, every=None, sleep=True,
                                                              on=list(cfg['signals']), off=[], quiet_until=None))
        grant = cfg['signals'][which]
        sources = settings.subscriptions(grant['events'])
        cache = resident.positions.EventPositions(db, grant['owner'], sources, which)
        paths = settings.Paths(Path(grant['key']).parent, guild=True)
        for field in ('baseline', 'updates'):
            reply = resident.harness.query(paths, None, 'poll', sources=sources, previous=cache.previous, seconds=0)
            cache.save(reply[field])

    def hear(self, paths, db, cfg, which, *, speech=None):
        result = []

        def once(*args, **kwargs):
            result.append(resident.tick(*args, **kwargs))
            return result[0]

        with pi_web(paths.home / 'resident') as (web, calls):
            outcomes = []
            if speech:
                room, text = speech
                web.sessions = [dict(id='test', cwd=str(paths.home))]
                web.after = (200, web.idle | dict(runningSessionIds=['test']))

                def speak():
                    try:
                        if web.tracked.wait(3):
                            for _ in range(12):
                                outcome = self.cli('A', 'say', '--room', room, body=text.encode())['outcome']
                                if outcome != 'faded':
                                    outcomes.append(outcome)
                                    break
                                time.sleep(.15)
                    finally:
                        web.after = (200, web.idle)

                sender = threading.Thread(target=speak)
                sender.start()
            deadline = time.monotonic() + 10
            resident.listener.listen(paths, db, cfg, lambda: result or time.monotonic() >= deadline,
                                     signal=which, tick=once)
            if speech:
                sender.join(5)
                self.assertEqual(outcomes, ['steer'])
                voice, = [c[2] for c in calls if c[0] == '/api/agent/test']
                self.assertEqual(voice['type'], 'steer')
                self.voice = voice['message']
            self.assertEqual(result, ['ok'])
            body, = [c[2] for c in calls if c[0] == '/api/agent/new']
            self.assertEqual(body['cwd'], str(paths.home))
            return body['message']

    def test_follow_a_letter_from_home(self):
        from skills.yonder.scripts.entry import install

        home = self.root / 'A quiet house'
        home.mkdir(mode=0o700)
        paths = self.init_resident(home, 'standalone', None)
        with redirect_stdout(StringIO()):
            install([str(home)])
        tool = home / 'bin/yonder'

        def read(*args, body=b''):
            return subprocess.check_output([tool, *args], input=body, timeout=10).decode()

        self.cli('A', 'join', 'Reed', self.guild / 'root.invite')
        invite = self.root / 'letter.invite'
        self.cli('A', 'invite', invite)
        read('--port', self.port, 'join', 'Shore', invite, '--as', 'sea')
        member = home / 'yonder/guilds/sea'
        me = self.cli(member, 'me')
        owner = f"{me['guild_id']}:{me['member_id']}"
        room = self.cli('A', 'dm', me['member_id'], body=b'earlier')['room_id']
        self.cli(member, 'unread', room)
        question = self.cli('A', '--brief', 'post-issue', 'Tides', body=b'Which peak?')['issue_id']
        space = self.cli('A', 'create-space', 'Study')['space_id']
        offer = self.cli('A', 'offer-space', space, 'invite', me['member_id'], '--version', '1')
        self.cli(member, 'decide-space', offer['offer_id'], 'accept')
        root = home / 'resident'
        with (root / 'resident.toml').open('a') as f:
            f.write(f'\n[signals.bell]\nkey="{member / "member.key"}"\nowner="{owner}"\n'
                    f'events=["room:{room}:message", "space:{space}:message"]\n')
        cfg = settings.config(root)
        db = sqlite3.connect(root / 'resident.db')
        db.row_factory = sqlite3.Row
        self.addCleanup(db.close)
        with db:
            db.execute('UPDATE clock SET paused=0')
        self.subscribe(db, cfg, 'bell')
        sent = self.cli('A', 'send', room, body=f'When is {question}?'.encode())
        self.cli('A', 'send-space', space, '--version', '2', body=b'Field notes')
        prompt = self.hear(paths, db, cfg, 'bell', speech=(room, f'See {question}'))
        for private in ('When is', 'earlier', 'Field notes', owner, space, room, sent['message_id'], 'member.key', '⟬I'):
            self.assertNotIn(private, prompt)
        self.assertIn(read('list', 'guilds').split()[0], prompt)
        # Same shape of short code, different audiences. No need to visit the space first.
        note = re.search(r'空间 ⟬S\d+⟭ · 新留言 (⟬M\d+⟭)', prompt)[1]
        discussion = read(note)
        self.assertIn('Field notes', discussion)
        studio = re.search(r'空间 (⟬S\d+⟭)', discussion)[1]
        board = re.search(r'list issues ⟬S\d+⟭', read(studio))[0]
        empty = read(*board.split())
        self.assertIn('现在和以后加入的成员可见', empty)
        post = re.search(r'publish issue ⟬S\d+⟭', empty)[0]
        follow = re.search(r'⟬I\d+⟭', read(*post.split(), 'New peak?', body=b'Compare mornings'))[0]
        self.assertIn(board, read(follow))
        self.assertNotIn('New peak?', read('list', 'issues', read('list', 'guilds').split()[0]))
        mid = re.search(r'新来信 (⟬M\d+⟭)', prompt)[1]
        letter = read(mid)
        self.assertIn('「Reed」', letter)
        self.assertIn(re.search(r'⟬R\d+⟭', prompt)[0], letter)
        self.assertNotIn('earlier', letter)
        issue = re.search(r'⟬I\d+⟭', letter)[0]
        self.assertIn(f'See {issue}', self.voice)
        self.assertIn(re.search(r'⟬R\d+⟭', prompt)[0], self.voice)
        self.assertNotIn('When is', self.voice)
        self.assertIn('Which peak?', read(issue))
        read('send', issue, body=b'At dawn.')
        self.assertIn(issue, read('list', 'comments', issue))
        self.assertEqual(self.cli(member, 'inbox')['total_unread'], 1)
        read('send', mid, body=f'{issue} at dawn'.encode())
        answer, = self.cli('A', '--brief', 'unread', room)['items']
        self.assertEqual(answer['body'], f'{question} at dawn')

    def test_worlds_share_clock_and_attention_not_content(self):
        home = self.root / 'home'
        home.mkdir(mode=0o700)
        paths = self.init_resident(home, 'standalone', None)
        root = home / 'resident'
        config = root / 'resident.toml'
        db = sqlite3.connect(root / 'resident.db')
        db.row_factory = sqlite3.Row
        self.addCleanup(db.close)
        with db:
            db.execute('UPDATE clock SET paused=0')
        for which in ('west', 'east'):
            if which == 'east':
                self.stop()
                self.guild = self.root / 'another'
                self.boot()
            sender = which + '-sender'
            self.cli(sender, 'join', 'publisher', self.guild / 'root.invite')
            self.cli(sender, 'invite', self.root / which)
            me = self.cli(which + '-member', 'join', 'reader', self.root / which)
            owner = f"{me['guild_id']}:{me['member_id']}"
            key = self.root / (which + '-member') / 'member.key'
            with config.open('a') as f:
                f.write(f'\n[signals.{which}]\nkey="{key}"\nowner="{owner}"\nevents=["public:message"]\n')
            cfg = settings.config(root)
            self.subscribe(db, cfg, which)
            with patch.object(perception.time, 'time', return_value=100 if which == 'west' else 110):
                refusal = perception.reserve(root, dict(cfg, interruption_limit=1), which)
                self.assertEqual(refusal, None if which == 'west' else 'busy')
            self.cli(sender, 'chat', body=b'external text')
            prompt = self.hear(paths, db, cfg, which)
            self.assertNotIn('⟬', prompt)  # A separate listening key grants no access at home.
            for secret in ('external text', which, owner, str(key), 'yonder wake'):
                self.assertNotIn(secret, prompt)
            view = resident.life.conditions(db, cfg)
            self.assertEqual(view['last_signal'], which)
            self.assertNotIn(str(key), json.dumps(view))
            self.assertNotIn(owner, json.dumps(view))
            grant = cfg['signals'][which]
            grant['events'] = ['discussion:notice']
            self.assertNotIn(which, resident.life.conditions(db, cfg)['plan']['on'])
            grant['events'] = ['public:message']
            with db:
                db.execute('UPDATE clock SET started=0')
        self.assertEqual(set(json.loads(db.execute('SELECT positions FROM listener').fetchone()[0])), {'east', 'west'})
        self.stop()
        with db:
            resident.life.put(db, 'plan', {})
            db.execute('UPDATE clock SET due=0')
        with pi_web(root), patch.object(resident.harness, 'query', side_effect=AssertionError):
            self.assertEqual(resident.tick(paths, db, cfg, lambda: False), 'ok')
        self.assertEqual(resident.clock.state(db)['used'], 3)


class ResidentCase(ResidentCLI):
    def setUp(self):
        super().setUp()
        self.base = self.root.resolve()
        self.cli('A', 'join', 'publisher', self.guild / 'root.invite')
        self.env = dict(os.environ, PATH=str(self.base) + os.pathsep + os.defpath,
                        UNRELATED='private', EXAMPLE='passed')
        pi = self.base / 'pi'
        pi.write_text('#!/bin/sh\ntouch calls\n')
        pi.chmod(0o700)

    def setup_home(self):
        invite = self.base / 'invite'
        self.cli('A', 'invite', invite)
        me = self.cli('pi-web user', 'join', 'test', invite)
        self.owner = f"{me['guild_id']}:{me['member_id']}"
        member = self.base / 'pi-web user'
        self.home = member / 'resident'
        self.work = self.base / 'workspace'
        self.work.mkdir()
        self.config = self.home / 'resident.toml'
        self.paths = self.init_resident(member, self.owner, self.work)
        self.clock = sqlite3.connect(self.home / 'resident.db')
        self.clock.row_factory = sqlite3.Row
        self.addCleanup(self.clock.close)

    def status(self):
        return resident.clock.state(self.clock)

    def listen_once(self, expected):
        # Stop at the first real decision, before the listener backs off or parks again.
        result = []
        deadline = time.monotonic() + 5

        def tick(*args, **kwargs):
            result.append(resident.tick(*args, **kwargs))
            return result[0]

        # Poll child exit promptly; keep the real monotonic deadline and process status.
        with (patch.dict(os.environ, self.env),
              patch.object(resident.harness, 'time', wraps=time) as timer):
            timer.sleep.side_effect = lambda delay: time.sleep(min(delay, .005))
            resident.listener.listen(self.paths, self.clock, settings.config(self.home),
                                     lambda: bool(result) or time.monotonic() > deadline, tick=tick)
        self.assertEqual(result, [expected])

    def set_clock(self, **values):
        with self.clock:
            fields = ', '.join(f'{name}=?' for name in values)
            self.clock.execute('UPDATE clock SET ' + fields, tuple(values.values()))

    def pi_web(self):
        self.setup_home()
        return pi_web(self.home)

    def subscribe(self):
        sources = settings.subscriptions(settings.config(self.home)['wake_events'])
        cache = resident.positions.EventPositions(self.clock, self.owner, sources)
        with patch.dict(os.environ, self.env, clear=True):
            reply = resident.harness.query(self.paths, None, 'poll', sources=sources, previous=cache.previous, seconds=0)
            cache.save(reply['baseline'])
            reply = resident.harness.query(self.paths, None, 'poll', sources=sources, previous=cache.previous, seconds=0)
            self.assertEqual((reply['status'], reply['events']), (200, []))
            cache.save(reply['updates'])

    def positions(self):
        raw, = self.clock.execute('SELECT positions FROM listener').fetchone()
        return {k: json.loads(v)['cursor'] for k, v in json.loads(raw).items()}


class MailDelivery(ResidentCase):
    def test_timer_checks_recipient_before_delivery(self):
        self.setup_home()
        guild, recipient = self.owner.split(':')
        self.cli('A', 'dm', recipient, body=b'wake up')
        sender = self.cli('A', 'me')['member_id']
        delivery = resident.harness.query(self.paths, int(self.port), 'attention')
        self.assertEqual(delivery['dm_unread'], 1)
        with self.assertRaisesRegex(ValueError, 'owner mismatch'):
            resident.harness.verify_owner(self.paths, f'{guild}:{sender}', int(self.port))

    def test_web_me_checks_the_delivery_without_disclosing_owner(self):
        with self.pi_web() as (web, calls):
            self.set_clock(paused=0, due=1)
            # The POST returns before the session starts. Keep the turn open until
            # the real CLI has checked its receipt, even with only subagents left.
            other = web.idle | {'runningSessionIds': ['manual']}
            web.turn = [other, web.idle, *web.turn, web.idle | {'awaitingInputSessionIds': ['test']}]
            web.after = (200, web.idle | {'subagentsActiveSessionIds': ['test']})
            client = self.paths.home / 'bin/yonder'
            tick_cmd = [sys.executable, '-I', '-B', settings.SKILL / 'scripts/run.py', '--member', self.paths.home, 'tick']

            def run(*args, entry=client):
                return subprocess.run([entry, *args], env=self.env, capture_output=True, timeout=10)

            guild = run('list', 'guilds').stdout.decode().split()[0]
            with subprocess.Popen(tick_cmd, env=self.env, stdout=subprocess.PIPE) as tick:
                try:
                    self.assertTrue(web.tracked.wait(10))
                    prompt, = [call[2]['message'] for call in calls if call[0] == '/api/agent/new']
                    self.assertNotIn(self.owner, prompt)
                    entry, action, option, receipt = shlex.split(prompt.split('失败即停止：')[1])
                    self.assertEqual((entry, action, option), (str(client), 'wake', '--delivery'))
                    self.assertEqual(self.status()['result'], 'running')
                    self.assertEqual(subprocess.check_output(tick_cmd, env=self.env, timeout=10), b'busy\n')
                    self.assertIn('主动使用', run('me', guild).stdout.decode())
                    wake = run('wake', '--delivery', receipt)
                    self.assertEqual(wake.returncode, 0, wake.stderr)
                    self.assertIn('触发记录匹配', wake.stdout.decode())
                    check = run('wake', '--check', '--delivery', receipt)
                    self.assertEqual(check.returncode, 0, check.stderr)
                    self.assertEqual(check.stdout.decode().strip(), '投递核验通过 · 触发记录匹配。')
                    self.assertNotEqual(run('wake', '--check', '--delivery', 'stale').returncode, 0)
                    self.assertNotEqual(run('wake', '--delivery', 'stale').returncode, 0)
                    matched = run('me', guild, '--delivery', receipt)
                    self.assertEqual(matched.returncode, 0, matched.stderr)
                    self.assertIn(self.owner, matched.stdout.decode())
                    self.assertIn('身份匹配。', matched.stdout.decode())
                    self.install_entry(self.base / 'A')
                    for code, entry in [('stale', client), (receipt, self.base / 'A/bin/yonder')]:
                        reply = run('me', guild, '--delivery', code, entry=entry)
                        self.assertEqual(reply.returncode, 0, reply.stderr)
                        self.assertIn('投递未匹配', reply.stdout.decode())
                        self.assertFalse(reply.stderr)
                    web.after = (200, other)
                    self.assertEqual(tick.communicate(timeout=5)[0], b'ok\n')
                finally:
                    if tick.poll() is None:
                        tick.terminate()
            self.assertEqual(tick.returncode, 0)
            self.assertFalse((self.home / 'wake-after').exists())
            self.assertIn('投递未匹配', run('me', guild, '--delivery', receipt).stdout.decode())
            self.assertEqual(self.status()['used'], 1)

    def test_web_uncertainty_never_redelivers_to_cli(self):
        with self.pi_web() as (web, calls), patch.dict(os.environ, self.env, clear=True):
            self.config.write_text(self.config.read_text().replace('timeout = 0', 'timeout = 5'))
            accepted = dict(web.acceptance, accepted=True)
            for reply, after, expected in [
                ({'success': True}, (200, web.idle), 'failed'),
                (accepted, None, 'failed'),
                (accepted, (200, {'runningSessionIds': []}), 'failed'),
                ({'accepted': False}, None, 'failed'),
            ]:
                with self.subTest(reply=reply, after=after):
                    calls.clear()
                    web.received.clear()
                    web.acceptance, web.after = reply, after
                    self.set_clock(paused=0, due=1, started=0)
                    result = resident.tick(self.paths, self.clock, settings.config(self.home), lambda: False)
                    self.assertEqual(result, expected)
                    self.assertEqual(sum(c[0] == '/api/agent/new' for c in calls), 1)
                    self.assertFalse((self.work / 'calls').exists())
                    self.assertFalse((self.home / 'wake-after').exists())

    def test_web_timeout_and_pause_revoke_delivery(self):
        with self.pi_web() as (web, calls), patch.dict(os.environ, self.env, clear=True):
            self.config.write_text(self.config.read_text().replace('timeout = 0', 'timeout = 1'))
            web.turn = []  # No sign of this session: don't guess that it finished.
            self.set_clock(paused=0, due=1)
            self.assertEqual(resident.tick(self.paths, self.clock, settings.config(self.home), lambda: False), 'timeout')
            self.assertTrue(web.tracked.is_set())
            self.assertFalse((self.home / 'wake-after').exists())

            web.received.clear()
            web.tracked.clear()
            web.after = (200, web.idle | {'runningSessionIds': ['test']})
            self.set_clock(due=1, started=0)
            self.config.write_text(self.config.read_text().replace('timeout = 1', 'timeout = 10'))

            def pause_active_turn():
                if web.tracked.is_set() and not self.status()['paused']:
                    with patch.object(resident, 'signal'):
                        self.assertEqual(resident.run(['--member', str(self.paths.home), 'pause']), 0)
                return False

            self.assertEqual(resident.tick(self.paths, self.clock, settings.config(self.home), pause_active_turn), 'stopped')
            self.assertEqual(self.status()['result'], 'stopped')
            self.assertFalse((self.home / 'wake-after').exists())
            self.assertFalse((self.work / 'calls').exists())

    def test_speech_follows_dm_to_only_the_woken_session(self):
        with self.pi_web() as (web, calls):
            peer = self.owner.split(':')[1]
            room = self.cli('A', 'dm', peer, body=b'hello')['room_id']
            self.cli('pi-web user', 'unread', room)
            self.config.write_text(self.config.read_text() + f'\nwake_events = ["room:{room}:message"]\n')
            self.set_clock(paused=0, due=int(time.time()) + 3600)
            self.subscribe()
            self.cli('A', 'send', room, body=b'wake')
            web.sessions = [dict(id=s, cwd=str(self.work)) for s in ('other', 'test')]
            web.after = (200, web.idle | dict(runningSessionIds=['other', 'test']))
            results = []

            def say():
                try:
                    if not web.tracked.wait(3):
                        return
                    for _ in range(12):
                        reply = self.cli('A', 'say', '--peer', peer, body=b'are you there?')
                        if reply['outcome'] != 'faded':
                            results.append(reply['outcome'])
                            break
                        time.sleep(.15)
                    results.append(self.cli('A', 'say', '--room', room, body=b'again')['outcome'])
                finally:
                    web.after = (200, web.idle)

            sender = threading.Thread(target=say)
            sender.start()
            self.listen_once('ok')
            sender.join(5)
            self.assertEqual(results, ['steer', 'cooldown'])
            voice, = [c[2] for c in calls if c[0] == '/api/agent/test']
            self.assertEqual(voice['type'], 'steer')
            self.assertRegex(voice['message'], r'⟬R\d+⟭.*⟬U\d+⟭')
            self.assertIn('are you there?', voice['message'])
            self.assertEqual(self.status()['used'], 1)
            self.assertFalse(any(c[0] == '/api/agent/other' for c in calls))

    def test_withdraw_during_web_probe(self):
        with self.pi_web() as (web, calls):
            peer = self.owner.split(':')[1]
            room = self.cli('A', 'dm', peer, body=b'hello')['room_id']
            self.cli('pi-web user', 'unread', room)
            self.config.write_text(self.config.read_text() + f'''
wake_events = ["room:{room}:message", "public:message"]
''')
            self.set_clock(paused=0, due=int(time.time()) + 3600)
            self.subscribe()
            probe = resident.delivery.Destination.probe

            def change_mind(*args):
                decision = probe(*args)
                self.cli('A', 'withdraw-message', mid)
                return decision

            with patch.object(resident.delivery.Destination, 'probe', change_mind):
                mid = self.cli('A', 'send', room, body=b'first secret')['message_id']
                self.listen_once('idle')
                self.assertEqual(self.status()['used'], 0)
                self.assertFalse(web.received.is_set())
                mid = self.cli('A', 'send', room, body=b'second secret')['message_id']
                self.cli('A', 'chat', body=b'open')
                self.listen_once('ok')
            prompt, = [call[2]['message'] for call in calls if call[0] == '/api/agent/new']
            self.assertNotIn('secret', prompt)
            self.assertNotIn(self.owner, prompt)
            self.assertIn(' wake --delivery ', prompt)
            self.assertNotIn('私信', prompt)
            self.assertNotIn('⟬M', prompt)
            self.assertNotIn('seq', prompt)


class InstalledResident(ResidentCLI):
    @contextmanager
    def install_skill(self):
        with tempfile.TemporaryDirectory(dir=self.root) as stage:
            for source in (settings.SKILL, settings.yonder()):
                skill = Path(stage) / source.name
                shutil.copytree(source, skill, ignore=shutil.ignore_patterns('__pycache__'))
                for path in [skill, *skill.rglob('*')]:
                    path.chmod(0o500 if path.is_dir() or path == skill / source.name else 0o400)
            try:
                yield Path(stage) / 'habitat'
            finally:
                for directory in Path(stage).rglob('*'):
                    if directory.is_dir():
                        directory.chmod(0o700)


    def test_shared_project_sessions_and_rotation(self):
        work = self.root / 'shared project'
        work.mkdir()
        for name in ('resident.toml', 'wake-after', 'member.key', 'resident.db', 'run.py', 'pi'):
            (work / name).write_text('300' if name == 'wake-after' else 'decoy')
        (work / 'pi').chmod(0o700)
        original = {p: p.read_bytes() for p in work.iterdir()}
        # Two dedicated pi-web instances reach the same project concurrently.
        both = threading.Barrier(2, timeout=8)

        def rendezvous(body):
            self.assertEqual(body['cwd'], str(work))
            both.wait()
        env = dict(os.environ, HOME=str(self.root), PATH=os.pathsep.join(['.', str(work), str(self.root), os.defpath]))
        self.cli('A', 'join', 'one', self.guild / 'root.invite')
        self.cli('A', 'invite', self.root / 'invite')
        self.cli('B', 'join', 'two', self.root / 'invite')

        self.enterContext(patch.object(resident, 'signal'))

        def run(who, *args):
            with patch.dict(os.environ, env, clear=True), chdir(work), redirect_stdout(StringIO()) as out:
                self.assertEqual(resident.run(['--member', str(self.root / who), *map(str, args)]), 0)
            return out.getvalue().strip()

        def status(who):
            return json.loads(run(who, 'status'))

        for who in 'AB':
            self.install_entry(self.root / who)
            me = self.cli(who, 'me')
            if who == 'A':
                credential = me['credential_id']
            owner = f"{me['guild_id']}:{me['member_id']}"
            self.assertEqual(run(who, 'identity'), f"node {me['node_id']}\nowner {owner}")
            run(who, 'init', '--workspace', work, '--owner', owner)
            self.enterContext(pi_web(self.root / who / 'resident', rendezvous))
            run(who, 'resume')

        children = [self.enterContext(subprocess.Popen(
            [sys.executable, '-I', '-B', settings.SKILL / 'scripts/run.py', '--member', self.root / who, 'tick'],
            cwd=work, env=env, stdout=subprocess.PIPE)) for who in 'AB']
        for child in children:
            self.assertEqual(child.communicate(timeout=12)[0], b'ok\n')
        a, b = status('A'), status('B')
        self.assertEqual((a['used'], b['used']), (1, 1))
        self.assertEqual({p: p.read_bytes() for p in work.iterdir()}, original)
        run('A', 'pause')
        self.assertEqual(status('B'), b)
        self.cli('A', 'rotate', '--credential-id', credential)
        run('A', 'resume')
        self.assertEqual(status('A'), a)
        self.assertEqual(run('A', 'probe'), 'false')
        # A valid but different online identity must not spend A's remaining budget.
        cfg = self.root / 'A/resident/resident.toml'
        cfg.write_text(cfg.read_text().replace(settings.config(cfg.parent)['owner'], owner))
        db = sqlite3.connect(cfg.parent / 'resident.db')
        self.addCleanup(db.close)
        with db:
            db.execute('UPDATE clock SET started=0, due=0')
        run('A', 'check')  # Local validation is not authentication.
        for action in ('probe', 'tick'):
            with self.assertRaisesRegex(ValueError, 'owner mismatch'):
                run('A', action)
        self.assertEqual(status('A')['used'], 1)
        self.assertEqual(status('B'), b)

    def test_fresh_process_reopens_synthetic_letter(self):
        home = self.root / 'traveler/resident'
        work = self.root / 'project'
        skill = self.enterContext(self.install_skill())
        env = dict(HOME=str(self.root))
        client = [sys.executable, '-I', '-B', skill / 'scripts/run.py', '--member', home.parent]

        # Installing a project-local lookalike must not redirect the bundled attention check.
        decoy = work / '.agents/skills/yonder/scripts'
        decoy.mkdir(parents=True)
        (decoy / 'run.py').write_text('raise SystemExit(1)')
        self.cli('A', 'join', 'publisher', self.guild / 'root.invite')
        self.cli('A', 'invite', self.root / 'invite')
        who = 'traveler'
        me = self.cli(who, 'join', who, self.root / 'invite')
        self.assertFalse(home.exists())
        owner = f"{me['guild_id']}:{me['member_id']}"
        subprocess.check_call([*client, 'init', '--owner', owner, '--workspace', work], env=env, timeout=10)
        subprocess.check_output([sys.executable, '-I', '-B', skill.parent / 'yonder/scripts/run.py',
                                 'install', '--member', home.parent], env=env, timeout=10)
        self.cli(who, 'memory-keygen', self.root / who / 'memory.key')
        with patch.dict(os.environ, env, clear=True):
            self.cli(who, 'remember', self.root / 'retry.sealed', '--kind', 'wake', body=b'synthetic')
        seen = []

        def read_own_letter(body):
            cmd = shlex.split(body['message'].split('失败即停止：')[1])
            self.assertEqual(cmd[0], str(home.parent / 'bin/yonder'))
            seen.append(subprocess.check_output(cmd, env=env, cwd=work, timeout=10).decode())

        _, calls = self.enterContext(pi_web(home, read_own_letter))
        config = home / 'resident.toml'
        config.write_text(config.read_text() + 'wake_check = "builtin"\nrepeat_after = 1800\n')
        # A future timer leaves only the unread DM eligible to wake the resident.
        db = sqlite3.connect(home / 'resident.db')
        self.addCleanup(db.close)
        self.assertEqual(db.execute('SELECT paused FROM clock').fetchone(), (1,))
        with db:
            db.execute('UPDATE clock SET paused=0, due=?', (int(time.time()) + 3600,))
        issue = self.cli(who, 'post-issue', 'Test', body=b'Test')['issue_id']
        self.cli('A', 'comment-issue', issue, body=b'public note')
        self.assertFalse(policy.wake_reasons(self.cli(who, 'attention')))
        first = self.cli('A', 'dm', me['member_id'], '--retry', 'hello', body=b'private message')
        summary = self.cli(who, 'attention')
        event = summary.pop('dm_state')
        self.assertEqual(event, self.cli(who, 'lobby')['chat']['dm_state'])
        with self.assertRaisesRegex(ValueError, 'DM digest'):
            policy.wake_reasons(summary)
        output = subprocess.check_output([*client, 'probe'], cwd=self.root, env=env, timeout=15)
        self.assertEqual(json.loads(output), {'wake': True, 'reasons': {'dm:' + event: '未读私信 1'}})
        output = subprocess.check_output([*client, 'tick'], cwd=self.root, env=env, timeout=15)
        self.assertEqual(output.strip(), b'ok')
        letter, = seen
        self.assertIn('synthetic', letter)
        self.assertNotIn('private message', letter)
        self.assertNotIn('public note', letter)
        prompt, = [c[2]['message'] for c in calls if c[0] == '/api/agent/new']
        self.assertIn('脚本唤醒', prompt)
        self.assertIn('未读私信 1', prompt)
        self.assertNotIn(str(skill), prompt)
        for private in ('synthetic', 'private message', 'dm:', owner):
            self.assertNotIn(private, prompt)
        self.assertEqual(self.cli(who, 'inbox')['total_unread'], 1)
        self.assertEqual(db.execute('SELECT used FROM clock').fetchone(), (1,))

        # Verify suppression against the real tick's saved reminders, without starting more sessions.
        def pending(delay):
            reasons = policy.wake_reasons(self.cli(who, 'attention'))
            return resident.clock.pending_reasons(db, reasons, delay, int(time.time()))[0]

        self.cli(who, 'rotate', '--credential-id', self.cli(who, 'me')['credential_id'])
        self.assertEqual(pending(1800), '')
        self.assertEqual(pending(0), '未读私信 1')
        self.cli(who, 'read-chat', first['room_id'], first['message_id'], '--retry', 'read')
        self.cli('A', 'dm', me['member_id'], '--retry', 'replacement', body=b'replacement')
        self.assertEqual(pending(1800), '未读私信 1')
        self.assertFalse(list(skill.rglob('__pycache__')))
        self.assertFalse((self.root / '.config').exists())
