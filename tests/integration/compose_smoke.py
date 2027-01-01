"""Opt-in local Docker restart drill. Run with python3 -m tests.integration.compose_smoke."""

import json
import os
from pathlib import Path
import secrets
import subprocess
import unittest

from tests.client import SerialClientCase


class ComposeRestart(SerialClientCase):
    def compose(self, *args, timeout=90, check=True):
        return subprocess.run([*self.compose_command, *args], check=check, timeout=timeout,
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
        config = Path(__file__).resolve().parents[2] / 'compose.yaml'
        self.docker = ['docker', '--host', endpoint]
        self.compose_command = [*self.docker, 'compose', '--env-file', os.devnull, '-p', project, '-f', config]
        self.image = None
        model = json.loads(self.compose('config', '--format', 'json').stdout)
        self.assertEqual(model['volumes']['guild-data']['name'], project + '_guild-data')
        self.assertFalse(model['volumes']['guild-data'].get('external'))
        port, = model['services']['guild']['ports']
        self.assertEqual(port['host_ip'], '127.0.0.1')
        self.port = str(port['published'])
        self.addCleanup(self.compose, 'down', '--volumes', '--rmi', 'local')
        self.compose('build', timeout=600)
        self.compose('run', '--rm', '-T', 'guild', 'init', '/data/guild')
        self.up()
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
        self.assertEqual(self.http('/healthz')[0], 200)
        self.assertEqual(self.guest('catalogue')[0], 200)
        self.assertEqual(self.compose('exec', '-T', 'guild', 'id', '-u').stdout.strip(), '10001')
        self.assertEqual(self.compose('exec', '-T', 'guild', 'stat', '-c', '%u:%a', '/data',
                                      '/data/guild', '/data/guild/root.invite').stdout.splitlines(),
                         ['10001:700', '10001:700', '10001:600'])

    def recreate(self):
        before = self.compose('ps', '-q', 'guild').stdout.strip()
        self.up()
        self.assertNotEqual(self.compose('ps', '-q', 'guild').stdout.strip(), before)

    def test_round_trip_restart(self):
        # A container has a real clock. Exercise the first invitation and a
        # signed write without assuming the in-process fixture's fast income.
        join = ('join', '甲', self.guild / 'root.invite')
        resident = self.cli('A', *join)
        self.assertTrue(resident['space_id'])
        request = ('chat', '--retry', 'hello')
        posted = self.cli('A', *request, body=b'hello')
        self.recreate()
        self.assertEqual(self.cli('A', *join), resident)
        self.assertEqual(self.cli('A', *request, body=b'hello'), posted)
        self.assertEqual(len(self.cli('A', 'messages')['items']), 1)
        self.assertEqual(self.cli('A', 'wallet')['available_g'], 0)

if __name__ == '__main__':
    unittest.main(verbosity=2)
