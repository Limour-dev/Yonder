import sqlite3

from tests.test_abandon import OPT_IN
from tests.test_extend import OPTIONS, at
from tests.test_service import GuildTest, POST
from tests.test_timed import DURATION
from yonder.service import expire_due
from yonder.store import connect


DISPUTE = {'allow_dispute': True}


class Dispute(GuildTest):
    def start(self, options=DURATION):
        options = options | DISPUTE
        post = self.call(self.a, 'post', POST | options)
        self.task = {'task_id': post['task_id']}
        self.take = self.task | options | {'version': 1}
        self.ref = {'attempt_id': self.call(self.b, 'take', self.take)['attempt_id']}

    def submit(self):
        self.call(self.b, 'submit', self.ref | {'body': 'private delivery'})
        self.reason = self.ref | {'body': 'private objection'}

    def open_case(self):
        self.submit()
        case = self.call(self.a, 'dispute', self.reason)
        self.proposal = self.ref | {'after_id': case['event_id'], 'publisher_refund_g': 125}

    def confirmation(self, offer):
        return self.ref | {'offer_id': offer['event_id'], 'publisher_refund_g': offer['publisher_refund_g']}

    def test_opt_in_and_legacy_isolation(self):
        self.reject('invalid_fields', self.a, 'post', POST | DISPUTE)
        for flag in (1, False, 'true'):
            self.reject('invalid_fields', self.a, 'post', POST | DURATION | {'allow_dispute': flag})
        for i, options in enumerate(({}, DURATION, OPT_IN, OPTIONS)):
            key = str(i)
            task = self.call(self.a, 'post', POST | options | {'reward_g': 1}, key)
            take = {'task_id': task['task_id'], 'version': 1} | options
            self.reject('state_changed', self.b, 'take', take | DURATION | DISPUTE, key)
            claim = self.call(self.b, 'take', take, key)
            body = {'attempt_id': claim['attempt_id'], 'body': 'text'}
            self.call(self.b, 'submit', body, key)
            self.reject('state_changed', self.a, 'dispute', body, key)
        task = {'task_id': self.call(self.a, 'post', POST | DURATION | DISPUTE)['task_id']}
        take = task | DURATION | {'version': 1}
        self.reject('state_changed', self.b, 'take', take)
        claim = self.call(self.b, 'take', take | DISPUTE)
        self.ref = {'attempt_id': claim['attempt_id']}
        self.submit()
        self.call(self.a, 'accept', self.ref)
        self.reject('state_changed', self.b, 'dispute', self.reason)
        self.assert_ledger(2000)

    def test_private_evidence_no_unilateral_release_or_timeout(self):
        self.call(self.c, 'join', self.invitation())
        self.start()
        self.reject('state_changed', self.b, 'dispute', self.ref | {'body': 'early'})
        self.submit()
        for body in (' ', 'a\0b', 'a' * 8193):
            self.reject('invalid_text', self.b, 'dispute', self.ref | {'body': body})
        self.reject('forbidden', self.c, 'dispute', self.reason)
        self.now = at(3600)
        case = self.call(self.b, 'dispute', self.reason)
        self.assertEqual(case['state'], 'disputed')
        self.assertNotIn('private', str(case))
        self.assertEqual(self.call(self.b, 'dispute', self.reason), case)
        self.reject('state_changed', self.a, 'accept', self.ref)
        self.reject('state_changed', self.a, 'dispute', self.reason)
        proposal = self.ref | {'after_id': case['event_id'], 'publisher_refund_g': 0}
        self.reject('forbidden', self.c, 'propose', proposal)
        offer = self.call(self.b, 'propose', proposal)
        confirm = self.confirmation(offer)
        self.reject('forbidden', self.c, 'settle', confirm)
        self.reject('forbidden', self.b, 'settle', confirm)
        self.reject('state_changed', self.a, 'settle', confirm | {'publisher_refund_g': 1})
        self.now = at(864000)
        self.assertEqual(expire_due(self.path, clock=lambda: self.now), 0)
        for actor in (self.a, self.b):
            row = self.call(actor, 'show', self.task)
            self.assertEqual(row['dispute']['body'], self.reason['body'])
            self.assertEqual(row['offer']['event_id'], offer['event_id'])
        public = self.call(self.c, 'show', self.task)
        self.assertEqual(public['state'], 'disputed')
        self.assertNotIn('dispute', public)
        self.assertNotIn('offer', public)
        self.assertNotIn('private', str(public))
        listing = self.call(self.c, 'list', {'before': 0})['items'][0]
        self.assertEqual(listing['state'], 'disputed')
        self.assertNotIn('private', str(listing))
        self.assertEqual(self.call(self.a, 'wallet')['escrow_g'], 500)
        self.assertEqual(self.call(self.b, 'wallet')['escrow_g'], 100)
        self.call(self.a, 'settle', confirm)
        self.assertEqual(self.call(self.b, 'wallet')['available_g'], 1500)
        self.assert_ledger(3000)

    def test_forfeits_cannot_be_refunded_and_all_extensions_return(self):
        self.call(self.c, 'join', self.invitation())
        self.start(OPTIONS)
        self.now = at(60)
        self.assertEqual(expire_due(self.path, clock=lambda: self.now), 1)
        claim = self.call(self.c, 'take', self.take | {'version': 2})
        old, self.ref = self.ref, {'attempt_id': claim['attempt_id']}
        self.call(self.c, 'extend', self.ref | {'add_deposit_g': 100})
        self.call(self.c, 'submit', self.ref | {'body': 'delivery'})
        self.reject('expired', self.b, 'dispute', old | {'body': 'stale'})
        case = self.call(self.c, 'dispute', self.ref | {'body': 'reason'})
        self.assertNotIn('dispute', self.call(self.b, 'show', self.task))
        proposal = self.ref | {'after_id': case['event_id'], 'publisher_refund_g': 500}
        for amount in (True, -1, 1.5):
            self.reject('invalid_integer', self.a, 'propose', proposal | {'publisher_refund_g': amount})
        self.reject('invalid_amount', self.a, 'propose', proposal | {'publisher_refund_g': 501})
        offer = self.call(self.a, 'propose', proposal)
        self.assertEqual((offer['worker_reward_g'], offer['total_deposit_g']), (100, 200))
        self.call(self.c, 'settle', self.confirmation(offer))
        for actor, amount in ((self.a, 1000), (self.b, 900), (self.c, 1100)):
            wallet = self.call(actor, 'wallet')
            self.assertEqual((wallet['available_g'], wallet['escrow_g']), (amount, 0))
        self.assert_ledger(3000)

    def test_counteroffer_stale_confirmation_and_concurrent_replay(self):
        self.start()
        self.open_case()
        first = self.call(self.a, 'propose', self.proposal)
        self.reject('state_changed', self.b, 'propose', self.proposal)
        counter = self.proposal | {'after_id': first['event_id'], 'publisher_refund_g': 100}
        second = self.call(self.b, 'propose', counter)
        self.reject('state_changed', self.b, 'settle', self.confirmation(first))
        self.reject('idempotency_conflict', self.a, 'propose', counter)
        confirm = self.confirmation(second)
        op = (self.a, 'settle', confirm)
        results = self.race(*[(*op, str(i)) for i in range(4)])
        self.assertEqual(results.count('state_changed'), 3)
        index = next(i for i, result in enumerate(results) if isinstance(result, dict))
        self.assertEqual(self.call(*op, str(index)), results[index])
        self.assertEqual(self.call(self.a, 'propose', self.proposal), first)
        self.assertEqual(self.call(self.a, 'show', self.task)['state'], 'completed')
        self.assertEqual(self.call(self.a, 'wallet')['available_g'], 600)
        self.assertEqual(self.call(self.b, 'wallet')['available_g'], 1400)
        self.assert_ledger(2000)

    def test_replacing_offer_races_confirmation(self):
        self.start()
        self.open_case()
        first = self.call(self.a, 'propose', self.proposal)
        new = self.proposal | {'after_id': first['event_id'], 'publisher_refund_g': 150}
        confirm = (self.b, 'settle', self.confirmation(first))
        results = self.race((self.a, 'propose', new, 'replace'), confirm)
        self.assertEqual(results.count('state_changed'), 1)
        row = self.call(self.b, 'show', self.task)
        if results[1] == 'state_changed':
            self.assertEqual(row['state'], 'disputed')
            self.assertEqual(row['offer']['event_id'], results[0]['event_id'])
            self.reject('state_changed', *confirm)
            self.assertEqual(self.call(self.a, 'wallet')['escrow_g'], 500)
        else:
            self.assertEqual(row['state'], 'completed')
            self.assertEqual(row['offer']['event_id'], first['event_id'])
            self.assertEqual(self.call(self.a, 'wallet')['available_g'], 625)
        self.assert_ledger(2000)

    def test_full_refund_no_zero_transfer_and_rollback(self):
        self.start()
        self.open_case()
        offer = self.call(self.a, 'propose', self.proposal | {'publisher_refund_g': 500})
        confirm = self.confirmation(offer)
        with connect(self.path) as db:
            db.execute('''CREATE TRIGGER interrupt BEFORE INSERT ON events WHEN NEW.action='settle'
                          BEGIN SELECT RAISE(ABORT,'after transfers'); END''')
            with self.assertRaises(sqlite3.IntegrityError):
                self.call(self.b, 'settle', confirm)
            db.execute('DROP TRIGGER interrupt')
            self.assertEqual(self.call(self.a, 'show', self.task)['state'], 'disputed')
            self.assertEqual(self.call(self.a, 'wallet')['escrow_g'], 500)
            self.assertEqual(self.call(self.b, 'wallet')['escrow_g'], 100)
            receipt = self.call(self.b, 'settle', confirm)
            self.assertEqual(receipt['worker_reward_g'], 0)
            self.assertEqual(db.execute('SELECT count(*) FROM transfers WHERE event_id=?',
                                        (receipt['event_id'],)).fetchone()[0], 2)
            for table in ('disputes', 'offers'):
                with self.assertRaisesRegex(sqlite3.IntegrityError, 'immutable'):
                    db.execute(f'DELETE FROM {table}')
        self.assert_ledger(2000)

    def test_dispute_races_accept(self):
        self.start()
        self.submit()
        results = self.race((self.a, 'accept', self.ref), (self.b, 'dispute', self.reason))
        self.assertEqual(results.count('state_changed'), 1)
        state = self.call(self.a, 'show', self.task)['state']
        self.assertEqual(state, 'disputed' if results[0] == 'state_changed' else 'completed')
        self.assertEqual(self.call(self.a, 'wallet')['escrow_g'], 500 if state == 'disputed' else 0)
        self.assert_ledger(2000)
