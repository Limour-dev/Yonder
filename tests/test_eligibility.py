from tests.contracts import DURATION, at
from tests.guild import GuildTest, POST, key_hash
from yonder.snapshots import backup
from yonder.store import connect


class Eligibility(GuildTest):
    def setUp(self):
        super().setUp()
        self.a_id = self.call(self.a, 'me')['member_id']
        self.b_id = self.call(self.b, 'me')['member_id']
        self.c_id = self.call(self.c, 'join', self.invitation())['member_id']
        self.target = {'target_member_id': self.b_id}

    def test_bad_filters_never_fund_a_task(self):
        for ids in (None, self.c_id, [], [None], [[]], ['bad'], ['7' * 16], [self.a_id],
                    [self.c_id] * 2, [self.c_id, self.b_id], [f'{n:032x}' for n in range(65)]):
            self.reject('invalid_fields', self.a, 'post', POST | {'excluded_member_ids': ids})
        for target in (self.a_id, '7' * 16):
            self.reject('invalid_fields', self.a, 'post', POST | {'target_member_id': target})
        self.reject('invalid_text', self.a, 'post', POST | {'target_member_id': 'same'})
        self.reject('invalid_fields', self.a, 'post', POST | self.target | {'excluded_member_ids': [self.b_id]})
        self.reject('invalid_fields', self.a, 'post', POST | {'priority_seconds': 60})
        for value in (True, 0, -1, 1.5, 2**31):
            self.reject('invalid_integer', self.a, 'post', POST | self.target | {'priority_seconds': value})
        self.assertEqual(self.call(self.a, 'list', {'before': 0})['items'], [])
        self.assertEqual(self.call(self.a, 'wallet')['available_g'], 1000)
        self.assert_ledger(3000)

    def test_only_target_even_after_reopen_and_restore(self):
        data = POST | DURATION | self.target
        post = self.call(self.a, 'post', data)
        task = {'task_id': post['task_id']}
        take = task | DURATION | {'version': 1}
        self.reject('invalid_fields', self.c, 'take', take | self.target)
        self.reject('idempotency_conflict', self.a, 'post', POST | DURATION)
        self.assertNotIn(self.b_id, str(self.call(self.c, 'show', task)))
        self.assertNotIn(self.b_id, str(self.call(self.c, 'list', {'before': 0})))
        results = self.race(*[(actor, 'take', take) for actor in (self.a, self.b, self.c, self.b)])
        self.assertEqual(results[::2], ['forbidden', 'forbidden'])
        self.assertEqual(results[1], results[3])
        self.assertFalse(self.call(self.b, 'show', task)['eligible_to_take'])
        self.now = at(600)
        self.assertEqual(self.call(None, 'scan'), 1)
        snapshot = self.path.parent / 'snapshot'
        backup(self.path, snapshot)
        self.path = snapshot
        self.assertEqual(self.call(self.b, 'take', take), results[1])
        self.assertEqual(self.call(self.a, 'post', data), post)
        # A late timeout scan does not give the target a fresh week.
        retry = take | {'version': 2}
        self.now = at(60 + 7 * 86400, -1)
        self.assertTrue(self.call(self.b, 'show', task)['eligible_to_take'])
        self.reject('forbidden', self.c, 'take', retry)
        self.now = at(60 + 7 * 86400)
        self.assertFalse(self.read(self.b, 'opportunities', before=0)['items'])
        self.reject('expired', self.b, 'take', retry, 'again')
        self.assertEqual(self.call(self.a, 'wallet')['escrow_g'], 500)
        self.now = at(365 * 86400)
        self.assertEqual(self.call(None, 'scan'), 1)
        self.reject('state_changed', self.a, 'cancel', task | {'version': 2})
        self.reject('state_changed', self.c, 'sponsor', task | dict(version=2, amount_g=1))
        self.assertEqual(self.call(self.a, 'wallet')['escrow_g'], 0)
        self.assertEqual(self.call(self.b, 'wallet')['available_g'], 1000)
        self.assertEqual(self.call(self.a, 'show', task)['state'], 'cancelled')
        self.assert_ledger(3000)

    def test_publication_and_priority_decline_bound_the_next_request(self):
        self.now = at(10)
        post = self.call(self.a, 'post', POST | self.target | dict(priority_seconds=90))
        task = dict(task_id=post['task_id'])
        first = task | dict(version=1)
        self.now = at(10, -1)
        self.reject('clock_error', self.b, 'decline-priority', first)
        self.reject('clock_error', self.b, 'take', first)
        self.reject('clock_error', self.a, 'cancel', first)
        self.assertFalse(self.read(self.b, 'show', **task)['can_decline_priority'])
        self.assertFalse(self.read(self.a, 'postings', before=0)['items'][0]['can_cancel'])
        self.assertFalse(self.read(self.b, 'list', before=0)['items'])
        self.assertFalse(self.read(self.b, 'opportunities', before=0)['items'])
        self.now = at(20)
        self.call(self.b, 'decline-priority', first)
        second = task | dict(version=2)
        self.now = at(20, -1)
        self.reject('clock_error', self.c, 'take', second)
        self.reject('clock_error', self.a, 'cancel', second)
        self.now = at(20)
        self.call(self.c, 'take', second)
        self.assert_ledger(3000)

    def test_priority_is_from_publication_not_reopen_and_exclusion_persists(self):
        d = key_hash()
        d_id = self.call(d, 'join', self.invitation())['member_id']
        options = DURATION
        data = POST | options | self.target | {'priority_seconds': 90, 'excluded_member_ids': [d_id]}
        task = {'task_id': self.call(self.a, 'post', data)['task_id']}
        take = task | options | {'version': 1}
        self.now = at(10)
        claim = self.call(self.b, 'take', take)
        self.assertEqual(claim['deadline_at'], at(70))
        self.now = at(40)
        self.call(self.b, 'abandon', {'attempt_id': claim['attempt_id'], 'body': 'private'})
        take['version'] = 2
        self.now = at(90, -1)
        self.assertFalse(self.call(self.c, 'list', {'before': 0})['items'])
        self.reject('forbidden', self.c, 'take', take)
        snapshot = self.path.parent / 'before-expiry'
        backup(self.path, snapshot)
        self.path = snapshot
        self.now = at(90)
        for actor, allowed in ((self.a, False), (self.b, True), (self.c, True), (d, False)):
            row = self.call(actor, 'show', task)
            self.assertEqual(row['eligible_to_take'], allowed)
            self.assertEqual(row['terms']['priority_until'], at(90))
            self.assertEqual('member_filter' in row['terms'], actor == self.a)
            items = self.call(actor, 'list', {'before': 0})['items']
            self.assertEqual([item['eligible_to_take'] for item in items], [True] if allowed else [])
            self.assertNotIn(d_id, str(items))
        self.reject('state_changed', self.c, 'sponsor', task | dict(version=2, amount_g=1))
        self.reject('forbidden', d, 'take', take)
        self.reject('state_changed', self.c, 'take', take | {'version': 1})
        result = self.call(self.c, 'take', take)
        self.assertEqual((result['deadline_at'], result['reward_g']), (at(150), 500))
        self.assertEqual(self.call(self.c, 'failures', task | {'before': 0})['items'], [])
        self.now = at(150)
        self.assertEqual(self.call(None, 'scan'), 1)
        self.reject('forbidden', d, 'take', take | {'version': 3})
        self.assertTrue(self.call(self.c, 'show', task)['eligible_to_take'])
        self.assertEqual(self.call(d, 'wallet')['available_g'], 1000)
        self.assert_ledger(4000)

    def test_decline_requires_live_priority_and_current_target(self):
        for key, restrictions in [('plain', {}), ('permanent', self.target),
                                  ('except', {'excluded_member_ids': [self.c_id]})]:
            post = self.call(self.a, 'post', POST | restrictions | {'reward_g': 10}, key)
            task = {'task_id': post['task_id']}
            self.assertFalse(self.call(self.b, 'show', task)['can_decline_priority'])
            self.reject('forbidden', self.b, 'decline-priority', task | {'version': 1})
            if key == 'permanent':
                self.reject('forbidden', self.c, 'take', task | {'version': 1})
        post = self.call(self.a, 'post', POST | self.target | {'priority_seconds': 60})
        task = {'task_id': post['task_id']}
        request = task | {'version': 1}
        for actor in (self.a, self.c):
            self.assertFalse(self.call(actor, 'show', task)['can_decline_priority'])
            self.reject('forbidden', actor, 'decline-priority', request)
        self.reject('invalid_fields', self.c, 'decline-priority', request | self.target)
        self.reject('invalid_key', self.b, 'decline-priority', request, '')
        self.reject('state_changed', self.b, 'decline-priority', task | {'version': 2})
        self.now = at(60, -1)
        self.assertTrue(self.call(self.b, 'show', task)['can_decline_priority'])
        self.reject('forbidden', self.c, 'take', request)
        self.now = at(60)
        self.assertFalse(self.call(self.b, 'show', task)['can_decline_priority'])
        self.reject('state_changed', self.b, 'decline-priority', request)
        self.call(self.c, 'take', request)
        self.assert_ledger(3000)

    def test_decline_and_take_same_version_have_one_winner(self):
        post = self.call(self.a, 'post', POST | self.target | {'priority_seconds': 600})
        task = {'task_id': post['task_id']}
        request = task | {'version': 1}
        decline, take = self.race((self.b, 'decline-priority', request), (self.b, 'take', request))
        self.assertEqual([decline, take].count('state_changed'), 1)
        if take == 'state_changed':
            row = self.call(self.c, 'show', task)
            self.assertEqual((row['state'], row['version'], row['eligible_to_take']), ('open', 2, True))
            self.assertEqual(self.call(self.b, 'wallet')['escrow_g'], 0)
        else:
            self.reject('not_found', self.c, 'show', task)
            row = self.call(self.a, 'show', task)
            self.assertEqual((row['state'], row['version'], row['worker']), ('working', 1, self.b_id))
            self.assertEqual(self.call(self.b, 'wallet')['escrow_g'], 100)
        self.assert_ledger(3000)

    def test_decline_survives_reopens_and_snapshot_without_changing_exclusions(self):
        d = key_hash()
        d_id = self.call(d, 'join', self.invitation())['member_id']
        options = DURATION
        data = POST | options | self.target | {'priority_seconds': 600, 'excluded_member_ids': [d_id]}
        task = {'task_id': self.call(self.a, 'post', data)['task_id']}
        first = task | {'version': 1}
        self.now = at(1)
        decline = (self.b, 'decline-priority', first)
        receipt, retry = self.race(decline, decline)
        self.assertEqual(receipt, retry)
        self.assertEqual((receipt['version'], receipt['priority_declined_at']), (2, at(1)))
        second = task | {'version': 2}
        self.reject('idempotency_conflict', self.b, 'decline-priority', second)
        self.reject('state_changed', self.b, 'decline-priority', second, 'again')
        self.reject('state_changed', self.b, 'take', first | options)
        with connect(self.path) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM attempts').fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM transfers WHERE kind!=4").fetchone()[0], 1)
        self.assertEqual(self.call(self.a, 'wallet')['escrow_g'], 500)
        self.assertEqual(self.call(self.b, 'wallet')['available_g'], 1000)
        self.reject('forbidden', d, 'take', second | options)
        self.reject('forbidden', self.a, 'take', second | options)
        claim = self.call(self.c, 'take', second | options)
        self.now = at(31)
        self.call(self.c, 'abandon', {'attempt_id': claim['attempt_id'], 'body': 'private'})
        self.call(self.b, 'take', task | options | {'version': 3})
        self.now = at(91)
        self.assertEqual(self.call(None, 'scan'), 1)
        snapshot = self.path.parent / 'snapshot'
        backup(self.path, snapshot)
        self.path = snapshot
        self.assertEqual(self.call(*decline), receipt)
        self.assertFalse(self.call(self.b, 'show', task)['can_decline_priority'])
        row = self.call(self.c, 'show', task)
        self.assertEqual((row['version'], row['reward_g'], row['eligible_to_take']), (4, 500, True))
        self.assertEqual(row['terms']['priority_until'], at(600))
        self.assertEqual(row['terms']['priority_declined_at'], at(1))
        self.assertNotIn(self.b_id, str(row))
        self.assertNotIn(d_id, str(row))
        self.assertFalse(self.call(d, 'list', {'before': 0})['items'])
        self.reject('state_changed', self.c, 'sponsor', task | dict(version=4, amount_g=1))
        self.reject('forbidden', d, 'take', task | options | {'version': 4})
        self.assert_ledger(4000)

    def test_stale_decline_cannot_open_a_reopened_job(self):
        post = self.call(self.a, 'post', POST | DURATION | self.target | {'priority_seconds': 600})
        task = {'task_id': post['task_id']}
        first = task | {'version': 1}
        self.call(self.b, 'take', first | DURATION)
        self.reject('state_changed', self.b, 'decline-priority', first)
        self.now = at(60)
        self.assertEqual(self.call(None, 'scan'), 1)
        self.reject('state_changed', self.b, 'decline-priority', first)
        self.reject('forbidden', self.c, 'take', task | DURATION | {'version': 2})
        self.call(self.b, 'decline-priority', task | {'version': 2})
        claim = self.call(self.c, 'take', task | DURATION | {'version': 3})
        self.assertEqual(claim['reward_g'], 500)
        self.assert_ledger(3000)

    def test_priority_expiry_does_not_displace_current_worker_or_unlock_deposit(self):
        post = self.call(self.a, 'post', POST | self.target | {'priority_seconds': 10})
        task = {'task_id': post['task_id']}
        take = task | {'version': 1}
        claim = self.call(self.b, 'take', take)
        self.now = at(10)
        self.reject('not_found', self.c, 'show', task)
        self.reject('state_changed', self.c, 'take', take)
        self.assertEqual(self.call(self.b, 'wallet')['escrow_g'], 100)
        ref = {'attempt_id': claim['attempt_id']}
        self.call(self.b, 'submit', ref | {'body': 'done'})
        self.call(self.a, 'accept', ref)
        self.assertEqual(self.call(self.b, 'wallet')['available_g'], 1500)
        self.assert_ledger(3000)

    def test_exclusion_is_local_and_child_can_set_its_own_rules(self):
        options = DURATION | {'allow_subcontract': True}
        post = self.call(self.a, 'post', POST | options | {'excluded_member_ids': [self.c_id]})
        take = options | {'task_id': post['task_id'], 'version': 1}
        self.reject('forbidden', self.c, 'take', take)
        claim = self.call(self.b, 'take', take)
        data = POST | {'parent_attempt_id': claim['attempt_id'], 'reward_g': 100}
        child = self.call(self.b, 'post', data)
        self.call(self.c, 'take', {'task_id': child['task_id'], 'version': 1})
        other = self.call(self.b, 'post', data | {'target_member_id': self.a_id}, 'restricted')
        restricted = {'task_id': other['task_id'], 'version': 1}
        self.reject('forbidden', self.c, 'take', restricted, 'new')
        self.call(self.a, 'take', restricted)
        self.assert_ledger(3000)
