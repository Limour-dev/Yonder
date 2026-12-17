from datetime import datetime, timedelta

from tests.client import ClientCase
from tests.guild import GuildTest, NOW, POST


def day(n, millis=0):
    stamp = datetime.fromisoformat(NOW) + timedelta(days=n, milliseconds=millis)
    return stamp.isoformat(timespec='milliseconds')


class Names(GuildTest):
    def test_renewal_reminder_tracks_current_lease(self):
        def reminder():
            lease = self.call(self.a, 'me')['name_lease']
            return lease['reminder'], lease['can_renew']

        self.now = day(23, -1)
        self.assertEqual(reminder(), (None, False))
        self.now = day(23)
        self.assertEqual(reminder(), ('renewal_open', True))
        self.now = day(29, -1)
        self.assertEqual(reminder(), ('renewal_open', True))
        self.now = day(29)
        self.assertEqual(reminder(), ('expires_soon', True))
        lease = self.call(self.a, 'me')['name_lease']['lease_id']
        self.call(self.a, 'renew-name', dict(lease_id=lease))
        self.assertEqual(reminder(), (None, False))
        self.now = day(60)
        self.assertIsNone(self.call(self.a, 'me')['name_lease'])
        self.assert_ledger(2000)

    def test_join_rejected_name_does_not_consume_invite_or_issue_grant(self):
        invite = self.invitation()
        self.reject('name_taken', self.c, 'join', invite | {'name': ' ＳaＭＥ '})
        self.reject('unauthorized', self.c, 'me')
        self.assert_ledger(2000)
        joined = self.call(self.c, 'join', invite | {'name': ''})
        self.assertEqual(joined['name'], joined['member_id'])
        self.assertIsNone(self.call(self.c, 'me')['name_lease'])
        for name in (joined['member_id'].upper(), 'sa\u200bme', '远\ufe0f方', 'x\ny'):
            self.reject('invalid_name', self.c, 'lease-name', {'name': name})
        self.assert_ledger(3000)

    def test_priority_only_owner_one_extension_no_lost_days(self):
        lease = self.call(self.a, 'me')['name_lease']
        self.assertEqual(lease['expires_at'], day(30))
        self.assertEqual(lease['renew_from'], day(23))
        data = dict(lease_id=lease['lease_id'])
        self.now = day(23, -1)
        self.reject('too_early', self.a, 'renew-name', data)
        self.now = day(23)
        self.assertTrue(self.call(self.a, 'me')['name_lease']['can_renew'])
        self.reject('lease_changed', self.b, 'renew-name', data)
        self.reject('name_taken', self.b, 'lease-name', {'name': 'Same'})
        results = self.race(*[(self.a, 'renew-name', data, str(i)) for i in range(3)])
        self.assertEqual(results.count('lease_changed'), 2)
        i = next(i for i, r in enumerate(results) if isinstance(r, dict))
        self.now = day(30)
        self.assertEqual(results[i], self.call(self.a, 'renew-name', data, str(i)))
        self.assertEqual(self.call(self.a, 'me')['name_lease']['expires_at'], day(60))
        self.assertEqual(self.call(self.a, 'wallet')['available_g'], 1000)

    def test_expiry_without_scan_unique_reassignment_does_not_move_contract(self):
        me = self.call(self.a, 'me')
        self.call(self.c, 'join', self.invitation())
        self.now = day(29)  # The open commission spans the nickname change.
        task = self.call(self.a, 'post', POST)['task_id']
        self.now = day(30, -1)
        self.reject('name_taken', self.b, 'lease-name', {'name': 'same'})
        self.now = day(30)
        self.assertEqual(self.call(self.a, 'me')['name'], me['member_id'])
        self.reject('lease_changed', self.a, 'renew-name',
                    dict(lease_id=me['name_lease']['lease_id']))
        b, c = self.race((self.b, 'lease-name', {'name': 'same'}), (self.c, 'lease-name', {'name': 'SAME'}))
        self.assertEqual([b, c].count('name_taken'), 1)
        winner = self.c if b == 'name_taken' else self.b
        ref = dict(task_id=task)
        taken = self.call(winner, 'take', ref | {'version': 1})
        result = self.call(winner, 'show', ref)
        self.assertEqual(result['publisher_name'], me['member_id'])
        self.assertEqual(result['worker_name'].lower(), 'same')
        attempt = {'attempt_id': taken['attempt_id']}
        self.call(winner, 'submit', attempt | {'body': 'ok'})
        self.reject('forbidden', winner, 'accept', attempt)
        self.call(self.a, 'accept', attempt)
        self.assert_ledger(3000)

    def test_release_bound_to_current_lease(self):
        ref = {'lease_id': self.call(self.a, 'me')['name_lease']['lease_id']}
        self.reject('lease_changed', self.b, 'release-name', ref)
        self.reject('lease_changed', self.a, 'lease-name', {'name': 'Other'})
        release = self.call(self.a, 'release-name', ref)
        self.call(self.a, 'lease-name', {'name': 'New  Name'})
        self.assertEqual(self.call(self.a, 'release-name', ref), release)
        self.reject('lease_changed', self.a, 'release-name', ref, 'again')
        self.reject('name_taken', self.b, 'lease-name', {'name': 'new name'})
        self.assertEqual(self.call(self.a, 'me')['name'], 'New Name')


class NameCLI(ClientCase):
    def test_id_only_join_and_free_lease(self):
        joined = self.cli('A', 'join', body=(self.guild / 'root.invite').read_bytes())
        self.assertEqual(joined['name'], joined['member_id'])
        leased = self.cli('A', 'lease-name', '小星', '--key', 'get')['name_lease']
        self.cli('A', 'renew-name', leased['lease_id'], '--key', 'next', error='too_early')
        self.cli('A', 'release-name', leased['lease_id'], '--key', 'drop')
        self.assertEqual(self.cli('A', 'me')['name'], joined['member_id'])
