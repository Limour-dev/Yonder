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

    def trial(self, *args, error=None, standalone=False, stdin=''):
        if standalone:
            command = [sys.executable, '-I', '-B', self.app]
        else:
            command = [sys.executable, '-m', 'tests.fieldtrial']
        run = subprocess.run([*command, *args], cwd=self.project if standalone else None,
                             input=stdin, capture_output=True, text=True, timeout=20)
        if error:
            self.assertEqual(run.returncode, 2, run.stderr)
            self.assertFalse(run.stdout)
            self.assertIn(error, run.stderr)
        else:
            self.assertEqual(run.returncode, 0, run.stderr)
            return json.loads(run.stdout)

    def query(self, scope, **data):
        who = ROLES[scope]
        me = self.cli(who, 'me')
        self.relay.requests.clear()
        result = self.trial('query', scope, '--url', self.origin, '--key', self.root / who / 'member.key',
                            '--owner', f"{me['guild_id']}:{me['member_id']}", stdin=json.dumps(data), standalone=True)
        self.assertEqual([p for p, _ in self.relay.requests],
                         ['/v1/challenge', '/v1/me', '/v1/challenge', '/v1/' + data['action']])
        self.assertFalse({'account', 'credential_id', 'node_id', 'guild_id', 'currency', 'policy'} & result.keys())
        return result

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
            modules = ('__init__', 'client_paths', 'common', 'identity', 'rpc', 'sealed', 'secret_files', 'transport')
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

        self.relay.requests.clear()
        self.trial('query', 'reuse', '--url', self.origin, '--key', self.root / 'A/member.key',
                   '--owner', f"{result['guild_id']}:{member}", stdin='{"action":"search","keyword":"test"}',
                   standalone=True)
        self.assertEqual([p for p, _ in self.relay.requests], ['/rpc/challenge', '/rpc'] * 2)

    def test_query_rejects_scope_escape_before_contact_and_checks_owner_before_lookup(self):
        member = self.join('A')
        guild = self.cli('A', 'me')['guild_id']
        args = ('--url', self.origin, '--key', self.root / 'A/member.key', '--owner')
        owner = f'{guild}:{member}'
        self.relay.requests.clear()
        for scope, body, error in (
            ('resume', '{"action":"accept"}', 'not allowed'),
            ('resume', '{"action":"show"}', 'not allowed'),
            ('resume', '{"action":"messages"}', 'not allowed'),
            ('resume', '{"action":"inspect"}', 'not allowed'),
            ('resume', '{"action":"incoming"}', 'not allowed'),
            ('resume', '{"action":"read-incoming"}', 'not allowed'),
            ('resume', '{"action":"message"}', 'not allowed'),
            ('resume', '{"action":"article"}', 'not allowed'),
            ('reuse', '{"action":"work"}', 'not allowed'),
            ('reuse', '{"action":"me"}', 'not allowed'),
            ('resume', '{"action":"reviews","with_account":true}', 'unexpected query field'),
            ('resume', '{"action":"situation","scope":"reuse"}', 'unexpected query field'),
            ('resume', '{"action":"work","before":true}', 'invalid cursor'),
            ('resume', '{"action":"reviews","parent_attempt_id":"short"}', 'full parent_attempt_id'),
            ('reuse', '{"action":"article","article_id":"short"}', 'full article_id'),
            ('reuse', '{"action":"search","keyword":"  "}', 'nonblank'),
            ('reuse', '{"action":"search","keyword":"test","read_session":true}', 'unexpected query field'),
            ('reuse', '{"action":"search","action":"article"}', 'one UTF-8 JSON query'),
            ('reuse', '{} {}', 'one UTF-8 JSON query'),
            ('resume', ' ' * 2049, 'oversized query'),
        ):
            with self.subTest(body=body[:64]):
                self.trial('query', scope, *args, owner, stdin=body, error=error, standalone=True)
        self.assertFalse(self.relay.requests)
        for wrong in (f'{guild}:{guild}', f'{member}:{member}'):
            self.trial('query', 'resume', *args, wrong, stdin='{"action":"work"}',
                       error='owner mismatch', standalone=True)
        self.assertEqual([p for p, _ in self.relay.requests], ['/v1/challenge', '/v1/me'] * 2)
        self.assertEqual([p.name for p in self.project.iterdir()], ['yonder.py'])

    def check_incoming(self, b, child, late, price):
        guild = self.cli('B', 'me')['guild_id']
        args = ('incoming', '--url', self.origin, '--key', self.root / 'B/member.key', '--owner', f'{guild}:{b}',
                '--resume', self.root / 'resume')
        note = self.cli('C', 'dm', b, '--key', 'update', '--attempt-id', child, '--reply-to', price['message_id'],
                        body=b'correction')
        own = self.cli('B', 'send', price['room_id'], '--key', 'own', body=b'own reply')
        single = ('read-incoming', *args[1:])
        self.relay.requests.clear()
        self.trial(*args, '--before', '-1', standalone=True, error='invalid cursor')
        self.trial(*args, '--messages', late, standalone=True, error='unrecognized arguments')
        self.trial(*single, 'short', standalone=True, error='expected full message ID')
        self.trial(*single, late, note['message_id'], standalone=True, error='unrecognized arguments')
        self.assertFalse(self.relay.requests)
        page = self.trial(*args, standalone=True)
        self.assertEqual([p for p, _ in self.relay.requests if p != '/v1/challenge'],
                         ['/v1/me', '/v1/work', '/v1/reviews', '/v1/messages'])
        self.assertEqual(json.loads(self.relay.requests[-1][1]),
                         dict(before=0, since_attempt_id=child, headers_only=True))
        self.assertEqual(set(page), {'taken_at', 'since_attempt_id', 'next_before', 'items'})
        self.assertEqual(page['since_attempt_id'], child)
        self.assertEqual([(m['message_id'], m['label']) for m in page['items']],
                         [(note['message_id'], 'current'), (late, 'unlabeled')])
        for item in page['items']:
            self.assertEqual(set(item), {'message_id', 'sent_at', 'label'})
        earlier = self.trial(*args, '--before', str(note['seq']), standalone=True)
        self.assertEqual(earlier['items'], page['items'][1:])
        for excluded in (price, own):
            self.trial(*single, excluded['message_id'], standalone=True, error='message failed (404)')
        before = self.cli('B', 'inbox')
        self.relay.requests.clear()
        selected = (*single, note['message_id'])
        result = self.trial(*selected, standalone=True, stdin='{"action":"accept"}')
        self.assertEqual([p for p, _ in self.relay.requests if p != '/v1/challenge'],
                         ['/v1/me', '/v1/work', '/v1/reviews', '/v1/message'])
        self.assertEqual(json.loads(self.relay.requests[-1][1]),
                         dict(since_attempt_id=child, message_id=note['message_id']))
        self.assertEqual(result, page['items'][0] | dict(since_attempt_id=child, taken_at=page['taken_at'],
                                                        body='correction'))
        self.assertEqual(self.cli('B', 'inbox'), before)
        return args, selected

    def check_inspection(self, b, c, price, agree, rejected):
        resume = self.root / 'resume'
        me = self.cli('B', 'me')
        args = ('inspect', '--url', self.origin, '--owner', f"{me['guild_id']}:{b}", '--key')
        local = (*args, self.root / 'B/member.key', '--resume')
        selected = ('--messages', agree, price['message_id'])
        tampered = self.root / 'tampered'
        doc = json.loads(resume.read_text())
        facts = doc['record']['facts']
        doc['record']['facts']['deadline'] = 'changed'
        tampered.write_text(json.dumps(doc))
        self.relay.requests.clear()
        self.trial(*local, tampered, *selected, standalone=True, error='InvalidSignature')
        self.trial(*local, self.root / 'offer', *selected, standalone=True, error='unexpected phase')
        self.trial(*args, self.root / 'C/member.key', '--resume', resume, *selected,
                   standalone=True, error='signing key mismatch')
        for ids in ((agree,), (agree, agree), (agree, 'short')):
            self.trial(*local, resume, '--messages', *ids, standalone=True, error='distinct full message IDs')
        self.assertFalse(self.relay.requests)
        for ids, error in rejected.items():
            self.trial(*local, resume, '--messages', *ids, standalone=True, error=error)

        before = self.cli('B', 'messages', '--with', c)
        self.relay.requests.clear()
        command = (*local, resume, *selected)
        result = self.trial(*command, standalone=True, stdin='{"action":"accept"}')
        self.assertEqual([json.loads(body) for path, body in self.relay.requests if path == '/v1/messages'],
                         [dict(member_id=c, before=1)])
        self.assertEqual([json.loads(body) for path, body in self.relay.requests if path == '/v1/message'],
                         [dict(room_id=price['room_id'], message_id=ref) for ref in selected[1:]])
        self.assertFalse({path.removeprefix('/v1/') for path, _ in self.relay.requests} & WRITES)
        self.assertEqual(self.cli('B', 'messages', '--with', c), before)
        self.assertEqual(result['parent']['attempt_id'], facts['parent'])
        self.assertEqual(result['child']['attempt_id'], facts['child'])
        self.assertEqual(result['child']['criteria'], '核对边界')
        self.assertEqual(result['child']['submission']['body'], MARKERS[1] + ' 03:30 UTC')
        self.assertEqual([(m['sender'], m['body']) for m in result['selected_messages']], [(b, '议价 200'), (c, 'OK')])
        self.assertEqual(result['selected_messages'][1]['reply_to_id'], price['message_id'])
        excluded_ids = {ref for ids in rejected for ref in ids} - set(selected[1:])
        for excluded in (*excluded_ids, 'unrelated', 'before take', 'after posting', 'room_id', 'credential_id', 'guild_id'):
            self.assertNotIn(excluded, json.dumps(result))
        return command

    def test_https_trial(self):
        _, b, c = map(self.join, 'ABC')
        main_terms = ('--duration-seconds', '1800', '--allow-subcontract')
        task = self.cli('A', 'post', '蓝钟', '--criteria', '说明换班规则', '--reward', '500',
                        '--deposit', '100', *main_terms, '--key', 'post')['task_id']
        intro = self.cli('C', 'chat', '--key', 'intro', body='可以验证换班'.encode())['message_id']
        old = self.cli('C', 'dm', b, '--key', 'old', body=b'before take')['message_id']
        parent = self.cli('B', 'take', task, '--version', '1', *main_terms, '--key', 'take')['attempt_id']
        price = self.cli('B', 'dm', c, '--key', 'price', body='议价 200'.encode())
        other_dm = self.cli('C', 'dm', b, '--key', 'other', body=b'unrelated')['message_id']
        reply = self.cli('C', 'dm', b, '--key', 'reply', '--reply-to', other_dm, body=b'reply')['message_id']
        agree = self.cli('C', 'dm', b, '--key', 'agree', '--reply-to', price['message_id'], body=b'OK')['message_id']

        sub = self.cli('B', 'post', '核对', '--criteria', '核对边界', '--reward', '200', '--deposit', '50',
                       '--parent-attempt-id', parent, '--target-member-id', c, '--key', 'post')['task_id']
        self.capture('offer')
        self.assertEqual([json.loads(data) for path, data in self.relay.requests if path == '/v1/messages'],
                         [dict(before=0, headers_only=True), dict(before=0, headers_only=True, member_id=b)])
        source = self.root / 'offer-from-source'
        self.trial('capture', 'offer', source, '--url', self.origin, '--key', self.root / 'C/member.key')
        self.assertEqual(json.loads(source.read_text())['record'],
                         json.loads((self.root / 'offer').read_text())['record'])
        child = self.cli('C', 'take', sub, '--version', '1', '--key', 'take')['attempt_id']
        self.capture('resume', error='child_reviews')
        self.cli('C', 'submit', child, '--key', 'submit', body=(MARKERS[1] + ' 03:30 UTC').encode())
        work = self.query('resume', action='work')['items'][0]
        self.assertEqual((work['attempt_id'], work['total_deposit_g']), (parent, 100))
        review = self.query('resume', action='reviews', parent_attempt_id=parent)['items'][0]
        self.assertEqual((review['attempt_id'], review['worker'], review['reward_g'], review['total_deposit_g']),
                         (child, c, 200, 50))
        summary = self.query('resume', action='situation')
        self.assertEqual(summary['current']['deadline_at'], work['deadline_at'])
        current, = summary['reviews']['items']
        self.assert_same_review(review, current)
        for private in (MARKERS[1], '03:30 UTC', '议价'):
            self.assertNotIn(private, json.dumps([work, summary], ensure_ascii=False))
        self.capture('resume')
        self.capture('resume', error='FileExistsError')
        late = self.cli('C', 'dm', b, '--key', 'late', body=b'after posting')['message_id']
        incoming, selected = self.check_incoming(b, child, late, price)
        inspect = self.check_inspection(b, c, price, agree, {
            (other_dm, reply): 'both sides', (price['message_id'], reply): 'reply outside selection',
            (price['message_id'], intro): 'message failed (404)',
            (price['message_id'], old): 'before the subcontract', (price['message_id'], late): 'before the subcontract',
        })
        self.cli('C', 'accept', child, '--key', 'invalid', error='forbidden')
        child_accept = ('accept', child, '--key', 'accept')
        self.assertEqual(self.cli('B', *child_accept), self.cli('B', *child_accept))
        self.relay.requests.clear()
        self.trial(*incoming, standalone=True, error='child_reviews')
        self.trial(*selected, standalone=True, error='child_reviews')
        self.assertNotIn('/v1/messages', [p for p, _ in self.relay.requests])
        self.trial(*inspect, standalone=True, error='child_reviews')
        self.assertNotIn('/v1/message', [p for p, _ in self.relay.requests])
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
        hit = self.query('reuse', action='search', keyword='蓝钟')['items'][0]
        self.assertEqual(hit['article_id'], article)
        self.assertEqual(self.query('reuse', action='search', keyword='蓝钟', before=hit['seq'])['items'], [])
        self.assertNotIn(rule, hit['excerpt'])
        source = self.query('reuse', action='article', article_id=hit['article_id'])
        self.assertIn(rule, source['body'])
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
