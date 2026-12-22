"""Only temporary guilds, generated identities and synthetic requests."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
import shutil
import subprocess
import sys
import unittest
from unittest.mock import patch

from tests.client import ClientCase
from yonder import __main__ as cli
from yonder.common import WRITES, encode
from yonder.domains import BY_ACTION
from yonder.identity import Member, b64
from yonder.sessions import READ_ACTIONS, ReadSessions, TTL
from yonder.store import connect


class Identity(ClientCase):
    def setUp(self):
        super().setUp()
        self.joined = self.cli('A', 'join', 'Alice', self.guild / 'root.invite')
        self.file = self.root / 'A' / 'member.key'
        self.member = Member.load(self.file)

    def test_only_signing_key_fingerprint_is_bound(self):
        expected = hashlib.sha256(self.member.public).digest()
        with connect(self.guild) as db:
            row = db.execute('SELECT key_hash FROM credentials WHERE member_id=?',
                             (self.joined['member_id'],)).fetchone()
            self.assertEqual(row['key_hash'], expected)
            dump = '\n'.join(db.iterdump())
        for material in (self.member.public, self.member.signing.private_bytes_raw(),
                         self.member.recipient.private_bytes_raw()):
            self.assertNotIn(b64(material), dump)

    def test_file_alone_selects_member_and_endpoint(self):
        path = self.root / 'portable.key'
        shutil.move(self.file, path)
        cmd = [sys.executable, '-m', 'yonder']
        state = self.root / 'state'
        env = {'YONDER_HOME': str(state), 'YONDER_KEY': str(self.file)}
        with patch.dict(os.environ, env):
            os.environ.pop('YONDER_PORT', None)
            me = json.loads(subprocess.check_output([*cmd, '--key', path, 'me'], timeout=10))
            self.assertEqual(me['member_id'], self.joined['member_id'])
            os.environ['YONDER_KEY'] = str(path)
            self.assertEqual(json.loads(subprocess.check_output([*cmd, 'me'], timeout=10)), me)
            post = ['post', 'test', '--reward', '10', '--deposit', '1', '--criteria', '合成', '--key', 'once']
            result = subprocess.check_output([*cmd, '--key', path, *post], timeout=10)
            self.assertEqual(subprocess.check_output([*cmd, *post], timeout=10), result)
            self.assertEqual(list(state.iterdir()), [state / 'member.owner'])

    def test_doctor_describes_only_selected_metadata_without_opening_or_binding(self):
        cmd = [sys.executable, '-m', 'yonder']
        project = self.root / 'project'
        local = project / '.yonder'
        local.mkdir(mode=0o700, parents=True)
        key = local / 'member.key'
        key.write_text('private marker')
        key.chmod(0o600)
        env = dict(os.environ, HOME=str(self.root), USERPROFILE=str(self.root), PYTHONPATH=os.getcwd())
        for name in ('YONDER_KEY', 'YONDER_HOME'):
            env.pop(name, None)

        def diagnose(cwd, *options):
            raw = subprocess.check_output([*cmd, *options, 'doctor'], env=env, cwd=cwd, timeout=10)
            self.assertNotIn(b'private marker', raw)
            return json.loads(raw)

        self.assertEqual(diagnose(project)['home']['source'], './.yonder')
        absent = diagnose(self.root)
        self.assertEqual(absent['home']['source'], '~/.yonder')
        self.assertEqual(absent['key']['issue'], 'missing')
        self.assertFalse((self.root / '.yonder').exists())
        env['YONDER_KEY'] = str(self.file)
        pinned = diagnose(project)
        self.assertEqual(pinned, diagnose(self.root))
        self.assertEqual(pinned['key']['source'], 'YONDER_KEY')
        self.assertEqual(pinned['key']['path'], str(self.file))
        self.assertEqual(pinned['home']['source'], 'key parent')
        env['YONDER_HOME'] = str(local)
        conflict = diagnose(project)
        self.assertEqual(conflict['home']['source'], 'YONDER_HOME')
        self.assertEqual(conflict['home']['issue'], 'ambiguous')
        explicit = diagnose(project, '--home', local, '--key', key)
        self.assertEqual(explicit['key']['source'], '--key')
        self.assertEqual(explicit['home']['source'], '--home')
        self.assertEqual(list(local.iterdir()), [key])
        with patch.object(Member, 'load', side_effect=AssertionError), patch('yonder.client_rpc.connection') as connect:
            self.assertEqual(cli.run(dict(home=local, member_file=key, action='doctor')), (200, explicit))
            connect.assert_not_called()

    @unittest.skipUnless(os.name == 'posix', 'POSIX file permissions')
    def test_doctor_reports_permissions_and_broken_link_without_repair(self):
        self.file.parent.chmod(0o755)
        self.file.chmod(0o644)
        report = self.cli('A', 'doctor')
        for field, path, mode, expected in [('home', self.file.parent, 0o755, '700'), ('key', self.file, 0o644, '600')]:
            self.assertEqual(report[field]['mode'], f'{mode:04o}')
            self.assertIn('chmod ' + expected, report[field]['hint'])
            self.assertEqual(path.stat().st_mode & 0o777, mode)
        self.file.unlink()
        self.file.symlink_to('missing')
        report = self.cli('A', 'doctor')
        self.assertEqual(report['key']['issue'], 'wrong_type')
        self.assertNotIn('chmod', report['key']['hint'])

    def test_home_key_precedence_and_node_pin_boundary(self):
        cmd = [sys.executable, '-m', 'yonder']
        default = self.root / '.yonder'
        default.mkdir(mode=0o700)
        shutil.copy2(self.file, default / 'member.key')
        with patch.dict(os.environ, HOME=str(self.root), USERPROFILE=str(self.root)):
            os.environ.pop('YONDER_HOME', None)
            os.environ.pop('YONDER_PORT', None)
            # Never let a developer's working directory supply the default identity.
            os.environ['PYTHONPATH'] = os.getcwd()

            def call(*args):
                return json.loads(subprocess.check_output([*cmd, *args], cwd=self.root, timeout=10))

            expected = self.joined['member_id']
            self.assertEqual(call('me')['member_id'], expected)
            self.assertTrue((default / 'member.owner').is_file())
            os.environ['YONDER_HOME'] = str(self.file.parent)
            self.assertEqual(call('me')['member_id'], expected)
            (self.file.parent / 'node.pub').write_bytes(b'invalid')
            self.cli('A', 'me', error='client_error')
            # Supplying the key explicitly must not pick up an adjacent pin.
            del os.environ['YONDER_HOME']
            os.environ['YONDER_KEY'] = str(self.file)
            self.assertEqual(call('me')['member_id'], expected)
            os.environ.update(YONDER_HOME=str(default), YONDER_KEY=str(self.root / 'wrong.key'))
            args = ('--home', self.root / 'split', '--key', self.file)
            short = call(*args, '--brief', 'me')['member_id']
            self.assertTrue((self.root / 'split/references.sqlite3').is_file())
            self.assertFalse((default / 'references.sqlite3').exists())
            self.assertEqual(call(*args, 'resolve', short)['ids'], [expected])

    def test_wrong_or_missing_key_cannot_take_over_state(self):
        state = self.root / 'split'
        other = self.root / 'other.key'
        Member.generate().save(other)
        self.cli('split', '--key', self.file, 'me')
        original = (state / 'member.owner').read_bytes()
        invite = self.root / 'new.invite'
        self.cli('A', 'invite', invite)
        for wrong in (other, self.root / 'missing.key'):
            self.cli('split', '--key', wrong, 'lobby', '--join', '--invite-file', invite,
                     error='member_state_conflict')
        self.assertFalse((self.root / 'missing.key').exists())
        self.assertEqual((state / 'member.owner').read_bytes(), original)
        self.assertFalse((state / 'references.sqlite3').exists())
        self.cli('A', '--key', other, 'me', error='member_state_conflict')
        self.cli('A', '--key', self.root / 'missing.key', 'me', error='member_state_conflict')
        self.cli('A', '--key', '', 'me', error='member_state_conflict')
        self.cli('A', '--home', '', 'me', error='member_state_conflict')
        unsent = self.root / 'unsent.invite'
        self.cli('empty', 'invite', unsent, error='client_error')
        self.assertFalse(unsent.exists())
        self.file.write_bytes(b'damaged')
        self.cli('A', 'lobby', '--join', '--invite-file', invite, error='client_error')
        self.assertEqual(self.file.read_bytes(), b'damaged')
        self.cli('B', 'join', 'B', invite)  # still unused

    def test_concurrent_first_use_has_one_state_owner(self):
        other = self.root / 'other.key'
        Member.generate().save(other)
        state = self.root / 'shared'

        def claim(key):
            try:
                cli.MemberPaths.select(state, key).load()
            except cli.StateConflict:
                return False
            return True

        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(claim, (self.file, other)))
        self.assertCountEqual(results, [False, True])
        self.assertEqual([claim(self.file), claim(other)], results)

    @unittest.skipUnless(os.name == 'posix', 'POSIX file permissions')
    def test_state_requires_a_private_directory_and_regular_owner(self):
        self.file.parent.chmod(0o755)
        self.cli('A', 'me', error='member_state_conflict')
        self.file.parent.chmod(0o700)
        owner = self.file.parent / 'member.owner'
        owner.rename(self.root / 'owner')
        owner.symlink_to(self.root / 'owner')
        self.cli('A', 'me', error='client_error')

    def test_signatures_bind_all_fields_and_are_one_use(self):
        def send(auth, action='chat', body='text', key='id'):
            headers = {'Authorization': auth, 'Idempotency-Key': key, 'Content-Type': 'application/json'}
            return self.http('/v1/' + action, headers=headers, data=encode({'body': body}))[0]

        def proof():
            return self.proof('A', 'chat', {'body': 'text'}, 'id')

        self.assertEqual(send(self.member.handle), 401)  # A public fingerprint is not proof.
        self.assertEqual(send(proof(), body='changed'), 401)
        self.assertEqual(send(proof(), key='changed'), 401)
        self.assertEqual(send(proof(), action='publish-profile'), 401)
        auth = proof()
        self.assertNotIn(b64(self.member.signing.private_bytes_raw()), auth)
        self.assertNotIn(b64(self.member.recipient.private_bytes_raw()), auth)
        self.assertEqual(send(auth), 200)
        self.assertEqual(send(auth), 401)
        self.assertEqual(send(proof()), 200)

    def request(self, auth, action, data=None, **headers):
        headers.update({'Content-Type': 'application/json', 'Authorization': auth})
        status, _, raw = self.http('/v1/' + action, headers=headers, data=encode(data or {}))
        return status, json.loads(raw)

    def bearer(self, who='A'):
        data = {'read_session': True}
        proof = self.proof(who, 'me', data)
        status, result = self.request(proof, 'me', data)
        self.assertEqual(status, 200)
        self.assertEqual(result['expires_in'], 900)
        self.assertRegex(result['access_token'], r'^[A-Za-z0-9_-]{43}$')
        self.assertEqual(self.request(proof, 'me', data)[0], 401)
        return 'Bearer ' + result['access_token']

    def test_session_requires_signed_opt_in_and_never_authorizes_writes(self):
        self.assertEqual(READ_ACTIONS, BY_ACTION.keys() - WRITES)
        opt_in = {'read_session': True}
        self.assertEqual(self.request(self.proof('A', 'me', {}), 'me', opt_in)[0], 401)
        self.assertNotIn('access_token', self.cli('A', 'me'))
        auth = self.bearer()
        self.assertEqual(self.request(auth, 'me'), (200, self.cli('A', 'me')))
        self.assertEqual(self.request(auth, 'wallet'), (200, self.cli('A', 'wallet')))
        self.assertEqual(self.request(auth, 'me', opt_in)[0], 400)
        self.assertEqual(self.request(auth, 'me', Origin='https://example.invalid')[0], 403)
        self.assertEqual(self.request(auth, 'me', **{'Idempotency-Key': 'k'})[0], 401)
        for action in WRITES | {'unknown'}:
            with self.subTest(action=action):
                self.assertEqual(self.request(auth, action)[0], 401)
                self.assertEqual(self.request(auth, action, {'body': 'test'}, **{'Idempotency-Key': 'k'})[0], 401)
        self.assertEqual(self.request(auth, 'end-session'), (200, {}))
        self.assertEqual(self.request(auth, 'me')[1]['error'], 'invalid_token')

    def test_recovery_is_one_use_and_does_not_copy_decryption_keys(self):
        offline = self.root / 'offline'
        before = self.cli('A', 'me')
        registered = self.cli('A', 'enroll-recovery', offline)
        self.assertEqual(registered, self.cli('A', 'enroll-recovery', offline))
        self.assertEqual(self.cli('A', 'me')['recovery_id'], registered['recovery_id'])
        self.cli('offline-home', '--key', offline, 'me', error='unauthorized')
        self.cli('A', 'rotate', '--credential-id', before['credential_id'])
        old = self.cli('A', 'me')['credential_id']
        bearer = self.bearer()
        secret, out = self.root / 'mem', self.root / 'out'
        self.cli('A', 'memory-keygen', secret)
        mid = self.cli('A', 'save-memory', secret, self.root / 'sealed', body=b'private')['memory_id']
        receipt = self.cli('new', 'recover', offline)
        self.assertEqual(receipt['revoked_credential_id'], old)
        self.assertEqual(self.request(bearer, 'me')[0], 401)
        self.cli('A', 'me', error='unauthorized')
        self.cli('other', 'recover', offline, error='unauthorized')
        self.assertEqual(self.cli('new', 'me'), before | dict(credential_id=receipt['credential_id']))
        self.assertEqual(self.cli('new', 'wallet')['available_g'], 1000)
        recipients = {m.recipient.private_bytes_raw() for m in
                      (self.member, Member.load(offline), Member.load(self.root / 'new' / 'member.key'))}
        self.assertEqual(len(recipients), 3)
        self.cli('new', 'memory-keygen', self.root / 'wrong')
        self.cli('new', 'read-memory', mid, self.root / 'wrong', out, error='memory_auth_failed')
        self.cli('new', 'read-memory', mid, secret, out)
        self.assertEqual(out.read_bytes(), b'private')
        self.stop()
        self.start(self.guild)
        self.assertEqual(receipt, self.cli('new', 'recover', offline))
        self.cli('A', 'me', error='unauthorized')
        second = self.cli('new', 'enroll-recovery', self.root / 'second')
        self.cli('new', 'revoke-recovery', second['recovery_id'], '--key', 'withdraw')
        self.cli('lost', 'recover', self.root / 'second', error='unauthorized')
        self.cli('new', 'enroll-recovery', self.root / 'second', error='credential_used')
        self.inspect(self.guild)

    def test_signed_fingerprint_without_matching_candidate_is_not_enough(self):
        me = self.cli('A', 'me')
        fields = dict(credential_id=me['credential_id'], new_key_hash=Member.generate().handle)
        for wrong in ({}, {'candidate_proof': self.proof('A', 'rotate', fields, 'k')}):
            data = fields | wrong
            proof = self.proof('A', 'rotate', data, 'k')
            self.assertEqual(self.request(proof, 'rotate', data, **{'Idempotency-Key': 'k'})[0], 401)
        self.assertEqual(self.cli('A', 'me'), me)

    def test_existing_sessions_observe_duty_transfer_and_outstanding_invites_die(self):
        self.cli('A', 'invite', self.root / 'join')
        b = self.cli('B', 'join', '', self.root / 'join')['member_id']
        self.cli('A', 'invite', self.root / 'stale')
        a_session, b_session = self.bearer(), self.bearer('B')
        self.cli('A', 'set-duty', 'invite', b, '--key', 'transfer')
        self.assertEqual(self.request(a_session, 'invites', {'before': 0})[0], 403)
        self.assertEqual(self.request(b_session, 'invites', {'before': 0})[0], 200)
        self.cli('B', 'set-duty', 'budget', b, '--key', 'denied', error='forbidden')
        self.cli('A', 'set-duty', 'admin', b, '--key', 'leave')
        self.cli('A', 'set-duty', 'invite', self.joined['member_id'], '--key', 'takeback', error='forbidden')
        self.cli('B', 'set-duty', 'invite', self.joined['member_id'], '--key', 'return')
        self.cli('C', 'join', '', self.root / 'stale', error='invalid_invite')
        self.assertIsNone(self.cli('A', 'me')['invited_by'])
        self.inspect(self.guild)

    def test_sessions_recheck_role_rotation_and_restart(self):
        invitation = self.root / 'B.invite'
        self.cli('A', 'invite', invitation)
        joined = self.cli('B', 'join', 'B', invitation)
        a, b = self.bearer(), self.bearer('B')
        self.assertEqual(self.request(b, 'me')[1]['member_id'], joined['member_id'])
        self.assertEqual(self.request(b, 'invites', {'before': 0})[0], 403)
        data = {'before': 0, 'read_session': True}
        status, result = self.request(self.proof('B', 'invites', data), 'invites', data)
        self.assertEqual(status, 403)
        self.assertNotIn('access_token', result)
        self.cli('A', 'rotate', '--credential-id', self.cli('A', 'me')['credential_id'])
        self.assertEqual(self.request(a, 'wallet')[0], 401)
        self.assertEqual(self.request(b, 'wallet')[0], 200)
        self.stop()
        self.start(self.guild)
        self.assertEqual(self.request(b, 'wallet')[1]['error'], 'invalid_token')
        self.assertEqual(self.request(self.bearer(), 'wallet')[0], 200)

    def test_locked_rotation_preserves_recipient_and_extensions(self):
        path = self.root / 'private.key'
        self.member.extensions['future'] = {'tag': '测试'}
        self.member.passphrase = 'synthetic phrase'
        self.member.save(path)
        self.assertNotIn('private_key', path.read_text())
        with self.assertRaises(ValueError):
            Member.load(path, 'wrong')
        old = self.cli('A', 'me')['credential_id']
        with patch('yonder.identity.getpass', return_value=self.member.passphrase):
            status, result = cli.run(dict(home=self.root, member_file=path, port=None, action='rotate', credential_id=old))
        self.assertEqual(status, 200)
        self.assertNotEqual(result['credential_id'], old)
        self.cli('A', 'me', error='unauthorized')
        replacement = Member.load(path, self.member.passphrase)
        self.assertNotEqual(replacement.handle, self.member.handle)
        self.assertEqual(replacement.binding(), self.member.binding())
        self.assertEqual(replacement.extensions, self.member.extensions)

    def test_damaged_container_fails_before_network(self):
        original = json.loads(self.file.read_bytes())
        for change in ({'version': 2}, {'identity': {}}, {'extensions': {}},
                       {'extensions': {'connection': {'origin': 'https://example.invalid'}}},
                       {'binding': 'corrupt'}, {'encryption': original['identity']}):
            self.file.write_bytes(encode(original | change))
            with self.assertRaises(ValueError), patch('yonder.client_rpc.request') as send:
                cli.run(dict(home=self.file.parent, port=None, action='me'))
            send.assert_not_called()
        if os.name == 'posix':
            self.file.write_bytes(encode(original))
            self.file.chmod(0o644)
            with self.assertRaises(ValueError):
                Member.load(self.file)


class SessionPool(unittest.TestCase):
    def test_fixed_expiry_and_capacity_isolation(self):
        pool = ReadSessions()
        with patch('yonder.sessions.monotonic', return_value=10) as now, \
                patch('yonder.sessions.MAX_SESSIONS', 2), patch('yonder.sessions.PER_KEY', 1):
            first = pool.issue('a')['access_token']
            self.assertNotIn(first, repr(pool.entries))
            other = pool.issue('b')['access_token']
            self.assertEqual(pool.issue('c'), {})
            now.return_value += 1
            replacement = pool.issue('a')['access_token']
            self.assertIsNone(pool.resolve(first))
            now.return_value = 10 + TTL - 1
            self.assertEqual(pool.resolve(other), 'b')
            now.return_value += 1
            self.assertIsNone(pool.resolve(other))
            self.assertEqual(pool.resolve(replacement), 'a')
            now.return_value += 1
            self.assertIn('access_token', pool.issue('c'))
            self.assertEqual(len(pool.entries), 1)
