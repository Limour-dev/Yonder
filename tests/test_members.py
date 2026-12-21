"""Member request boundaries and atomic changes without a transport or real clock."""

import unittest
from unittest.mock import patch

from tests.guild import GuildTest, key_hash
from yonder import dashboard, members, moderation, names
from yonder.common import deadline_after, digest
from yonder.domains import BY_ACTION
from yonder.parameters import PAGE_SIZE
from yonder.store import Problem
from yonder.validation import validate


class MemberParameters(unittest.TestCase):
    def test_owned_shapes_and_optional_fields(self):
        for owner in (members, names, moderation, dashboard):
            for action in owner.FIELDS:
                self.assertIs(BY_ACTION[action], owner)
        for limit in (0, PAGE_SIZE):
            data = dict(chat_limit=limit, skip_tasks=True)
            self.assertEqual(validate('lobby', data, ''), data)
        for action in ('reports', 'restrictions', 'invites'):
            data = dict(before=0, with_account=True)
            self.assertEqual(validate(action, data, ''), data)
        invite = '-'.join(['ABCD'] * 5)
        self.assertEqual(validate('join', dict(name='', invite=invite), 'key')['name'], '')
        rotation = dict(credential_id='7fffffffffffffff', new_key_hash='a' * 64)
        self.assertEqual(validate('rotate', rotation, 'k')['credential_id'], 2**63 - 1)

    def test_reject_before_authentication(self):
        for action, data, code in (
                ('lobby', dict(chat_limit=PAGE_SIZE + 1), 'invalid_integer'),
                ('lobby', dict(chat_limit=False), 'invalid_integer'),
                ('lobby', dict(skip_tasks=False), 'invalid_fields'),
                ('me', dict(with_account=True), 'invalid_fields'),
                ('reports', dict(before=0, with_account=1), 'invalid_fields'),
                ('revoke-invite', dict(invite_id='0' * 16), 'invalid_text'),
                ('join', dict(invite='bad'), 'invalid_invite'),
                ('lease-name', dict(name=''), 'invalid_text'),
                ('revoke-recovery', dict(recovery_id='8' * 16), 'invalid_text')):
            with self.subTest(action=action, data=data), self.assertRaises(Problem) as error:
                validate(action, data, 'key')
            self.assertEqual(error.exception.code, code)


class Membership(GuildTest):
    def enroll(self):
        me = self.read(self.a, 'me')
        binding = {k: me[k] for k in ('node_id', 'guild_id', 'member_id')}
        data = binding | {'new_key_hash': self.c}
        return binding, self.call(self.a, 'enroll-recovery', data)['recovery_id']

    def test_only_me_discloses_credentials_even_during_revocation(self):
        binding, recovery = self.enroll()
        before = self.read(self.a, 'me')
        self.assertEqual(before['recovery_id'], recovery)
        identity = names.identity

        def revoke_during_read(*args):
            self.call(self.a, 'revoke-recovery', dict(recovery_id=recovery))
            return identity(*args)

        for action in ('invites', 'reports', 'restrictions', 'history'):
            header = self.read(self.a, action, before=0, with_account=True)['account']
            self.assertEqual(header['member_id'], binding['member_id'])
            self.assertFalse({'credential_id', 'recovery_id'} & header.keys())
        lobby = self.read(self.a, 'lobby', skip_tasks=True, chat_limit=0)
        self.assertFalse({'tasks', 'credential_id', 'recovery_id'} & lobby.keys())
        with patch.object(names, 'identity', revoke_during_read):
            self.assertEqual(self.read(self.a, 'me'), before)
        self.assertNotIn('recovery_id', self.read(self.a, 'me'))
        self.reject('credential_used', self.a, 'enroll-recovery', binding | {'new_key_hash': self.c})

    def test_recovery_and_revocation_have_one_winner(self):
        binding, recovery = self.enroll()
        replacement = key_hash()
        request = binding | {'new_key_hash': replacement}
        revoke = dict(recovery_id=recovery)
        self.reject('forbidden', self.c, 'recover', request | {'member_id': self.read(self.b, 'me')['member_id']})
        self.reject('credential_used', self.c, 'recover', binding | {'new_key_hash': self.b})
        self.assertEqual(self.read(self.a, 'me')['recovery_id'], recovery)
        results = self.race((self.a, 'revoke-recovery', revoke), (self.c, 'recover', request))
        self.assertEqual(results.count('unauthorized'), 1)
        winner, loser = (replacement, self.a) if results[0] == 'unauthorized' else (self.a, replacement)
        self.assertEqual(self.read(winner, 'me')['member_id'], binding['member_id'])
        self.assertNotIn('recovery_id', self.read(winner, 'me'))
        self.reject('unauthorized', loser, 'me')
        self.reject('unauthorized', self.c, 'recover', request)
        self.assert_ledger(2000)

    def test_invite_authority_rechecked_before_replay_and_header(self):
        data = {'invite_hash': digest('unpublished')}
        self.call(self.a, 'invite', data)
        member = self.read(self.b, 'me')['member_id']
        self.call(self.a, 'set-duty', dict(duty='invite', member_id=member))
        self.reject('forbidden', self.a, 'invite', data)
        self.reject('forbidden', self.a, 'invites', dict(before=0, with_account=True))
        page = self.read(self.b, 'invites', before=0, with_account=True)
        self.assertEqual(page['items'], [])
        self.assertEqual(page['account']['duties']['invite'], member)

    def test_restriction_and_header_share_the_same_expiry_boundary(self):
        self.appoint_appeals()
        subject = self.call(self.c, 'join', self.invitation())['member_id']
        report = self.call(self.b, 'report', dict(member_id=subject, body='test'))
        self.call(self.a, 'restrict', dict(report_id=report['report_id'], scope='social', duration_seconds=1, body='test'))
        self.reject('restricted', self.c, 'chat', dict(body='test'))
        self.assertTrue(self.read(self.c, 'restrictions', before=0, with_account=True)['items'][0]['active'])
        self.now = deadline_after(self.now, 1)
        page = self.read(self.c, 'restrictions', before=0, with_account=True)
        self.assertFalse(page['items'][0]['active'])
        self.assertEqual(page['account']['member_id'], subject)
        self.call(self.c, 'chat', dict(body='test'))
