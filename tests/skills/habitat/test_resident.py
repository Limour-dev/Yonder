"""Real runner processes, isolated loopback guild and simulated pi-web; no model calls."""
import argparse
from contextlib import chdir, contextmanager, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import re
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
from skills.habitat.scripts.residency import perception, settings, turns


@unittest.skipUnless(hasattr(os, 'WNOWAIT') and hasattr(os, 'waitid'), 'requires POSIX waitid')
class ResidentCLI(SkillCase):
    def setUp(self):
        super().setUp()
        self.addCleanup(os.umask, os.umask(0o077))  # Same private files as resident.run().
        # Exercise the host protocol in-process; the delivery worker still runs.
        def output(args, member):
            from skills.yonder.scripts.host import query
            self.assertIn(args['action'], ('me', 'poll'))
            return json.dumps(query(args, member)).encode()

        self.enterContext(patch.object(resident.harness, 'client_output', output))

    def init_resident(self, home):
        paths = settings.Paths(home)
        resident.init(paths)
        return paths

    def start_signal(self, db, cfg, which):
        with db:
            resident.life.schedule(db, cfg, argparse.Namespace(reset=False, knocks=None, once=[], watches={}, after=None, every=None, sleep=True,
                                                              on=list(cfg['signals']), off=[], quiet_until=None))
        grant = cfg['signals'][which]
        sources = settings.subscriptions(grant['events'])
        cache = resident.positions.EventPositions(db, grant['owner'], sources, which)
        member = Path(grant['key']).parent
        for field in ('baseline', 'updates'):
            reply = resident.harness.query(member, 'poll', sources=sources, previous=cache.previous, seconds=0)
            cache.save(reply[field])


class HomeSignals(ResidentCLI):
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
        paths = self.init_resident(home)
        with redirect_stdout(StringIO()):
            install([str(home)])
        tool = home / 'bin/yonder'

        def read(*args, body=b''):
            return subprocess.check_output([tool, *args], input=body, timeout=10).decode()

        self.cli('A', 'join', 'Reed', self.guild / 'root.invite')
        self.cli('A', 'claim-ubi', '--amount', '1000')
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
        self.start_signal(db, cfg, 'bell')
        sent = self.cli('A', 'send', room, body=f'When is {question}?'.encode())
        self.cli('A', 'send', '--space', space, '--version', '2', body=b'Field notes')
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
        audience = re.search(r'⟬R\d+⟭', letter)[0]
        self.assertEqual(self.cli(member, 'inbox')['total_unread'], 1)
        read('send', audience, body=f'{issue} at dawn'.encode())
        answer, = self.cli('A', '--brief', 'unread', room)['items']
        self.assertEqual(answer['body'], f'{question} at dawn')

    def test_worlds_share_clock_and_attention_not_content(self):
        home = self.root / 'home'
        home.mkdir(mode=0o700)
        paths = self.init_resident(home)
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
            self.cli(sender, 'claim-ubi', '--amount', '1000')
            self.cli(sender, 'invite', self.root / which)
            me = self.cli(which + '-member', 'join', 'reader', self.root / which)
            owner = f"{me['guild_id']}:{me['member_id']}"
            key = self.root / (which + '-member') / 'member.key'
            with config.open('a') as f:
                f.write(f'\n[signals.{which}]\nkey="{key}"\nowner="{owner}"\nevents=["public:message"]\n')
            cfg = settings.config(root)
            self.start_signal(db, cfg, which)
            with patch.object(perception.time, 'time', return_value=100 if which == 'west' else 110):
                refusal = perception.reserve(root, dict(cfg, interruption_limit=1))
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
        self.cli('A', 'claim-ubi', '--amount', '1000')
        self.env = dict(os.environ, PATH=str(self.base) + os.pathsep + os.defpath,
                        UNRELATED='private', EXAMPLE='passed')
        pi = self.base / 'pi'
        pi.write_text('#!/bin/sh\ntouch calls\n')
        pi.chmod(0o700)

    def setup_home(self):
        invite = self.base / 'invite'
        self.cli('A', 'invite', invite)
        from skills.yonder.scripts.entry import install
        home = self.base / 'house'
        home.mkdir(mode=0o700)
        with redirect_stdout(StringIO()):
            install([str(home)])
        subprocess.check_call([home / 'bin/yonder', '--port', self.port, 'join', 'test', invite, '--as', 'sea'],
                              stdout=subprocess.DEVNULL, timeout=10)
        self.member = home / 'yonder/guilds/sea'
        me = self.cli(self.member, 'me')
        self.owner = f"{me['guild_id']}:{me['member_id']}"
        self.home = home / 'resident'
        self.work = self.base / 'workspace'
        self.work.mkdir()
        self.config = self.home / 'resident.toml'
        self.paths = self.init_resident(home)
        with self.config.open('a') as cfg:
            cfg.write(f'workspace = {json.dumps(str(self.work))}\n')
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
                                     lambda: bool(result) or time.monotonic() > deadline, signal='bell', tick=tick)
        self.assertEqual(result, [expected])

    def set_clock(self, **values):
        with self.clock:
            fields = ', '.join(f'{name}=?' for name in values)
            self.clock.execute('UPDATE clock SET ' + fields, tuple(values.values()))

    def pi_web(self):
        self.setup_home()
        return pi_web(self.home)

    def subscribe(self, *events):
        with self.config.open('a') as f:
            f.write(f'\n[signals.bell]\nkey="{self.member / "member.key"}"\nowner="{self.owner}"\n'
                    f'events={json.dumps(events)}\n')
        self.start_signal(self.clock, settings.config(self.home), 'bell')

    def positions(self):
        raw, = self.clock.execute('SELECT positions FROM listener').fetchone()
        return {k: json.loads(v)['cursor'] for k, v in json.loads(raw)['bell'].items()}


class MailDelivery(ResidentCase):
    def test_signal_checks_recipient_before_delivery(self):
        self.setup_home()
        guild, _ = self.owner.split(':')
        sender = self.cli('A', 'me')['member_id']
        self.subscribe('public:message')
        self.set_clock(paused=0)
        self.config.write_text(self.config.read_text().replace(self.owner, f'{guild}:{sender}'))
        cfg = settings.config(self.home)
        with self.clock:
            resident.life.put(self.clock, 'plan', {'on': cfg['signals']})
        with self.assertRaisesRegex(ValueError, 'owner mismatch'):
            self.listen_once('idle')
        self.assertEqual(self.status()['used'], 0)

    def test_web_holds_clock_until_subagents_finish(self):
        with self.pi_web() as (web, calls):
            self.set_clock(paused=0, due=1)
            # The POST returns before the session starts, and subagents can outlive the main turn.
            other = web.idle | {'runningSessionIds': ['manual']}
            web.turn = [other, web.idle, *web.turn, web.idle | {'awaitingInputSessionIds': ['test']}]
            web.after = (200, web.idle | {'subagentsActiveSessionIds': ['test']})
            tick_cmd = [sys.executable, '-I', '-B', settings.SKILL / 'scripts/run.py', '--home', self.paths.home, 'tick']
            with subprocess.Popen(tick_cmd, env=self.env, stdout=subprocess.PIPE) as tick:
                try:
                    self.assertTrue(web.tracked.wait(10))
                    prompt, = [call[2]['message'] for call in calls if call[0] == '/api/agent/new']
                    self.assertNotIn(self.owner, prompt)
                    self.assertIn(str(self.paths.home), prompt)
                    self.assertEqual(self.status()['result'], 'running')
                    self.assertEqual(subprocess.check_output(tick_cmd, env=self.env, timeout=10), b'busy\n')
                    web.after = (200, other)
                    self.assertEqual(tick.communicate(timeout=5)[0], b'ok\n')
                finally:
                    if tick.poll() is None:
                        tick.terminate()
            self.assertEqual(tick.returncode, 0)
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

    def test_web_timeout_and_pause_revoke_delivery(self):
        with self.pi_web() as (web, calls), patch.dict(os.environ, self.env, clear=True):
            self.config.write_text(self.config.read_text().replace('timeout = 0', 'timeout = 1'))
            web.turn = []  # No sign of this session: don't guess that it finished.
            self.set_clock(paused=0, due=1)
            self.assertEqual(resident.tick(self.paths, self.clock, settings.config(self.home), lambda: False), 'timeout')
            self.assertTrue(web.tracked.is_set())

            web.received.clear()
            web.tracked.clear()
            web.after = (200, web.idle | {'runningSessionIds': ['test']})
            self.set_clock(due=1, started=0)
            self.config.write_text(self.config.read_text().replace('timeout = 1', 'timeout = 10'))

            def pause_active_turn():
                if web.tracked.is_set() and not self.status()['paused']:
                    with patch.object(resident, 'signal'):
                        self.assertEqual(resident.run(['--home', str(self.paths.home), 'pause']), 0)
                return False

            self.assertEqual(resident.tick(self.paths, self.clock, settings.config(self.home), pause_active_turn), 'stopped')
            self.assertEqual(self.status()['result'], 'stopped')
            self.assertFalse((self.work / 'calls').exists())

    def test_live_route_is_scoped_to_instance_turn_and_guild(self):
        from skills.yonder.scripts.client import turns as client
        self.setup_home()
        sid = 'local-backend-id'
        target = resident.delivery.select(self.home).target
        with patch.dict(os.environ, PI_SESSION_ID=sid):
            with turns.active(self.home, 'pi-web', target, sid) as turn:
                route = client.current(self.member)
                self.assertEqual(route, client.route(turn, 'sea'))
                self.assertNotEqual(route, client.current(self.member.with_name('hill')))
                with self.assertRaises(BlockingIOError), turns.active(self.home, 'pi-web', target, sid):
                    self.fail('duplicate listener')
                self.assertEqual(turns.current(self.home), turn)
            # Neither leftover local state nor another instance with the same
            # backend session name can claim a reply.
            path = turns.marker(self.home, 'pi-web', target, sid)
            path.write_text(turn)
            with turns.active(self.home, 'pi-web', 'different', sid):
                self.assertIsNone(client.current(self.member))
            with turns.active(self.home, 'pi-web', target, sid):
                self.assertNotEqual(route, client.current(self.member))

    def test_timer_hears_unsubscribed_dm_only_during_turn(self):
        with self.pi_web() as (web, calls):
            peer = self.owner.split(':')[1]
            room = self.cli('A', 'dm', peer, body=b'hello')['room_id']
            web.sessions = [dict(id='test', cwd=str(self.work))]
            web.after = (200, web.idle | dict(runningSessionIds=['test']))
            self.set_clock(paused=0, due=1)
            outcomes = []

            def speak():
                try:
                    if web.tracked.wait(4):
                        for _ in range(10):
                            result = self.cli('A', 'say', '--room', room, body=b'working?')
                            if result['outcome'] != 'faded':
                                outcomes.append(result['outcome'])
                                break
                            time.sleep(.1)
                finally:
                    web.after = (200, web.idle)

            sender = threading.Thread(target=speak)
            sender.start()
            cfg = settings.config(self.home)
            self.assertFalse(cfg['signals'])
            self.assertEqual(resident.tick(self.paths, self.clock, cfg, lambda: False), 'ok')
            sender.join(5)
            self.assertEqual(outcomes, ['steer'])
            self.assertEqual(self.status()['used'], 1)
            self.assertEqual([c[2]['type'] for c in calls if c[0] == '/api/agent/test'], ['steer'])
            self.assertFalse(list(self.home.glob('listening-*')))

    def test_article_encounter_is_not_a_private_message_or_a_visit_by_lookup(self):
        article = self.cli('A', 'publish-article', 'Swallows', body=b'Upstream\n\nDownstream')['article_id']
        self.setup_home()
        tool = self.paths.home / 'bin/yonder'
        env = dict(os.environ, PI_SESSION_ID='test')

        def run(*args):
            return subprocess.check_output([tool, *args], env=env, timeout=10).decode()

        guild = run('list', 'guilds').split()[0]
        doc = re.search(r'⟬D\d+⟭', run('list', 'articles', guild, '--keyword', 'Swallows'))[0]
        paragraph = doc[:-1] + ':2⟭'
        with pi_web(self.home) as (web, calls):
            web.sessions = [dict(id='test', cwd=str(self.work))]
            web.turn = []
            web.after = (200, web.idle | dict(runningSessionIds=['test']))
            destination = resident.delivery.select(self.home)
            marker = turns.marker(self.home, destination.name, destination.target, 'test')
            try:
                self.assertEqual(destination.visit(self.work, 'hello')[0], 'accepted')
                deadline = time.monotonic() + 4
                while not marker.exists() and time.monotonic() < deadline:
                    time.sleep(.02)
                self.assertIn('presence ' + doc, run(paragraph, '?'))
                self.assertIn('没有看见', run('presence', doc))
                self.assertIn('Downstream', run(paragraph))
                self.assertIn('⟬Y', run('presence', doc))
                self.assertEqual(self.cli('A', 'say', '--article', article, body=b'Which bank?')['outcome'], 'spoken')
                deadline = time.monotonic() + 4
                while time.monotonic() < deadline:
                    voices = [c[2]['message'] for c in calls if len(c) == 3 and c[2].get('type') == 'steer']
                    if voices:
                        break
                    time.sleep(.02)
                voice, = voices
                self.assertIn(doc, voice)
                self.assertIn('其他在场者', voice)
                self.assertIn('Which bank?', voice)
            finally:
                web.after = (200, web.idle)
                deadline = time.monotonic() + 4
                while marker.exists() and time.monotonic() < deadline:
                    time.sleep(.02)

    def test_visit_reply_returns_to_sender_instead_of_newer_session(self):
        with self.pi_web() as (web, calls):
            tool = self.paths.home / 'bin/yonder'
            guild = subprocess.check_output([tool, 'list', 'guilds']).decode().split()[0]
            self.cli('A', 'dm', self.owner.split(':')[1], body=b'hello')
            inbox = subprocess.check_output([tool, 'list', 'chats', guild, '--unread']).decode()
            room = re.search(r'⟬R\d+⟭', inbox)[0]
            web.sessions = [dict(id=s, cwd=str(self.work)) for s in ('test', 'other')]
            web.turn = []
            web.after = (200, web.idle | dict(runningSessionIds=['test', 'other']))
            markers = []
            try:
                for sid in ('test', 'other'):
                    web.acceptance['sessionId'] = sid
                    state, _ = resident.delivery.select(self.home).visit(self.work, 'hello')
                    self.assertEqual(state, 'accepted')
                    destination = resident.delivery.select(self.home)
                    marker = turns.marker(self.home, destination.name, destination.target, sid)
                    markers.append(marker)
                    deadline = time.monotonic() + 4
                    while not marker.exists() and time.monotonic() < deadline:
                        time.sleep(.02)
                    self.assertTrue(marker.exists())
                env = dict(os.environ, PI_SESSION_ID='test')
                subprocess.check_output([tool, 'send', room], input=b'how is it?', env=env, timeout=10)
                subprocess.check_output([tool, guild], env=env, timeout=10)
                def presence(*args):
                    raw = subprocess.check_output([tool, 'presence', *args, '--format', 'json'], env=env, timeout=10)
                    return json.loads(raw)
                here, = presence(guild)['present']
                address = here['presence_id']
                self.assertRegex(address, r'⟬Y\d+⟭')
                self.assertIn(room, subprocess.check_output([tool, address], env=env, timeout=10).decode())
                self.assertTrue(presence(guild, '--hide')['hidden'])
                self.assertFalse(presence(room)['present'])
                self.assertFalse(presence(guild, '--show')['hidden'])
                self.assertEqual(presence(room)['present'][0]['presence_id'], address)
                web.acceptance['sessionId'] = 'test'
                peer = self.owner.split(':')[1]
                turn, = self.cli('A', 'presence', '--peer', peer)['present']
                result = self.cli('A', 'say', '--presence', turn['presence_id'], body=b'fine')
                self.assertEqual(result['outcome'], 'steer')
                self.assertEqual([c[0] for c in calls if len(c) == 3 and c[2].get('type') == 'steer'],
                                 ['/api/agent/test'])
            finally:
                web.after = (200, web.idle)
                deadline = time.monotonic() + 4
                while any(p.exists() for p in markers) and time.monotonic() < deadline:
                    time.sleep(.02)
            self.assertFalse(any(p.exists() for p in markers))
            self.assertFalse(presence(guild)['present'])

    def test_speech_follows_dm_to_only_the_woken_session(self):
        with self.pi_web() as (web, calls):
            peer = self.owner.split(':')[1]
            room = self.cli('A', 'dm', peer, body=b'hello')['room_id']
            self.cli(self.member, 'unread', room)
            self.set_clock(paused=0, due=int(time.time()) + 3600)
            self.subscribe(f'room:{room}:message')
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
                    time.sleep(1.05)  # Respect the host's shared interruption budget.
                    results.append(self.cli('A', 'say', '--room', room, body=b'again')['outcome'])
                finally:
                    web.after = (200, web.idle)

            sender = threading.Thread(target=say)
            sender.start()
            self.listen_once('ok')
            sender.join(5)
            self.assertEqual(results, ['steer', 'steer'])
            voice, again = [c[2] for c in calls if c[0] == '/api/agent/test']
            self.assertIn('again', again['message'])
            self.assertEqual(voice['type'], 'steer')
            self.assertRegex(voice['message'], r'⟬R\d+⟭.*⟬U\d+⟭')
            self.assertIn('are you there?', voice['message'])
            self.assertEqual(self.status()['used'], 1)
            self.assertFalse(any(c[0] == '/api/agent/other' for c in calls))

    def test_read_during_web_probe(self):
        with self.pi_web() as (web, calls):
            peer = self.owner.split(':')[1]
            room = self.cli('A', 'dm', peer, body=b'hello')['room_id']
            self.cli(self.member, 'unread', room)
            self.set_clock(paused=0, due=int(time.time()) + 3600)
            self.subscribe(f'room:{room}:message', 'public:message')
            probe = resident.delivery.Destination.probe

            def change_mind(*args):
                decision = probe(*args)
                self.cli(self.member, 'read-chat', room, mid)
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
            self.assertIn('⟬M', prompt)
            self.assertNotIn('私信', prompt)
            self.assertNotIn('seq', prompt)


class InstalledResident(ResidentCLI):
    @contextmanager
    def install_skill(self):
        with tempfile.TemporaryDirectory(dir=self.root) as stage:
            skill = Path(stage) / 'habitat'
            shutil.copytree(settings.SKILL, skill, ignore=shutil.ignore_patterns('__pycache__'))
            for path in [skill, *skill.rglob('*')]:
                path.chmod(0o500 if path.is_dir() or path == skill / 'habitat' else 0o400)
            try:
                yield skill
            finally:
                for directory in Path(stage).rglob('*'):
                    if directory.is_dir():
                        directory.chmod(0o700)


    def test_shared_project_sessions(self):
        work = self.root / 'shared project'
        work.mkdir()
        for name in ('resident.toml', 'member.key', 'resident.db', 'run.py', 'pi'):
            (work / name).write_text('decoy')
        (work / 'pi').chmod(0o700)
        original = {p: p.read_bytes() for p in work.iterdir()}
        # Two dedicated pi-web instances reach the same project concurrently.
        both = threading.Barrier(2, timeout=8)

        def rendezvous(body):
            self.assertEqual(body['cwd'], str(work))
            both.wait()
        env = dict(os.environ, HOME=str(self.root), PATH=os.pathsep.join(['.', str(work), str(self.root), os.defpath]))
        skill = self.enterContext(self.install_skill())

        self.enterContext(patch.object(resident, 'signal'))

        def run(who, *args):
            with patch.dict(os.environ, env, clear=True), chdir(work), redirect_stdout(StringIO()) as out:
                self.assertEqual(resident.run(['--home', str(self.root / who), *map(str, args)]), 0)
            return out.getvalue().strip()

        def status(who):
            return json.loads(run(who, 'status'))

        for who in 'AB':
            (self.root / who).mkdir(mode=0o700)
            run(who, 'init')
            with (self.root / who / 'resident/resident.toml').open('a') as cfg:
                cfg.write(f'workspace = {json.dumps(str(work))}\n')
            self.enterContext(pi_web(self.root / who / 'resident', rendezvous))
            run(who, 'resume')

        children = [self.enterContext(subprocess.Popen(
            [sys.executable, '-I', '-B', skill / 'scripts/run.py', '--home', self.root / who, 'tick'],
            cwd=work, env=env, stdout=subprocess.PIPE)) for who in 'AB']
        for child in children:
            self.assertEqual(child.communicate(timeout=12)[0], b'ok\n')
        a, b = status('A'), status('B')
        self.assertEqual((a['used'], b['used']), (1, 1))
        self.assertEqual({p: p.read_bytes() for p in work.iterdir()}, original)
        run('A', 'pause')
        self.assertEqual(status('B'), b)
        run('A', 'resume')
        self.assertEqual(status('A'), a)
        self.assertFalse(list(skill.rglob('__pycache__')))
        self.assertFalse((self.root / '.config').exists())
