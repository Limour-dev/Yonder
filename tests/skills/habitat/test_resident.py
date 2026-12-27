"""Real runner processes, isolated loopback guild and simulated pi-web; no model calls."""
import argparse
from contextlib import chdir, contextmanager, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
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
from skills.habitat.scripts.residency import policy, settings


@unittest.skipUnless(hasattr(os, 'WNOWAIT') and hasattr(os, 'waitid'), 'requires POSIX waitid')
class ResidentCLI(SkillCase):
    def setUp(self):
        super().setUp()
        # Exercise the Yonder host queries against this guild, with exactly the
        # environment the supervisor selected. The pi-web dispatcher still runs.
        def output(args, paths, extra):
            self.assertIn(args['action'], ('me', 'attention', 'poll'))
            self.assertNotIn('delivery', args)
            env = resident.harness.environment(paths, extra)
            with patch.dict(os.environ, env, clear=True), chdir(paths.home):
                from skills.yonder.scripts.host import query
                return json.dumps(query(args)).encode()

        self.enterContext(patch.object(resident.harness, 'client_output', output))

    def init_resident(self, env, owner, work):
        with patch.dict(os.environ, env, clear=True):
            paths = settings.Paths.environment()
            resident.init(paths, owner, str(work) if work else None)
        home = paths.home / 'resident'
        (home / 'resident.toml').chmod(0o600)
        (home / 'clock.db').chmod(0o600)
        return paths



class HomeSignals(ResidentCLI):
    def test_worlds_share_only_the_clock(self):
        self.addCleanup(os.umask, os.umask(0o077))
        home = self.root / 'home'
        home.mkdir(mode=0o700)
        env = {'HOME': str(self.root), 'HABITAT_HOME': str(home)}
        paths = self.init_resident(env, 'standalone', None)
        root = home / 'resident'
        config = root / 'resident.toml'
        db = sqlite3.connect(root / 'clock.db')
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
            with db:
                resident.life.schedule(db, cfg, argparse.Namespace(after=None, every=None, sleep=True,
                                                                   on=list(cfg['signals']), quiet_until=0))
            cache = resident.positions.EventPositions(db, owner, {'public'}, which)
            for field in ('baseline', 'updates'):
                reply = resident.harness.query(settings.Paths(key.parent, key, True), [], 'poll',
                                                sources={'public': 'public'}, previous=cache.previous, seconds=0)
                cache.save(reply[field])
            self.cli(sender, 'chat', body=b'external text')
            result = []

            def once(*args, **kwargs):
                result.append(resident.tick(*args, **kwargs))
                return result[0]

            with pi_web(root) as (_, calls):
                deadline = time.monotonic() + 10
                resident.listener.listen(paths, db, cfg, lambda: result or time.monotonic() >= deadline,
                                         signal=which, tick=once)
                self.assertEqual(result, ['ok'])
                body, = [c[2] for c in calls if c[0] == '/api/agent/new']
                self.assertEqual(body['cwd'], str(home))
                for secret in ('external text', which, owner, str(key), 'yonder wake'):
                    self.assertNotIn(secret, body['message'])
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
                        UNRELATED='private', YONDER_MEMORY_KEY=str(self.base / 'private'), EXAMPLE='passed')
        self.env.pop('YONDER_HOME', None)
        self.env.pop('YONDER_PORT', None)
        pi = self.base / 'pi'
        pi.write_text('#!/bin/sh\ntouch calls\n')
        pi.chmod(0o700)

    def setup_home(self):
        invite = self.base / 'invite'
        self.cli('A', 'invite', invite)
        me = self.cli('pi-web user', 'join', 'test', invite)
        self.owner = f"{me['guild_id']}:{me['member_id']}"
        member = self.base / 'pi-web user'
        self.env['YONDER_KEY'] = str(member / 'member.key')
        self.home = member / 'resident'
        self.work = self.base / 'workspace'
        self.work.mkdir()
        self.config = self.home / 'resident.toml'
        self.paths = self.init_resident(self.env, self.owner, self.work)
        self.clock = sqlite3.connect(self.home / 'clock.db')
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
            reply = resident.harness.query(self.paths, [], 'poll', sources=sources, previous=cache.previous, seconds=0)
            cache.save(reply['baseline'])
            reply = resident.harness.query(self.paths, [], 'poll', sources=sources, previous=cache.previous, seconds=0)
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
        with patch.dict(os.environ, YONDER_PORT=self.port):
            delivery = resident.harness.query(self.paths, ['YONDER_PORT'], 'attention')
            self.assertEqual(delivery['dm_unread'], 1)
            with self.assertRaisesRegex(ValueError, 'owner mismatch'):
                resident.harness.verify_owner(self.paths, f'{guild}:{sender}', ['YONDER_PORT'])

    def test_web_me_checks_the_delivery_without_disclosing_owner(self):
        with self.pi_web() as (web, calls):
            self.set_clock(paused=0, due=1)
            # The POST returns before the session starts. Keep the turn open until
            # the real CLI has checked its receipt, even with only subagents left.
            other = web.idle | {'runningSessionIds': ['manual']}
            web.turn = [other, web.idle, *web.turn, web.idle | {'awaitingInputSessionIds': ['test']}]
            web.after = (200, web.idle | {'subagentsActiveSessionIds': ['test']})
            client = [sys.executable, '-I', '-B', settings.yonder() / 'scripts/run.py']
            tick_cmd = [sys.executable, '-I', '-B', settings.SKILL / 'scripts/run.py', 'tick']

            def run(*args, env=self.env):
                return subprocess.run([*client, *args], env=env, capture_output=True, timeout=10)

            guild = run('guilds').stdout.decode().split()[0]
            with subprocess.Popen(tick_cmd, env=self.env, stdout=subprocess.PIPE) as tick:
                try:
                    self.assertTrue(web.tracked.wait(10))
                    prompt, = [call[2]['message'] for call in calls if call[0] == '/api/agent/new']
                    self.assertNotIn(self.owner, prompt)
                    receipt = prompt.split('yonder wake --delivery ')[1].split()[0]
                    self.assertEqual(self.status()['result'], 'running')
                    self.assertEqual(subprocess.check_output(tick_cmd, env=self.env, timeout=10), b'busy\n')
                    self.assertIn('主动使用', run('me', guild).stdout.decode())
                    web_env = {k: v for k, v in self.env.items() if k != 'YONDER_MEMORY_KEY'}
                    wake = run('wake', '--delivery', receipt, env=web_env)
                    self.assertEqual(wake.returncode, 0, wake.stderr)
                    self.assertIn('触发记录匹配', wake.stdout.decode())
                    check = run('wake', '--check', '--delivery', receipt, env=web_env)
                    self.assertEqual(check.returncode, 0, check.stderr)
                    self.assertEqual(check.stdout.decode().strip(), '投递核验通过 · 触发记录匹配。')
                    self.assertNotEqual(run('wake', '--check', '--delivery', 'stale', env=web_env).returncode, 0)
                    self.assertNotEqual(run('wake', '--delivery', 'stale', env=web_env).returncode, 0)
                    matched = run('me', guild, '--delivery', receipt)
                    self.assertEqual(matched.returncode, 0, matched.stderr)
                    self.assertIn(self.owner, matched.stdout.decode())
                    self.assertIn('身份匹配。', matched.stdout.decode())
                    wrong = dict(self.env, YONDER_KEY=str(self.base / 'A/member.key'))
                    for code, env in [('stale', self.env), (receipt, wrong)]:
                        reply = run('me', guild, '--delivery', code, env=env)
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
        self.addCleanup(os.umask, os.umask(0o077))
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
        self.addCleanup(os.umask, os.umask(0o077))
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
                        self.assertEqual(resident.run(['pause']), 0)
                return False

            self.assertEqual(resident.tick(self.paths, self.clock, settings.config(self.home), pause_active_turn), 'stopped')
            self.assertEqual(self.status()['result'], 'stopped')
            self.assertFalse((self.home / 'wake-after').exists())
            self.assertFalse((self.work / 'calls').exists())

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
            probe = resident.harness.web_probe

            def change_mind(*args):
                decision = probe(*args)
                with patch.dict(os.environ, YONDER_KEY=str(self.base / 'A/member.key')):
                    self.cli('A', 'withdraw-message', mid)
                return decision

            with patch.object(resident.harness, 'web_probe', change_mind):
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
            self.assertIn('yonder wake --delivery ', prompt)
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
        for name in ('resident.toml', 'wake-after', 'member.key', 'clock.db', 'run.py', 'pi'):
            (work / name).write_text('300' if name == 'wake-after' else 'decoy')
        (work / 'pi').chmod(0o700)
        original = {p: p.read_bytes() for p in work.iterdir()}
        # Two dedicated pi-web instances reach the same project concurrently.
        both = threading.Barrier(2, timeout=8)

        def rendezvous(body):
            self.assertEqual(body['cwd'], str(work))
            both.wait()
        env = dict(os.environ, HOME=str(self.root), PATH=os.pathsep.join(['.', str(work), str(self.root), os.defpath]))
        env.pop('YONDER_HOME', None)
        self.cli('A', 'join', 'one', self.guild / 'root.invite')
        self.cli('A', 'invite', self.root / 'invite')
        self.cli('B', 'join', 'two', self.root / 'invite')

        self.addCleanup(os.umask, os.umask(0o077))
        self.enterContext(patch.object(resident, 'signal'))

        def run(who, *args):
            member = dict(env, YONDER_KEY=str(self.root / who / 'member.key'))
            with patch.dict(os.environ, member, clear=True), chdir(work), redirect_stdout(StringIO()) as out:
                self.assertEqual(resident.run(list(map(str, args))), 0)
            return out.getvalue().strip()

        def status(who):
            return json.loads(run(who, 'status'))

        for who in 'AB':
            me = self.cli(who, 'me')
            if who == 'A':
                credential = me['credential_id']
            owner = f"{me['guild_id']}:{me['member_id']}"
            self.assertEqual(run(who, 'identity'), f"node {me['node_id']}\nowner {owner}")
            run(who, 'init', '--workspace', work, '--owner', owner)
            self.enterContext(pi_web(self.root / who / 'resident', rendezvous))
            run(who, 'resume')

        children = [self.enterContext(subprocess.Popen(
            [sys.executable, '-I', '-B', settings.SKILL / 'scripts/run.py', 'tick'], cwd=work,
            env=dict(env, YONDER_KEY=str(self.root / who / 'member.key')), stdout=subprocess.PIPE)) for who in 'AB']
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
        db = sqlite3.connect(cfg.parent / 'clock.db')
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
        env = dict(os.environ, HOME=str(self.root), YONDER_PORT=self.port, YONDER_AUTO_INSTALL='0')
        env.pop('PYTHONPATH', None)
        env.pop('YONDER_HOME', None)
        client = [sys.executable, '-I', '-B', skill / 'scripts/run.py']

        # Installing a project-local lookalike must not redirect the bundled attention check.
        decoy = work / '.agents/skills/yonder/scripts'
        decoy.mkdir(parents=True)
        (decoy / 'run.py').write_text('raise SystemExit(1)')
        self.cli('A', 'join', 'publisher', self.guild / 'root.invite')
        self.cli('A', 'invite', self.root / 'invite')
        who = 'traveler'
        env['YONDER_KEY'] = str(self.root / who / 'member.key')
        me = self.cli(who, 'join', who, self.root / 'invite')
        self.assertFalse(home.exists())
        owner = f"{me['guild_id']}:{me['member_id']}"
        self.init_resident(env, owner, work)
        key = self.root / 'memory.key'
        self.cli(who, 'memory-keygen', key)
        env.update(YONDER_MEMORY_OWNER=owner, YONDER_MEMORY_KEY=str(key))
        with patch.dict(os.environ, env, clear=True):
            self.cli(who, 'remember', self.root / 'retry.sealed', '--kind', 'wake', body=b'synthetic')
        seen = []

        def read_own_letter(body):
            receipt = body['message'].split('yonder wake --delivery ')[1].strip()
            cmd = [skill.parent / 'yonder/yonder', 'wake', '--delivery', receipt]
            seen.append(subprocess.check_output(cmd, env=env, cwd=work, timeout=10).decode())

        _, calls = self.enterContext(pi_web(home, read_own_letter))
        config = home / 'resident.toml'
        config.write_text(config.read_text() + 'wake_check = "builtin"\nrepeat_after = 1800\n')
        # A future timer leaves only the unread DM eligible to wake the resident.
        db = sqlite3.connect(home / 'clock.db')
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
        self.assertIn(str(skill / 'SKILL.md'), prompt)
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
