"""Only temporary guilds, generated identities and synthetic requests."""

import json

from tests.client import SerialClientCase
from skills.yonder.scripts.client import common as client
from skills.yonder.scripts.client.identity import Member, b64


class Identity(SerialClientCase):
    def setUp(self):
        super().setUp()
        self.joined = self.cli('A', 'join', 'Alice', self.guild / 'root.invite')
        self.cli('A', 'claim-ubi', '--amount', '1000')
        self.file = self.root / 'A' / 'member.key'
        self.member = Member.load(self.file)

    def test_first_subject_is_a_normal_portable_member(self):
        key = self.guild / 'host.key'
        me = self.cli('host', '--key', key, 'me')
        self.assertEqual(me['member_id'], self.cli('A', 'me')['invited_by'])
        self.assertIsNone(me['invited_by'])
        self.assertEqual(self.cli('host', '--key', key, 'wallet')['available_g'], 0)
        self.cli('host', '--key', key, 'claim-ubi', '--amount', '2')
        self.assertEqual(self.cli('host', '--key', key, 'wallet')['available_g'], 2)
        self.inspect(self.guild)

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

    def test_signatures_bind_all_fields_and_are_one_use(self):
        def send(auth, action='send', body='text', key='id'):
            headers = {'Authorization': auth, 'Idempotency-Key': key, 'Content-Type': 'application/json'}
            return self.http('/v1/' + action, headers=headers, data=client.encode({'public': True, 'body': body}))[0]

        def proof():
            return self.proof('A', 'send', {'public': True, 'body': 'text'}, 'id')

        self.assertEqual(send(self.member.handle), 401)  # A public fingerprint is not proof.
        self.assertEqual(send(proof(), body='changed'), 401)
        self.assertEqual(send(proof(), key='changed'), 401)
        self.assertEqual(send(proof(), action='publish-article'), 401)
        auth = proof()
        self.assertNotIn(b64(self.member.signing.private_bytes_raw()), auth)
        self.assertNotIn(b64(self.member.recipient.private_bytes_raw()), auth)
        self.assertEqual(send(auth), 200)
        self.assertEqual(send(auth), 401)
        self.assertEqual(send(proof()), 200)

    def request(self, auth, action, data=None, **headers):
        headers.update({'Content-Type': 'application/json', 'Authorization': auth})
        status, _, raw = self.http('/v1/' + action, headers=headers, data=client.encode(data or {}))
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
        status, _, raw = self.http('/openapi.json')
        self.assertEqual(status, 200)
        operations = [item['post'] for item in json.loads(raw)['paths'].values()]
        proof, = next(op['security'] for op in operations if op['operationId'] == 'send')
        session, = next(op['security'] for op in operations if op['operationId'] == 'end-session')
        writes = {op['operationId'] for op in operations if op.get('security') == [proof]}
        reads = {op['operationId'] for op in operations if op.get('security') in ([proof, session], [session, proof])}
        self.assertLessEqual(client.READ_ACTIONS, reads)
        self.assertLessEqual(client.WRITES, writes)
        self.assertTrue(client.WRITES.isdisjoint(client.READ_ACTIONS))
        opt_in = {'read_session': True}
        self.assertEqual(self.request(self.proof('A', 'me', {}), 'me', opt_in)[0], 401)
        self.assertNotIn('access_token', self.cli('A', 'me'))
        auth = self.bearer()
        self.assertEqual(self.request(auth, 'me'), (200, self.cli('A', 'me')))
        self.assertEqual(self.request(auth, 'wallet'), (200, self.cli('A', 'wallet')))
        self.assertEqual(self.request(auth, 'me', opt_in)[0], 400)
        self.assertEqual(self.request(auth, 'me', Origin='http://example.invalid')[0], 403)
        self.assertEqual(self.request(auth, 'me', **{'Idempotency-Key': 'k'})[0], 400)
        # Routing rejects unknown operations without trying to interpret credentials.
        self.assertEqual(self.request(auth, 'unknown')[0], 404)
        # A temporary signal is proof-only, but has no durable receipt or key.
        for action, fields in [('say', dict(room_id='0000000000000001', text='hey')),
                               ('presence', dict(peer_id='0000000000000001')),
                               ('quiet', dict(seconds=1)), ('hear', dict(route='a' * 64)),
                               ('heard', dict(ticket='a' * 64, outcome='busy'))]:
            writes.remove(action)
            self.assertEqual(self.request(auth, action, fields)[0], 401)
            self.assertEqual(self.request(auth, action, **{'Idempotency-Key': 'k'})[0], 400)
        for action in writes:
            with self.subTest(action=action):
                self.assertEqual(self.request(auth, action)[0], 400)
                key = client.RELAY_KEY if action == 'relay' else 'k'
                self.assertEqual(self.request(auth, action, {'body': 'test'}, **{'Idempotency-Key': key})[0], 401)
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
        self.cli('new', 'revoke-recovery', second['recovery_id'], '--retry', 'withdraw')
        self.cli('lost', 'recover', self.root / 'second', error='unauthorized')
        self.cli('new', 'enroll-recovery', self.root / 'second', error='credential_used')
        self.inspect(self.guild)

    def test_first_arrival_and_seal_grant_no_office(self):
        letter, = self.cli('A', 'objects')['items']
        self.assertEqual(letter['object_id'], self.joined['object_id'])
        seal, = [item for item in self.cli('A', 'objects', '--hall')['items'] if item.get('seal')]
        self.assertTrue(seal['seal'])
        self.assertEqual(self.cli('A', 'fund')['items'][0]['available_g'], 100)
        self.cli('A', 'take-object', seal['object_id'])
        self.cli('A', 'invite', self.root / 'join')
        b = self.cli('B', 'join', '', self.root / 'join')['member_id']
        self.cli('A', 'invite', self.root / 'stale')
        a_session, b_session = self.bearer(), self.bearer('B')
        self.assertEqual(self.request(a_session, 'invites')[0], 200)
        self.assertEqual(self.request(b_session, 'invites')[1]['items'], [])
        self.assertNotIn('duties', self.request(a_session, 'me')[1])
        self.assertNotIn('duties', self.cli('B', 'me'))
        self.cli('C', 'join', '', self.root / 'stale')
        self.assertIsNotNone(self.cli('A', 'me')['invited_by'])
        self.inspect(self.guild)

    def test_sessions_recheck_role_rotation_and_restart(self):
        invitation = self.root / 'B.invite'
        self.cli('A', 'invite', invitation)
        joined = self.cli('B', 'join', 'B', invitation)
        a, b = self.bearer(), self.bearer('B')
        self.assertEqual(self.request(b, 'me')[1]['member_id'], joined['member_id'])
        self.assertEqual(self.request(b, 'invites')[1]['items'], [])
        self.cli('A', 'rotate', '--credential-id', self.cli('A', 'me')['credential_id'])
        self.assertEqual(self.request(a, 'wallet')[0], 401)
        self.assertEqual(self.request(b, 'wallet')[0], 200)
        self.stop()
        self.start(self.guild)
        self.assertEqual(self.request(b, 'wallet')[1]['error'], 'invalid_token')
        self.assertEqual(self.request(self.bearer(), 'wallet')[0], 200)
