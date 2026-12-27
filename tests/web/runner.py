"""Serial Node trial driver. Share imports and parsers, never the live guild."""
import asyncio
from contextlib import chdir
import json
import multiprocessing
import os
from pathlib import Path
from select import select
import signal
import sys
import time
import traceback
from unittest.mock import patch

from tests.client import cli_parser, routes
from tests.skills.yonder.command import SkillCase
from skills.yonder.scripts.guide import GuildParser
from yonder import limits, outages, server, store


class Trial(SkillCase):
    server = None
    listener = None

    def prepare(self):
        cli_parser(None)
        routes(False)
        cli_parser(GuildParser)

    def init(self, guild, *policy):
        self.server_command('init', guild, '--grant', '1000', *policy)
        return sys.executable

    def start(self, guild, port, *options):
        assert self.server is None
        self.listen_port = port
        self.control, child = multiprocessing.Pipe()
        periodic = server.GuildServer.scan_periodically

        async def scans(node, more):
            # Advance both samples of the server clock together. Acknowledge
            # only after the real deadline scan has completed.
            delay = 0
            store.time_ns = lambda: time.time_ns() + delay * 1_000_000
            outages.monotonic = lambda: time.monotonic() + delay / 1000
            # Automated clicks bypass human think time. Scale only the bucket clock.
            limits.monotonic = lambda: time.monotonic() * 100
            event = asyncio.Event()
            asyncio.get_running_loop().add_reader(child, event.set)

            async def advance():
                nonlocal delay
                while True:
                    await event.wait()
                    event.clear()
                    if child.poll():
                        delay += child.recv()
                        child.send((await node.scan()).processed)

            await asyncio.gather(advance(), periodic(node, more))

        with child, patch.object(server.GuildServer, 'scan_periodically', scans):
            self.fork_server(server.main, guild, *options)
        return f'http://127.0.0.1:{self.port}'

    def advance(self, ms):
        self.control.send(ms)
        self.assertTrue(self.control.poll(5), 'deadline scan timed out')
        return self.control.recv()

    def finish(self):
        self.stop()
        self.doCleanups()

    def stop(self):
        self.stop_listener()
        if self.server:
            super().stop()
            self.control.close()

    def cli(self, home, args, body):
        result = self.client_command('--port', self.port, '--home', home, *args, body=body.encode())
        if result.returncode:
            raise ValueError(result.stderr.decode())
        return json.loads(result.stdout)

    def skill(self, root, who, args, body):
        with patch.dict(os.environ, HOME=root, clear=True), chdir(root):
            result = self.skill_command('--home', f'{root}/{who}', *args, body=body.encode())
        if result.returncode:
            raise ValueError(result.stderr.decode())
        return result.stdout.decode()

    def stop_listener(self):
        if self.listener:
            self.listener.kill()
            self.listener.join(5)
            self.listener.close()
            self.listener = None
            self.output.close()

    def resident(self, root, action, *args):
        from skills.habitat.scripts import resident
        from tests.skills.habitat.web import pi_web
        from skills.yonder.scripts.client import wait_client

        if action == 'stop':
            return self.stop_listener()
        if action == 'expect':
            self.assertTrue(select([self.output], [], [], 10)[0], 'listener timed out')
            self.assertIn(args[0], self.output.readline())
            self.assertTrue(self.listener.is_alive())
            return

        def output(command, paths, port, *, client_home=None):
            from skills.yonder.scripts.host import query
            return json.dumps(query(command, client_home or paths.home, port)).encode()

        def on_prompt(body):
            guild = self.skill(root, 'B', ['list', 'guilds'], '').split()[0]
            review, = json.loads(self.skill(root, 'B', ['--full', 'list', 'promises', guild], ''))['items']
            with (Path(body['cwd']) / 'calls').open('a') as out:
                print(json.dumps([body['message'], review['promise_id']]), file=out)

        def listen(stream):
            # Return the initial positions immediately, then long-poll normally.
            poll = wait_client.WaitSession.poll

            def baseline(session, query, deadline, *, snapshot=False):
                wait_client.WaitSession.poll = poll
                return poll(session, query, time.monotonic(), snapshot=snapshot)

            wait_client.WaitSession.poll = baseline
            sys.stdout = stream
            with pi_web(Path(root) / 'B/resident', on_prompt):
                resident.main(['--member', f'{root}/B', 'listen'])

        env = dict(HOME=root, PATH=root)
        with (patch.dict(os.environ, env, clear=True), chdir(root),
              patch.object(resident.harness, 'client_output', output)):
            if action == 'listen':
                read, write = os.pipe()
                self.output = os.fdopen(read)
                with os.fdopen(write, 'w') as stream:
                    self.listener = multiprocessing.get_context('fork').Process(target=listen, args=(stream,))
                    self.listener.start()
                return
            mask = os.umask(0o077)
            handlers = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM)}
            try:
                if action == 'init':
                    from skills.yonder.scripts.entry import install
                    self.command(lambda: install(['--member', f'{root}/B']))
                result = self.command(lambda: resident.main(['--member', f'{root}/B', action, *args]))
                result.check_returncode()
                return result.stdout.decode()
            finally:
                os.umask(mask)
                for sig, handler in handlers.items():
                    signal.signal(sig, handler)


if __name__ == '__main__':
    trial = Trial()
    try:
        trial.prepare()
        for line in sys.stdin:
            try:
                action, *args = json.loads(line)
                reply = {'result': getattr(trial, action)(*args)}
            except Exception:
                reply = {'error': traceback.format_exc()}
            print(json.dumps(reply), flush=True)
    finally:
        trial.finish()
