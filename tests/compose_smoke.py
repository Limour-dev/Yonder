"""Opt-in local Docker recovery drill. Run with python3 -m tests.compose_smoke."""

import json
import os
from pathlib import Path
import secrets
import subprocess
import unittest

from tests import test_cli
from yonder.common import iso_time
from yonder.server import ASSETS, WEB
from yonder.store import utc_now


class ComposeRecovery(test_cli.Recovery):
    def compose(self, *args, timeout=90, check=True):
        return subprocess.run([*self.command, *args], check=check, timeout=timeout,
                              stdout=subprocess.PIPE, stderr=None if check else subprocess.PIPE,
                              text=True, env=self.env)

    def boot(self):
        endpoint = subprocess.check_output(
            ['docker', 'context', 'inspect', '--format', '{{.Endpoints.docker.Host}}'],
            text=True, timeout=10).strip()
        self.assertTrue(endpoint.startswith('unix:///'), 'use a trusted local Unix socket')
        project = 'yonder-drill-' + secrets.token_hex(12)
        print('Temporary Compose project:', project, flush=True)
        self.env = {k: v for k, v in os.environ.items()
                    if not k.startswith('COMPOSE_') and k not in ('DOCKER_HOST', 'DOCKER_CONTEXT')}
        config = Path(__file__).resolve().parents[1] / 'compose.yaml'
        self.docker = ['docker', '--host', endpoint]
        self.command = [*self.docker, 'compose', '--env-file', os.devnull, '-p', project, '-f', config]
        self.image = None
        model = json.loads(self.compose('config', '--format', 'json').stdout)
        self.assertEqual(model['volumes']['guild-data']['name'], project + '_guild-data')
        self.assertFalse(model['volumes']['guild-data'].get('external'))
        port, = model['services']['guild']['ports']
        self.assertEqual(port['host_ip'], '127.0.0.1')
        self.port = str(port['published'])
        self.addCleanup(self.compose, 'down', '--volumes', '--rmi', 'local')
        self.compose('build', timeout=600)
        self.compose('run', '--rm', '-T', 'guild', 'init', '/data/guild', '--grant', '1000')
        self.up()
        # A healthy index alone doesn't mean that the browser can import the app.
        for path, (filename, mime) in ASSETS.items():
            with self.subTest(path=path):
                status, headers, body = self.http(path)
                self.assertEqual(status, 200)
                self.assertEqual(headers['Content-Type'], mime)
                self.assertEqual(body, (WEB / filename).read_bytes())
        self.guild.mkdir(mode=0o700)
        invite = self.guild / 'root.invite'
        self.compose('cp', 'guild:/data/guild/root.invite', invite)
        invite.chmod(0o600)

    def up(self):
        self.compose('up', '-d', '--force-recreate', '--wait', '--wait-timeout', '60')
        container = self.compose('ps', '-q', 'guild').stdout.strip()
        image = subprocess.check_output(
            [*self.docker, 'inspect', '--type', 'container', '--format', '{{.Image}}', container],
            env=self.env, text=True, timeout=10).strip()
        if self.image is None:
            self.assertRegex(image, r'^sha256:[0-9a-f]{64}$')
            self.image = image
            print('Local image ID:', image, flush=True)
        else:
            self.assertEqual(image, self.image)
        self.assertEqual(self.compose('port', 'guild', '8787').stdout.strip(), '127.0.0.1:' + self.port)
        self.assertEqual(self.http('/')[0], 200)
        self.assertEqual(self.compose('exec', '-T', 'guild', 'id', '-u').stdout.strip(), '10001')
        self.assertEqual(self.compose('exec', '-T', 'guild', 'stat', '-c', '%u:%a', '/data',
                                      '/data/guild', '/data/guild/root.invite').stdout.splitlines(),
                         ['10001:700', '10001:700', '10001:600'])

    def recreate(self):
        before = self.compose('ps', '-q', 'guild').stdout.strip()
        self.up()
        self.assertNotEqual(self.compose('ps', '-q', 'guild').stdout.strip(), before)

    def backup(self, snapshot):
        self.compose('exec', '-T', 'guild', 'python', '-m', 'yonder.server',
                     'backup', '/data/guild', '/data/snapshot')
        self.compose('cp', 'guild:/data/snapshot', snapshot)

    def stop_and_inspect(self):
        self.compose('down')  # keep the named volume; no listener during inspection
        self.interrupted = iso_time(utc_now())
        refused = self.compose('run', '--rm', '-T', 'guild', check=False)
        self.assertEqual(refused.returncode, 1)
        self.assertIn('--resume-timers', refused.stderr)
        return json.loads(self.compose('run', '--rm', '-T', 'guild', 'inspect', '/data/guild').stdout)

    def activate(self, snapshot):
        # The host export is for offline inspection only. Transfer authority within
        # the persistent volume, not into a clone of the writer's state file.
        self.compose('run', '--rm', '-T', 'guild', 'handover', '/data/guild', '/data/snapshot')
        refused = self.compose('run', '--rm', '-T', 'guild', check=False)
        self.assertIn('no active writer authority', refused.stderr)
        command = ['serve', '/data/snapshot', '--container', '--resume-timers', '--outage-start', self.interrupted]
        override = self.root / 'recovery.json'
        override.write_text(json.dumps({'services': {'guild': {'command': command}}}))
        self.command.extend(['-f', override])
        self.up()


if __name__ == '__main__':
    unittest.main(verbosity=2)
