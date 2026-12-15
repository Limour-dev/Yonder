from tests.contracts import ContractCase, DURATION, OPTIONS, at
from tests.guild import POST


ALLOW = {'allow_subcontract': True}


class Subcontract(ContractCase):
    def start(self, options=DURATION):
        self.call(self.c, 'join', self.invitation())
        self.start_contract(options | ALLOW)
        self.link = {'parent_attempt_id': self.ref['attempt_id']}
        self.child = POST | self.link | {'reward_g': 200, 'deposit_g': 50}

    def test_worker_must_consent_before_locking_deposit(self):
        task = self.call(self.a, 'post', POST | DURATION | ALLOW)
        take = {'task_id': task['task_id'], 'version': 1} | DURATION
        self.reject('state_changed', self.b, 'take', take)
        self.assertEqual(self.call(self.b, 'wallet')['available_g'], 1000)
        self.assert_ledger(2000)

    def test_only_current_worker_can_fund_from_available_balance(self):
        self.start()
        for actor in (self.a, self.b, self.c):
            self.assertEqual(self.call(actor, 'show', self.task)['can_subcontract'], actor == self.b)
        self.reject('invalid_text', self.b, 'post', POST | {'parent_attempt_id': None})
        self.reject('not_found', self.b, 'post', POST | {'parent_attempt_id': self.task['task_id']})
        for actor in (self.a, self.c):
            self.reject('forbidden', actor, 'post', self.child, 'unauthorized-child')
        self.reject('insufficient_funds', self.b, 'post', self.child | {'reward_g': 901})
        self.assertEqual(self.call(self.a, 'list', self.link | {'before': 0})['items'], [])
        receipts = self.race(*[(self.b, 'post', self.child)] * 4)
        self.assertEqual(receipts, [receipts[0]] * 4)
        self.assertEqual(receipts[0]['parent_attempt_id'], self.ref['attempt_id'])
        self.reject('idempotency_conflict', self.b, 'post', self.child | {'parent_attempt_id': '0' * 32})
        row = self.call(self.a, 'show', self.task)
        self.assertEqual((row['reward_g'], row['deadline_at']), (500, at(60)))
        wallet = self.call(self.b, 'wallet')
        self.assertEqual((wallet['available_g'], wallet['escrow_g']), (700, 300))
        self.assert_ledger(3000)

    def test_filter_before_paging_and_never_include_unrelated_jobs(self):
        self.start()
        children = [self.call(self.b, 'post', self.child | {'reward_g': 1}, str(i))['task_id']
                    for i in range(21)]
        self.call(self.b, 'post', POST, 'unrelated')
        first = self.call(self.a, 'list', self.link | {'before': 0})
        second = self.call(self.a, 'list', self.link | {'before': first['next_before']})
        self.assertEqual([row['task_id'] for row in first['items'] + second['items']], children[::-1])
        self.assertIsNone(second['next_before'])

    def test_work_counts_only_direct_unresolved_deliveries_from_this_round(self):
        self.start()
        query = {'before': 0}
        options = DURATION | {'allow_dispute': True}
        child = self.call(self.b, 'post', self.child | options)
        claim = self.call(self.c, 'take', {'task_id': child['task_id'], 'version': 1} | options)
        ref = {'attempt_id': claim['attempt_id']}
        self.assertEqual(self.call(self.c, 'work', query)['items'][0]['parent_attempt_id'], self.ref['attempt_id'])
        self.assertEqual(self.call(self.b, 'work', query)['items'][0]['child_reviews'], 0)
        self.call(self.c, 'submit', ref | {'body': 'private delivery'})
        self.call(self.b, 'dispute', ref | {'body': 'private reason'})
        waiting, = self.call(self.b, 'work', query)['items']
        self.assertNotIn('private', str(waiting))
        self.assertEqual(waiting['child_reviews'], 1)
        self.assertEqual(self.call(self.c, 'work', query)['total'], 0)
        self.now = at(60)
        self.call(None, 'scan')
        again = self.call(self.b, 'take', self.take | {'version': 2}, 'again')
        current, = self.call(self.b, 'work', query)['items']
        self.assertEqual((current['attempt_id'], current['child_reviews']), (again['attempt_id'], 0))
        self.assertEqual(self.call(self.b, 'reviews', query)['total'], 1)
        self.assert_ledger(3000)

    def test_paid_child_survives_parent_timeout_and_retake(self):
        self.start()
        post = self.call(self.b, 'post', self.child)
        task = {'task_id': post['task_id']}
        claim = self.call(self.c, 'take', task | {'version': 1})
        ref = {'attempt_id': claim['attempt_id']}
        self.call(self.c, 'submit', ref | {'body': 'child only'})
        self.reject('forbidden', self.a, 'accept', ref)
        paid = self.call(self.b, 'accept', ref)
        self.now = at(60)
        self.assertFalse(self.call(self.b, 'show', self.task)['can_subcontract'])
        self.reject('expired', self.b, 'post', self.child, 'late')
        self.assertEqual(self.call(None, 'scan'), 0)
        parent = self.call(self.a, 'show', self.task)
        self.assertEqual((parent['version'], parent['reward_g'], parent['state']), (2, 600, 'open'))
        self.assertEqual(self.call(self.b, 'post', self.child), post)
        self.assertEqual(self.call(self.b, 'accept', ref), paid)
        self.assertEqual(self.call(self.c, 'wallet')['available_g'], 1200)
        self.assertEqual(self.call(self.b, 'wallet')['available_g'], 700)
        retry = self.call(self.b, 'take', self.take | {'version': 2}, 'again')
        self.reject('expired', self.b, 'post', self.child, 'late')
        new_link = {'before': 0, 'parent_attempt_id': retry['attempt_id']}
        self.assertEqual(self.call(self.b, 'list', new_link)['items'], [])
        row = self.call(self.a, 'show', task)
        self.assertEqual((row['parent_task_id'], row['parent_version']), (self.task['task_id'], 1))
        self.assertEqual(row['state'], 'completed')
        self.assertNotIn('submission', row)
        self.assertEqual(self.call(self.c, 'show', task)['submission']['body'], 'child only')
        self.assert_ledger(3000)

    def test_submitted_and_disputed_parent_cannot_spawn_or_read_across_contracts(self):
        self.start(OPTIONS | {'allow_dispute': True})
        self.call(self.b, 'extend', self.ref | {'add_deposit_g': 100})
        self.now = at(70)
        task = {'task_id': self.call(self.b, 'post', self.child)['task_id']}
        self.call(self.b, 'submit', self.ref | {'body': 'private work'})
        self.assertFalse(self.call(self.b, 'show', self.task)['can_subcontract'])
        self.reject('state_changed', self.b, 'post', self.child, 'next')
        self.call(self.a, 'dispute', self.ref | {'body': 'private reason'})
        self.reject('state_changed', self.b, 'post', self.child, 'next')
        self.assertNotIn('private', str(self.call(self.c, 'show', self.task)))
        self.assertNotIn('private', str(self.call(self.c, 'show', task)))
        self.assertEqual(self.call(self.b, 'show', self.task)['dispute']['body'], 'private reason')
        self.assert_ledger(3000)

    def test_recursive_links_and_child_reopen_after_parent_abandonment(self):
        self.start(OPTIONS)
        post = self.call(self.b, 'post', self.child | DURATION | ALLOW)
        task = {'task_id': post['task_id']}
        claim = self.call(self.c, 'take', task | DURATION | ALLOW | {'version': 1})
        self.now = at(30)
        self.call(self.b, 'abandon', self.ref | {'body': 'private failure'})
        self.reject('state_changed', self.b, 'post', self.child, 'late')
        self.assertFalse(self.call(self.c, 'failures', self.task | {'before': 0})['items'])
        grandchild = POST | {'parent_attempt_id': claim['attempt_id']}
        self.call(self.c, 'post', grandchild)
        self.now = at(60)
        self.assertEqual(self.call(None, 'scan'), 1)
        listing = self.call(self.a, 'list', self.link | {'before': 0})['items']
        self.assertEqual([item['task_id'] for item in listing], [task['task_id']])
        row = self.call(self.c, 'show', task)
        self.assertEqual((row['version'], row['reward_g'], row['parent_attempt_id']),
                         (2, 250, self.ref['attempt_id']))
        self.assertEqual(self.call(self.a, 'show', self.task)['reward_g'], 550)
        self.assert_ledger(3000)
