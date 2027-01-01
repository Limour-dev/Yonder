"""Only temporary guilds, generated identities and synthetic HTTP requests."""

from tests.client import SerialClientCase
from skills.yonder.scripts.client import common as client
from skills.yonder.scripts.client.identity import Member, b64


class Identity(SerialClientCase):
    def setUp(self):
        super().setUp()
        self.cli('A', 'join', 'Alice', self.guild / 'root.invite')
        self.cli('A', 'claim-ubi', '--amount', '1000')
        self.file = self.root / 'A' / 'member.key'
        self.member = Member.load(self.file)

    def test_first_subject_is_a_normal_portable_member(self):
        key = self.guild / 'host.key'
        me = self.cli('host', '--key', key, 'me')
        self.assertEqual(me['member_id'], self.cli('A', 'me')['invited_by'])
        self.assertIsNone(me['invited_by'])
        self.assertEqual(self.cli('host', '--key', key, 'wallet')['available_g'], 953)
        self.cli('host', '--key', key, 'claim-ubi', '--amount', '2')
        self.assertEqual(self.cli('host', '--key', key, 'wallet')['available_g'], 955)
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
        self.assertFalse((state / 'cache/pages.sqlite3').exists())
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
        self.cli('B', 'join', 'B', invite)

    def test_signatures_bind_all_fields_and_are_one_use(self):
        def send(auth, action='send', body='text', key='id'):
            headers = {'Authorization': auth, 'Idempotency-Key': key, 'Content-Type': 'application/json'}
            return self.http('/v1/' + action, headers=headers, data=client.encode({'public': True, 'body': body}))[0]

        def proof():
            return self.proof('A', 'send', {'public': True, 'body': 'text'}, 'id')

        self.assertEqual(send(self.member.handle), 401)
        self.assertEqual(send(proof(), body='changed'), 401)
        self.assertEqual(send(proof(), key='changed'), 401)
        self.assertEqual(send(proof(), action='publish-article'), 401)
        auth = proof()
        self.assertNotIn(b64(self.member.signing.private_bytes_raw()), auth)
        self.assertNotIn(b64(self.member.recipient.private_bytes_raw()), auth)
        self.assertEqual(send(auth), 200)
        self.assertEqual(send(auth), 401)
