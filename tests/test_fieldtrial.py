"""Single-host HTTPS regression, NOT evidence of independent operators or machines."""

import hashlib
import json
import os
import subprocess
import sys
from unittest.mock import patch
from zipfile import ZipFile

from tests.field_capture import MARKERS, ROLES
from tests.test_https import HTTPSCase
from yonder.common import WRITES


class FieldTrial(HTTPSCase):
    def boot(self):
        self.server_command('init', self.guild, '--grant', '1000')
        self.start(self.guild, '--https-proxy', '127.0.0.1')
        self.start_relay()
        env = patch.dict(os.environ, SSL_CERT_FILE=str(self.cert))
        env.start()
        self.addCleanup(env.stop)
        self.app = self.root / 'collector.pyz'
        self.digest = self.trial('pack', self.app)['sha256']
        self.project = self.root / 'project'
        self.project.mkdir()
        (self.project / 'yonder.py').write_text('raise RuntimeError("unexpected project import")')

    def join(self, who):
        invite = self.guild / 'root.invite'
        if who != 'A':
            invite = self.root / f'{who}.invite'
            self.cli('A', 'invite', invite)
        return self.cli(who, '--url', self.origin, 'join', who, invite)['member_id']

    def trial(self, *args, error=None, standalone=False):
        if standalone:
            command = [sys.executable, '-I', '-B', self.app]
        else:
            command = [sys.executable, '-m', 'tests.fieldtrial']
        run = subprocess.run([*command, *args], cwd=self.project if standalone else None,
                             capture_output=True, text=True, timeout=20)
        if error:
            self.assertEqual(run.returncode, 2, run.stderr)
            self.assertFalse(run.stdout)
            self.assertIn(error, run.stderr)
        else:
            self.assertEqual(run.returncode, 0, run.stderr)
            return json.loads(run.stdout)

    def capture(self, phase, *args, error=None):
        key = self.root / ROLES[phase] / 'member.key'
        path = self.root / phase
        self.relay.requests.clear()
        result = self.trial('capture', phase, path, '--url', self.origin, '--key', key, *args,
                            standalone=True, error=error)
        for endpoint, _ in self.relay.requests:
            self.assertTrue(endpoint.startswith('/v1/'))
            self.assertNotIn(endpoint.removeprefix('/v1/'), WRITES)
        if not error:
            self.assertEqual(result, dict(captured=phase))
            self.assertEqual(path.stat().st_mode & 0o077, 0)
            report = json.dumps(json.loads(path.read_text()), ensure_ascii=False)
            for text in (*MARKERS, 'private_key', '议价', self.origin, 'credential_id', '"body"'):
                self.assertNotIn(text, report)

    def test_pack_and_preflight(self):
        self.assertEqual(hashlib.sha256(self.app.read_bytes()).hexdigest(), self.digest)
        self.trial('pack', self.app, error='FileExistsError')
        copy = self.root / 'second.pyz'
        self.trial('pack', copy)
        self.assertEqual(self.app.read_bytes(), copy.read_bytes())
        with ZipFile(self.app) as archive:
            modules = ('__init__', 'client_paths', 'common', 'identity', 'rpc', 'sealed', 'transport')
            self.assertEqual(archive.namelist(), ['__main__.py', *(f'yonder/{name}.py' for name in modules)])
        for command in ('verify', 'pack', 'accept'):
            self.trial(command, standalone=True, error='invalid choice')
        member = self.join('A')
        me = self.cli('A', 'me')
        self.relay.requests.clear()
        args = ('check', '--url', self.origin, '--key', self.root / 'A/member.key')
        checked = self.trial(*args, standalone=True)
        self.assertEqual(checked, dict(member_id=member, guild_id=me['guild_id']))
        self.assertEqual([p for p, _ in self.relay.requests], ['/v1/challenge', '/v1/me'])
        self.assertEqual(checked, self.trial(*args))
        self.assertEqual([p.name for p in self.project.iterdir()], ['yonder.py'])

    def test_preflight_uses_only_the_member_rpc_pin(self):
        self.stop()
        pin = self.root / 'A/node.pub'
        pin.parent.mkdir(mode=0o700)
        self.cli('node', 'node-keygen', pin)
        self.start(self.guild, '--rpc-home', self.root / 'node')
        member = self.join('A')
        pin.write_bytes(b'invalid')
        self.relay.requests.clear()
        result = self.trial('check', '--url', self.origin, '--key', self.root / 'A/member.key', standalone=True)
        self.assertEqual(result['member_id'], member)
        self.assertEqual([p for p, _ in self.relay.requests], ['/rpc/challenge', '/rpc'])

    def test_https_trial(self):
        _, b, c = map(self.join, 'ABC')
        main_terms = ('--duration-seconds', '1800', '--allow-subcontract')
        task = self.cli('A', 'post', '蓝钟', '--criteria', '说明换班规则', '--reward', '500',
                        '--deposit', '100', *main_terms, '--key', 'post')['task_id']
        self.cli('C', 'chat', '--key', 'intro', body='可以验证换班'.encode())
        parent = self.cli('B', 'take', task, '--version', '1', *main_terms, '--key', 'take')['attempt_id']
        self.cli('B', 'dm', c, '--key', 'price', body='议价 200'.encode())
        self.cli('C', 'dm', b, '--key', 'agree', body=b'OK')

        sub = self.cli('B', 'post', '核对', '--criteria', '核对边界', '--reward', '200', '--deposit', '50',
                       '--parent-attempt-id', parent, '--target-member-id', c, '--key', 'post')['task_id']
        self.capture('offer')
        source = self.root / 'offer-from-source'
        self.trial('capture', 'offer', source, '--url', self.origin, '--key', self.root / 'C/member.key')
        self.assertEqual(json.loads(source.read_text())['record'],
                         json.loads((self.root / 'offer').read_text())['record'])
        child = self.cli('C', 'take', sub, '--version', '1', '--key', 'take')['attempt_id']
        self.capture('resume', error='child_reviews')
        self.cli('C', 'submit', child, '--key', 'submit', body=(MARKERS[1] + ' 03:30 UTC').encode())
        self.capture('resume')
        self.capture('resume', error='FileExistsError')
        self.cli('C', 'accept', child, '--key', 'invalid', error='forbidden')
        child_accept = ('accept', child, '--key', 'accept')
        self.assertEqual(self.cli('B', *child_accept), self.cli('B', *child_accept))
        self.cli('B', 'submit', parent, '--key', 'submit', body=(MARKERS[0] + ' 03:30 UTC').encode())
        self.capture('submitted')
        self.stop()
        self.start(self.guild, '--https-proxy', '127.0.0.1', '--resume-timers')
        self.capture('review')
        accept = ('accept', parent, '--key', 'pay')
        self.assertEqual(self.cli('A', *accept), self.cli('A', *accept))
        for phase in ('publisher', 'contractor', 'helper'):
            self.capture(phase)

        terms = ('--duration-seconds', '600')
        other = self.cli('A', 'post', '负对照', '--criteria', '合成', '--reward', '10', '--deposit', '2',
                         *terms, '--key', 'other')['task_id']
        attempt = self.cli('B', 'take', other, '--version', '1', *terms, '--key', 'other')['attempt_id']
        self.cli('B', 'abandon', attempt, '--key', 'abandon', body=MARKERS[2].encode())
        rule = '每天 03:30 UTC 换班，此前归前一天，含该时刻起归当天。'
        article = self.cli('A', 'publish-article', '蓝钟', '--share-with-guild', '--key', 'rule',
                           body=('独立练习。' * 30 + rule).encode())['article_id']
        self.capture('privacy')
        self.join('D')
        answer = ('--answer', article, '03:30', '周一', '周三')
        self.capture('reuse', '--answer', parent, *answer[2:], error='article_id')
        self.capture('reuse', '--answer', article, '03:29', *answer[3:], error='unsupported boundary')
        self.capture('reuse', *answer[:-1], '周二', error='incorrect application')
        self.capture('reuse', *answer)
        snapshot = self.root / 'snapshot'
        self.server_command('backup', self.guild, snapshot)
        reports = [self.root / phase for phase in ROLES]
        result = self.trial('verify', snapshot, *reversed(reports), '--prepare', self.root / 'form')
        self.assertEqual(result, dict(signed_checkpoints=9, cross_machine='requires_independent_witness'))
        form = self.root / 'form'
        verify = ('verify', snapshot, *reports, '--witness', form)
        self.trial(*verify, error='not witnessed')
        # Synthetic form tests validation only; no real-world claim.
        data = json.loads(form.read_text())
        data['observations'] = dict.fromkeys(data['observations'], True)
        form.write_text(json.dumps(data))
        self.assertEqual(self.trial(*verify)['cross_machine'], 'manually_witnessed')
        data['bundle'] = 'another trial'
        form.write_text(json.dumps(data))
        self.trial(*verify, error='different set')
        self.trial('verify', snapshot, *reports[:-1], reports[0], error='duplicate phase')
        other = self.root / 'another-guild'
        self.server_command('init', other, '--grant', '1000')
        self.trial('verify', other, *reports, error='wrong guild')
        changed = json.loads(reports[0].read_text())
        changed['record']['facts']['parent'] = child
        reports[0].write_text(json.dumps(changed))
        self.trial('verify', snapshot, *reports, error='InvalidSignature')
        # Deliberately publish a synthetic canary after the snapshot, never a real private note.
        self.cli('A', 'ask', '合成', '--share-with-guild', '--key', 'leak', body=MARKERS[2].encode())
        self.capture('reuse', *answer, error='private marker')

    def test_never_send_to_another_origin_or_plain_http(self):
        self.join('A')
        self.relay.requests.clear()
        for url in (self.origin.replace('https:', 'http:'), self.origin.replace('127.0.0.1', 'localhost')):
            self.trial('capture', 'review', self.root / 'out', '--key', self.root / 'A/member.key',
                       '--url', url, standalone=True, error='HTTPS origin')
        self.assertFalse(self.relay.requests)
        self.assertFalse((self.root / 'out').exists())
