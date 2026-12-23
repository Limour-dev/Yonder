"""Isolated loopback server, client homes and ephemeral port for each test."""

from collections import defaultdict
from dataclasses import asdict, dataclass
from functools import lru_cache
from http.client import HTTPConnection
from io import BytesIO, TextIOWrapper
import json
import multiprocessing
import os
from pathlib import Path
from select import select
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / 'skills/yonder/scripts'


class ClientCase(unittest.TestCase):
    def proof(self, who, action, data, key=''):
        from skills.yonder.scripts.client.identity import Member
        status, _, reply = self.http('/v1/challenge', headers={'Content-Type': 'application/json'}, data=b'{}')
        self.assertEqual(status, 200)
        member = Member.load(self.root / who / 'member.key')
        return member.authorize(json.loads(reply)['challenge'], action, data, key)

    def setUp(self):
        saved = os.environ.pop('YONDER_KEY', None)
        if saved is not None:
            self.addCleanup(os.environ.__setitem__, 'YONDER_KEY', saved)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.guild = self.root / 'guild'
        self.server = None
        self.addCleanup(self.stop)
        self.boot()

    def boot(self):
        self.server_command('init', self.guild, '--grant', '1000')
        self.start(self.guild)

    def server_command(self, *args):
        subprocess.run([sys.executable, '-m', 'yonder.server', *args], check=True, timeout=10)

    def inspect(self, directory, *options):
        return json.loads(subprocess.check_output(
            [sys.executable, '-m', 'yonder.server', 'inspect', directory, *options], timeout=10))

    def assert_serve_refused(self, directory, message, *options, code=1):
        refused = subprocess.run([sys.executable, '-m', 'yonder.server', 'serve', directory,
                                  '--port', '0', *options], capture_output=True, timeout=10)
        self.assertEqual(refused.returncode, code)
        self.assertFalse(refused.stdout)
        self.assertIn(message, refused.stderr)

    def assert_resume_required(self, directory, *options):
        self.assert_serve_refused(directory, b'--resume-timers', *options)

    def start(self, guild, *options):
        if '--resume-timers' in options and '--outage-start' not in options:
            # Legacy restart drills simulate an interruption beginning now. Tests
            # for actual elapsed downtime supply their own verified boundary.
            from yonder.common import iso_time
            from yonder.store import utc_now
            options += ('--outage-start', iso_time(utc_now()))
        self.serve(guild, *options)

    def serve(self, guild, *options):
        self.start_process('-m', 'yonder.server', 'serve', guild, *options)

    def start_process(self, *args):
        self.server = subprocess.Popen([sys.executable, *args, '--port', '0'],
                                       stdout=subprocess.PIPE, text=True)
        self.port = self.server.stdout.readline().strip().split(':')[-1]
        self.assertTrue(self.port.isdigit())

    def stop(self):
        if self.server is None:
            return
        if self.server.poll() is None:
            self.server.kill()
        self.server.communicate(timeout=10)
        self.server = None

    def cli(self, who, *args, body=b'', error=None):
        python = os.getenv('YONDER_TEST_PYTHON', sys.executable) if who == 'B' else sys.executable
        result = subprocess.run(
            [python, '-m', 'skills.yonder.scripts.client', '--port', self.port, '--home', self.root / who, *args],
            input=body, capture_output=True, timeout=20)
        return self.client_reply(result, error)

    def client_reply(self, result, error):
        self.assertEqual(result.returncode, int(error is not None), result.stderr)
        if error:
            self.assertEqual(json.loads(result.stderr)['error'], error)
            self.assertFalse(result.stdout)
        else:
            self.assertFalse(result.stderr)
            return json.loads(result.stdout)

    def add_jury(self):
        for name in ('J1', 'J2', 'J3'):
            self.cli('A', 'invite', self.root / (name + '.invite'))
            self.cli(name, 'join', name, self.root / (name + '.invite'))
            self.cli(name, 'volunteer-jury')

    def records(self):
        return [self.cli(who, action) for who in ('A', 'B') for action in ('me', 'wallet', 'history')]

    def assert_same_review(self, before, after):
        # A second live read can spend part of the wait without changing the contract.
        wait = after['review_seconds_left']
        self.assertGreaterEqual(wait, 0)
        self.assertLessEqual(wait, before['review_seconds_left'])
        self.assertEqual(after, before | {'review_seconds_left': wait})

    def check_funds(self, a, b, locked):
        wa, wb = self.cli('A', 'wallet'), self.cli('B', 'wallet')
        self.assertEqual((wa['available_g'], wb['available_g'], wa['escrow_g'] + wb['escrow_g']),
                         (a, b, locked))
        self.assertEqual(a + b + locked, 2000)

    def guest(self, action, **data):
        return self.http('/v1/guest-' + action, data=json.dumps(data).encode(), headers={'Content-Type': 'application/json'})

    def http(self, path, *, headers=None, data=None, method=None):
        conn = HTTPConnection('127.0.0.1', int(self.port), timeout=5)
        try:
            conn.request(method or ('GET' if data is None else 'POST'), path, data, headers or {})
            response = conn.getresponse()
            return response.status, response.headers, response.read()
        finally:
            conn.close()


@lru_cache(maxsize=4)
def cli_parser(port, skill):
    # YONDER_PORT is the only environment default captured by build_parser.
    from skills.yonder.scripts.client import __main__ as client
    if skill:
        from skills.yonder.scripts.guide import GuildParser
        return client.build_parser(skill=True, parser_class=GuildParser)
    return client.build_parser()


@lru_cache(maxsize=2)
def routes(encrypted):
    from yonder.api import create_app
    app = create_app(encrypted=encrypted)
    app.openapi()
    return app


def bind_routes(endpoints, *, encrypted):
    # Only the forked child serves requests. Its copy of the routing table
    # gets the new server's challenges, sessions, waits and writer.
    app = routes(encrypted)
    app.state.endpoints = endpoints
    return app


class SerialClientCase(ClientCase):
    """Reuse the CLI parser, not identities or responses. Only for serial calls: stdio is global."""
    inline_bytes = None
    listen_port = 0  # Browser credentials require the original address across restarts.

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        routes(False)
        routes(True)
        cli_parser(os.getenv('YONDER_PORT'), False)

    def setUp(self):
        self.parser = cli_parser(os.getenv('YONDER_PORT'), False)
        super().setUp()

    def serve(self, guild, *options):
        # Each restart still gets a new process, writer, sockets and database connections.
        if sys.platform != 'linux':
            return super().serve(guild, *options)
        from yonder import server
        self.fork_server(server.main, guild, *options)

    def fork_server(self, main, guild, *options):
        def start():
            if self.inline_bytes:
                from yonder import originals
                # Keep continuation coverage with short synthetic originals.
                # fill() and pack() capture the normal page budget at import.
                pack = originals.pack
                originals.INLINE_BYTES = self.inline_bytes

                def small_pages(db, fields, budget=self.inline_bytes, **kwargs):
                    return pack(db, fields, min(budget, self.inline_bytes), **kwargs)

                originals.pack = small_pages
            main()

        read, write = os.pipe()
        with os.fdopen(read) as output:
            argv = ['yonder.server', 'serve', str(guild), *map(str, options), '--port', str(self.listen_port)]
            with (os.fdopen(write, 'w') as stream, patch.multiple(sys, argv=argv, stdout=stream),
                  patch('yonder.api.create_app', bind_routes)):
                self.server = multiprocessing.get_context('fork').Process(target=start)
                self.server.start()
            self.assertTrue(select([output], [], [], 10)[0], 'service startup timed out')
            line = output.readline()
        self.port = line.strip().split(':')[-1]
        self.assertTrue(self.port.isdigit())

    def assert_serve_refused(self, directory, message, *options, code=1):
        # Run the real startup checks, but fail instead of parking if the
        # service unexpectedly reaches its main loop.
        result = self.refused_command('serve', directory, '--port', '0', *options)
        self.assertEqual(result.returncode, code)
        self.assertFalse(result.stdout)
        self.assertIn(message, result.stderr)

    def refused_command(self, *args):
        from yonder import server
        with (patch.object(server.GuildServer, 'scan_periodically', side_effect=AssertionError('unexpected start')),
              patch('yonder.api.create_app', lambda endpoints, *, encrypted: routes(encrypted))):
            return self.command(server.main, *args)

    def stop(self):
        if self.server is None or isinstance(self.server, subprocess.Popen):
            return super().stop()
        self.server.kill()
        self.server.join(10)
        self.server.close()
        self.server = None

    def command(self, main, *args, body=b'', **kwargs):
        stdin = TextIOWrapper(BytesIO(body))
        stdout, stderr = TextIOWrapper(BytesIO()), TextIOWrapper(BytesIO())
        argv = [main.__module__, *map(str, args)]
        with patch.multiple(sys, argv=argv, stdin=stdin, stdout=stdout, stderr=stderr):
            try:
                code = main(**kwargs)
            except SystemExit as exc:
                code = exc.code
            stdout.flush()
            stderr.flush()
            return subprocess.CompletedProcess(argv, code or 0, stdout.buffer.getvalue(), stderr.buffer.getvalue())

    def cli(self, who, *args, body=b'', error=None):
        if threading.current_thread() != threading.main_thread() or (who == 'B' and os.getenv('YONDER_TEST_PYTHON')):
            return super().cli(who, *args, body=body, error=error)
        result = self.client_command('--port', self.port, '--home', self.root / who, *args, body=body)
        return self.client_reply(result, error)

    def client_command(self, *args, body=b'', skill=False):
        from skills.yonder.scripts.client import __main__ as client
        render = None
        if skill:
            from skills.yonder.scripts.scene import render
        parser = cli_parser(os.getenv('YONDER_PORT'), skill)
        with patch.object(client, 'build_parser', lambda **kw: parser):
            return self.command(client.main, *args, body=body, scene=render)

    def skill_command(self, *args, body=b''):
        return self.client_command(*args, body=body, skill=True)

    def server_command(self, *args):
        from yonder import server
        result = self.command(server.main, *args)
        result.check_returncode()
        return result.stdout

    def inspect(self, directory, *options):
        return json.loads(self.server_command('inspect', directory, *options))


class ServiceClientCase(SerialClientCase):
    """Business scenarios: carry CLI frames to the isolated service over a private pipe.

    Only the local serial client supplies the decoded member handle directly.
    HTTP assertions, waits, concurrent clients and credential changes still use
    the listener. Use SerialClientCase for the signed and encrypted wire contracts.
    """
    inline_bytes = 64 * 1024
    channel = None

    def setUp(self):
        self.use_service_client()
        super().setUp()

    def use_service_client(self):
        from skills.yonder.scripts.client import transport
        from copy import copy, deepcopy
        from skills.yonder.scripts.client.identity import Member

        parent = os.getpid()
        http = transport.http_frame
        load, members = Member.load, {}

        def current(path, passphrase=None):
            if passphrase is not None:
                return load(path, passphrase)
            member = members.get(path)
            if member is None or not member.unchanged(path):
                member = load(path)
                if member.passphrase is None:
                    members[path] = member
            # Reuse only the decoded keys; commands may edit connection settings.
            fresh = copy(member)
            fresh.extensions = deepcopy(member.extensions)
            return fresh

        self.enterContext(patch.object(Member, 'load', staticmethod(current)))

        def frame(port, member, action, data, key, origin, bearer, timeout):
            if (self.channel is None or str(port) != self.port or origin or bearer or
                    action in transport.KEY_CHANGES or action in ('wait', 'relay') or
                    os.getpid() != parent or threading.current_thread() != threading.main_thread()):
                return http(port, member, action, data, key, origin, bearer, timeout)
            self.channel.send((member.handle, action, data, key))
            self.assertTrue(self.channel.poll(timeout), action)
            return self.channel.recv()

        self.enterContext(patch.object(transport, 'http_frame', frame))

    def fork_server(self, main, guild, *options):
        import asyncio
        from yonder import server
        periodic = server.GuildServer.scan_periodically
        self.channel, child = multiprocessing.Pipe()

        async def serve(node, settled):
            # These scenarios are serial. Reuse the worker's checkout for reads,
            # preserving transaction boundaries and avoiding a SQLite schema parse per query.
            original = node.endpoints.outcome

            async def outcome(handle, action, data, key):
                if action in server.WRITES:
                    return await original(handle, action, data, key)
                try:
                    async with node.writer:
                        return 200, await node.worker.run(server.execute, handle, action, data, key)
                except server.Problem as err:
                    return err.status, {'error': err.code, 'hint': err.hint}

            node.endpoints.outcome = outcome

            async def requests():
                loop = asyncio.get_running_loop()
                ready = asyncio.Event()
                loop.add_reader(child, ready.set)
                try:
                    while True:
                        await ready.wait()
                        ready.clear()
                        if child.poll():
                            child.send(await node.endpoints.admit(*child.recv(), None))
                finally:
                    loop.remove_reader(child)

            await asyncio.gather(requests(), periodic(node, settled))

        with child, patch.object(server.GuildServer, 'scan_periodically', serve):
            super().fork_server(main, guild, *options)

    def stop(self):
        super().stop()
        if self.channel is not None:
            self.channel.close()
            self.channel = None


@dataclass
class Cost:
    calls: int = 0
    failures: int = 0
    stdout_bytes: int = 0
    stderr_bytes: int = 0

    def add(self, result):
        self.calls += 1
        self.failures += result.returncode != 0
        self.stdout_bytes += len(result.stdout)
        self.stderr_bytes += len(result.stderr)


class MeteredClientCase(ClientCase):
    costs = None

    def start_meter(self, phase):
        self.costs = defaultdict(Cost)
        self.phase = phase

    def client_reply(self, result, error):
        # Count actual streams before JSON parsing; retain no arguments or content.
        if self.costs is not None:
            for label in dict.fromkeys((self.phase, self.phase.partition('.')[0], 'total')):
                self.costs[label].add(result)
        return super().client_reply(result, error)

    def report_costs(self, **metrics):
        if os.getenv('YONDER_TEST_COSTS') == '1':
            print(json.dumps(dict(case=self._testMethodName, **metrics,
                                  costs={k: asdict(v) for k, v in self.costs.items()})))
