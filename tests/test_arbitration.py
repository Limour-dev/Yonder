import sqlite3

from tests.contracts import ContractCase, DURATION, OPTIONS, at
from tests.guild import POST, key_hash
from yonder.store import backup, connect


class Arbitration(ContractCase):
    def setUp(self):
        super().setUp()
        self.jurors = [key_hash() for _ in range(3)]
        self.panel = [self.call(j, 'join', self.invitation())['member_id'] for j in self.jurors]
        self.call(self.c, 'join', self.invitation())
        self.options = DURATION | dict(allow_dispute=True, juror_ids=self.panel, review_seconds=10)

    def dispute(self):
        self.call(self.b, 'submit', self.ref | dict(body='private delivery'))
        dispute = self.call(self.b, 'dispute', self.ref | dict(body='private objection'))
        self.request = self.ref | dict(dispute_id=dispute['event_id'])
        self.proposal = self.ref | dict(after_id=dispute['event_id'], publisher_refund_g=100)

    def escalate(self):
        receipt = self.call(self.a, 'arbitrate', self.request)
        self.vote = self.ref | dict(case_id=receipt['case_id'], publisher_refund_g=125, body='private rationale')
        self.assertEqual(receipt, self.call(self.a, 'arbitrate', self.request))

    def propose(self):
        offer = self.call(self.a, 'propose', self.proposal)
        return self.ref | dict(offer_id=offer['event_id'], publisher_refund_g=100)

    def test_joint_opt_in_roles_and_plaintext_only(self):
        publisher = self.call(self.a, 'me')['member_id']
        for panel in (self.panel[:2], [self.panel[0]] * 3, self.panel[:2] + [publisher], self.panel[:2] + ['0'*32]):
            self.reject('invalid_fields', self.a, 'post', POST | self.options | dict(juror_ids=panel))
        for extra in (dict(allow_subcontract=True), dict(parent_attempt_id='a'*32), dict(target_member_id=self.panel[0])):
            self.reject('invalid_fields', self.a, 'post', POST | self.options | extra)
        self.reject('invalid_fields', self.a, 'post', POST | DURATION | dict(juror_ids=self.panel))
        self.assert_funded_posts()
        self.task = dict(task_id=self.call(self.a, 'post', POST | self.options)['task_id'])
        take = self.task | dict(version=1, allow_dispute=True, review_seconds=10) | DURATION
        self.reject('state_changed', self.b, 'take', take)
        self.reject('state_changed', self.b, 'take', take | dict(juror_ids=self.panel[::-1]))
        for juror in self.jurors:
            self.assertFalse(self.call(juror, 'show', self.task)['eligible_to_take'])
            self.reject('forbidden', juror, 'take', take | self.options)
        self.ref = dict(attempt_id=self.call(self.b, 'take', take | self.options)['attempt_id'])
        self.reject('invalid_text', self.b, 'submit', self.ref | dict(body='yonder:hpke:v1:test'))
        self.call(self.b, 'submit', self.ref | dict(body='ok'))
        self.reject('invalid_text', self.b, 'dispute', self.ref | dict(body='yonder:hpke:v1:test'))
        self.call(self.a, 'accept', self.ref)
        self.assertNotIn('submission', self.call(self.jurors[0], 'show', self.task))

    def test_no_retroactive_access(self):
        self.start_contract(DURATION | dict(allow_dispute=True))
        self.dispute()
        self.reject('state_changed', self.a, 'arbitrate', self.request)
        self.assertNotIn('private', str(self.call(self.jurors[0], 'show', self.task)))

    def test_evidence_is_scoped_to_pending_seat_and_ballot_is_final(self):
        self.start_contract(self.options)
        self.dispute()
        j, k, last = self.jurors
        self.assertNotIn('private', str(self.call(j, 'show', self.task)))
        self.reject('forbidden', j, 'arbitrate', self.request)
        self.reject('state_changed', self.b, 'arbitrate', self.request | dict(dispute_id='0'*32))
        self.escalate()
        self.reject('state_changed', self.b, 'arbitrate', self.request)
        self.now = at(100)
        self.reject('state_changed', self.b, 'claim-payment', self.ref)
        self.reject('state_changed', self.a, 'accept', self.ref)
        self.reject('forbidden', j, 'propose', self.proposal)
        self.propose()
        self.assertNotIn('private', str(self.call(self.c, 'show', self.task)))
        for actor in (self.a, self.b, self.c):
            self.reject('forbidden', actor, 'vote', self.vote)
            self.assertFalse(self.call(actor, 'jury', dict(before=0))['items'])
        item, = self.call(j, 'jury', dict(before=0))['items']
        self.assertNotIn('private', str(item))
        self.assertEqual(self.call(j, 'lobby')['jury_count'], 1)
        self.reject('state_changed', j, 'vote', self.vote | dict(case_id='0'*32))
        self.reject('invalid_text', j, 'vote', self.vote | dict(body=' '))
        self.reject('invalid_amount', j, 'vote', self.vote | dict(publisher_refund_g=501))
        first = self.call(j, 'vote', self.vote)
        self.assertEqual(self.call(j, 'vote', self.vote), first)
        self.reject('idempotency_conflict', j, 'vote', self.vote | dict(body='changed'))
        self.reject('state_changed', j, 'vote', self.vote, 'again')
        self.assertNotIn('private', str(self.call(j, 'show', self.task)))
        self.assertEqual(self.call(j, 'me')['jury_count'], 0)
        evidence = self.call(k, 'show', self.task)
        self.assertEqual(evidence['submission']['body'], 'private delivery')
        self.assertEqual(evidence['dispute']['body'], 'private objection')
        self.assertNotIn('offer', evidence)
        self.assertNotIn('rationale', str(evidence))
        self.assertNotIn('ballots', self.show()['arbitration'])
        receipt = self.call(k, 'vote', self.vote)
        self.assertEqual(receipt['state'], 'completed')
        self.assertEqual(self.call(k, 'vote', self.vote), receipt)
        self.reject('state_changed', last, 'vote', self.vote)
        self.assertNotIn('private', str(self.call(last, 'show', self.task)))
        self.assertEqual(self.show()['arbitration']['status'], 'awarded')
        self.assertEqual(len(self.show()['arbitration']['ballots']), 2)
        self.assertEqual(self.call(self.a, 'wallet')['available_g'], 625)
        self.assertEqual(self.call(self.b, 'wallet')['available_g'], 1375)
        for actor, action in ((self.a, 'outcomes'), (self.b, 'attempts')):
            page = self.call(actor, action, dict(before=0))
            self.assertEqual(page['counts']['arbitrated'], 1)
            self.assertEqual(page['items'][0]['closing_event_id'], receipt['closing_event_id'])
            history = self.call(actor, 'history', dict(before=0, event_id=receipt['closing_event_id']))
            self.assertEqual(history['event_task']['action'], 'award-dispute')
        self.assert_ledger(6000)

    def test_split_preserves_escrow_and_mutual_settlement(self):
        self.start_contract(self.options)
        self.dispute()
        self.escalate()
        for j, refund in zip(self.jurors, (500, 0, 250)):
            self.call(j, 'vote', self.vote | dict(publisher_refund_g=refund))
        self.assertEqual(self.show()['arbitration']['status'], 'split')
        self.assertEqual(self.call(self.a, 'wallet')['escrow_g'], 500)
        self.assertEqual(self.call(self.b, 'wallet')['escrow_g'], 100)
        self.call(self.b, 'settle', self.propose())
        self.assertEqual(self.show()['closing']['state'], 'settled')
        self.assert_ledger(6000)

    def test_award_and_settlement_race_release_only_once(self):
        self.start_contract(self.options)
        self.dispute()
        self.escalate()
        j, k, last = self.jurors
        self.call(j, 'vote', self.vote)
        results = self.race((self.b, 'settle', self.propose()), (k, 'vote', self.vote), (last, 'vote', self.vote))
        self.assertEqual(results.count('state_changed'), 2)
        self.assertIn(self.show()['closing']['state'], ('settled', 'arbitrated'))
        self.assertEqual(self.call(self.a, 'wallet')['escrow_g'], 0)
        self.assertEqual(self.call(self.b, 'wallet')['escrow_g'], 0)
        self.assert_ledger(6000)

    def test_reopened_reward_extensions_snapshot_and_atomic_rollback(self):
        self.start_contract(self.options | OPTIONS)
        self.now = at(60)
        self.call(None, 'scan')
        take = self.call(self.b, 'take', self.take | dict(version=2), 'retake')
        self.ref = dict(attempt_id=take['attempt_id'])
        self.call(self.b, 'extend', self.ref | dict(add_deposit_g=100))
        self.dispute()
        self.escalate()
        j, k, last = self.jurors
        self.reject('invalid_amount', j, 'vote', self.vote | dict(publisher_refund_g=600))
        vote = self.vote | dict(publisher_refund_g=500)
        self.call(j, 'vote', vote)
        self.call(k, 'vote', self.vote)
        snapshot = self.path.parent / 'snapshot'
        backup(self.path, snapshot)
        self.path = snapshot
        with connect(self.path) as db:
            db.execute('''CREATE TRIGGER interrupt BEFORE INSERT ON events WHEN NEW.action='vote'
                          BEGIN SELECT RAISE(ABORT, 'interrupted'); END''')
            with self.assertRaises(sqlite3.IntegrityError):
                self.call(last, 'vote', vote)
            db.execute('DROP TRIGGER interrupt')
        self.assertEqual(self.show()['arbitration']['vote_count'], 2)
        self.assertEqual(self.call(self.a, 'wallet')['escrow_g'], 600)
        receipt = self.call(last, 'vote', vote)
        self.assertEqual((receipt['worker_reward_g'], receipt['total_deposit_g']), (100, 200))
        self.assertEqual(self.show()['closing']['prior_forfeit_g'], 100)
        self.assert_ledger(6000)
