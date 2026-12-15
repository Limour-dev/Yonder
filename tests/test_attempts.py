from tests.contracts import ContractCase, OPTIONS, at
from tests.guild import POST, key_hash
from yonder.attempts import credit
from yonder.service import PAGE_SIZE


class Attempts(ContractCase):
    def records(self, actor, before=0):
        return self.call(actor, 'attempts', {'before': before})

    def closed(self, actor, before=0):
        return self.call(actor, 'attempts', {'before': before, 'closed': True})

    def publish_record(self):
        self.call(self.b, 'publish-profile', {'body': 'proofreader', 'share_record': True})
        self.worker = {'member_id': self.call(self.b, 'me')['member_id']}

    def check_record(self, accepted=0, settled=0, abandoned=0, timed_out=0):
        profile = self.call(self.a, 'profile', self.worker)
        self.assertEqual(set(profile), {'node_id', 'guild_id', 'currency', 'policy', 'member_id', 'name',
                                        'seq', 'bio', 'share_record', 'share_credit', 'closed_counts'})
        self.assertEqual(profile['closed_counts'], dict(accepted=accepted, settled=settled,
                                                       abandoned=abandoned, timed_out=timed_out))

    def test_credit_boundaries_and_weighting(self):
        for accepted, abandoned, timed_out, score, level in (
            (0, 0, 0, None, 'unrated'), (0, 0, 2, 0, 'unrated'), (2, 0, 0, 100, 'unrated'),
            (0, 3, 0, 0, 'D'), (1, 2, 0, 33, 'D'), (2, 0, 1, 50, 'C'), (2, 1, 0, 66, 'C'),
            (3, 1, 0, 75, 'B'), (9, 0, 0, 100, 'B'), (9, 0, 1, 81, 'B'), (9, 1, 0, 90, 'A'),
        ):
            counts = dict(accepted=accepted, abandoned=abandoned, timed_out=timed_out,
                          claimed=10, settled=10, arbitrated=10, submitted=10, disputed=10)
            with self.subTest(counts=counts):
                self.assertEqual(credit(counts), dict(version=1, level=level, score=score,
                                                     samples=accepted + abandoned + timed_out))

    def test_reopening_keeps_each_round_and_its_own_payment(self):
        self.start_contract(OPTIONS)
        self.publish_record()
        self.assertEqual(self.call(self.b, 'take', self.take), self.claim)
        extension = self.call(self.b, 'extend', self.ref | {'add_deposit_g': 100})
        self.now = at(60)
        page = self.records(self.b)
        self.assertEqual((page['total'], page['counts']['working']), (1, 1))
        self.assertEqual(page['items'][0]['deadline_at'], at(90))
        self.now = at(90)
        pending = self.records(self.b)
        self.assertEqual(pending['counts']['pending_timeout'], 1)
        self.check_record()
        self.assertEqual(pending['credit'], dict(version=1, level='unrated', samples=0, score=None))
        self.assertIsNone(pending['items'][0]['closed_at'])
        self.assertEqual(pending['items'][0]['forfeit_g'], 0)
        self.assertEqual(self.closed(self.b)['total'], 0)
        self.assertEqual(self.call(self.b, 'wallet')['escrow_g'], 200)
        self.now = at(95)
        self.assertEqual(self.call(None, 'scan'), 1)
        second = self.call(self.b, 'take', self.take | {'version': 2}, 'again')
        self.now = at(110)
        note = {'attempt_id': second['attempt_id'], 'body': 'private note'}
        abandoned = self.call(self.b, 'abandon', note)
        third = self.call(self.b, 'take', self.take | {'version': 3}, 'last')
        ref = {'attempt_id': third['attempt_id']}
        self.call(self.b, 'submit', ref | {'body': 'private delivery'})
        self.now = at(300)
        self.assertEqual(self.records(self.b)['counts']['submitted'], 1)
        self.check_record(abandoned=1, timed_out=1)
        paid = self.call(self.a, 'accept', ref)
        self.assertEqual(self.call(self.a, 'accept', ref), paid)
        self.check_record(accepted=1, abandoned=1, timed_out=1)
        result = self.records(self.b)
        self.assertEqual(result['credit'], dict(version=1, level='D', samples=3, score=25))
        self.assertEqual(self.call(self.b, 'credit')['credit'], result['credit'])
        self.assertEqual(self.call(self.a, 'credit')['credit']['samples'], 0)
        self.assertNotIn('private', str(result))
        self.assertEqual(result['total'], 3)
        self.assertEqual({k: v for k, v in result['counts'].items() if v},
                         {'timed_out': 1, 'abandoned': 1, 'accepted': 1})
        items = result['items']
        self.assertEqual([i['attempt_id'] for i in items],
                         [third['attempt_id'], second['attempt_id'], self.ref['attempt_id']])
        self.assertEqual([(i['version'], i['state'], i['reward_g'], i['total_deposit_g'],
                           i['worker_reward_g'], i['deposit_returned_g'], i['forfeit_g']) for i in items],
                         [(3, 'accepted', 725, 100, 725, 100, 0),
                          (2, 'abandoned', 700, 100, 0, 75, 25),
                          (1, 'timed_out', 500, 200, 0, 0, 200)])
        self.assertEqual(items[0]['closing_event_id'], paid['event_id'])
        self.assertEqual(items[1]['closing_event_id'], abandoned['event_id'])
        self.assertEqual(items[2]['closed_at'], at(95))
        # Historical transfers must not pick up the attempt that eventually got paid.
        for action, actor, item, event_id in (
            ('take', self.b, items[0], third['event_id']),
            ('extend', self.b, items[2], extension['event_id']),
            ('timeout', self.a, items[2], items[2]['closing_event_id']),
            ('abandon', self.b, items[1], abandoned['event_id']),
            ('accept', self.a, items[0], paid['event_id']),
        ):
            query = dict(before=0, event_id=event_id)
            context = self.call(actor, 'history', query)['event_task']
            expected = {k: item[k] for k in ('task_id', 'title', 'version', 'attempt_id', 'parent_attempt_id')}
            self.assertEqual(context, expected | dict(action=action, current_version=3))
            if action in ('extend', 'take'):
                self.assertNotIn('event_task', self.call(self.a, 'history', query))
        query = self.task | {'before': 0}
        for actor, expected in (
            (self.a, [(3, 'pay', 725), (2, 'forfeit', 25), (1, 'forfeit', 200), (1, 'fund', 500)]),
            (self.b, [(3, 'return', 100), (3, 'pay', 725), (3, 'lock', 100),
                      (2, 'forfeit', 25), (2, 'return', 75), (2, 'lock', 100),
                      (1, 'forfeit', 200), (1, 'lock', 100), (1, 'lock', 100)]),
        ):
            ledger = self.call(actor, 'history', query)
            self.assertNotIn('private', str(ledger))
            self.assertEqual([(r['event_task']['version'], r['kind'], r['amount_g']) for r in ledger['items']], expected)
            self.assertEqual(sum(r['escrow_delta_g'] for r in ledger['items']), 0)
            net = -500 if actor == self.a else 500  # 725 paid, including B's own earlier losses.
            self.assertEqual(ledger['task_totals'], dict(transfer_count=len(expected), available_delta_g=net,
                                                         escrow_delta_g=0, net_delta_g=net))
            self.assertNotIn('event_totals', ledger)
            for row in ledger['items']:
                event = self.call(actor, 'history', dict(before=0, event_id=row['event_id']))
                self.assertEqual(row['event_task'], event['event_task'])
        for item in items:
            record = self.call(self.b, 'attempt', {'attempt_id': item['attempt_id']})
            self.assertEqual(record, item | {k: result[k] for k in ('node_id', 'guild_id', 'currency', 'policy')})
        history = self.closed(self.b)
        self.assertEqual(history['counts'], dict(accepted=1, settled=0, claimed=0, arbitrated=0, fallback=0, abandoned=1, timed_out=1))
        self.assertEqual(history['credit'], result['credit'])
        self.assertEqual(history['total'], 3)
        for actual, expected in zip(history['items'], items, strict=True):
            self.assertGreater(actual['seq'], expected['seq'])
            self.assertEqual(actual, expected | {'seq': actual['seq']})
        closed = self.call(self.a, 'outcomes', {'before': 0})
        self.assertEqual(closed['counts'], {'accepted': 1, 'settled': 0, 'claimed': 0, 'arbitrated': 0, 'fallback': 0, 'cancelled': 0})
        row, = closed['items']
        self.assertEqual((row['version'], row['attempt_id'], row['closing_event_id']),
                         (3, third['attempt_id'], paid['event_id']))
        self.assertEqual((row['publisher_spent_g'], row['prior_forfeit_g'], row['worker_reward_g']),
                         (500, 225, 725))
        self.assertNotIn('private', str(closed))
        self.assertEqual(self.call(self.b, 'wallet')['available_g'], 1500)
        self.assert_ledger(2000)

    def test_task_transfers_page_across_workers_without_sharing_the_pool_history(self):
        self.call(self.c, 'join', self.invitation())
        self.start_contract(OPTIONS, deposit=1)
        query = self.task | {'before': 0}
        empty = self.call(self.c, 'history', query)
        self.assertEqual(empty['items'], [])
        self.assertNotIn('task_totals', empty)
        self.assertEqual(self.call(self.c, 'history', query | {'task_id': '0' * 32}), empty)
        self.reject('invalid_text', self.c, 'history', query | {'task_id': 'bad'})
        self.reject('invalid_fields', self.c, 'history', query | {'event_id': self.claim['event_id']})
        # Another task has the same title and parties. Interleave its first lock.
        other = self.call(self.a, 'post', POST | OPTIONS, 'other')
        self.call(self.b, 'take', self.take | {'task_id': other['task_id']}, 'other')
        for version in range(1, PAGE_SIZE // 2 + 2):
            self.now = at(60 * version)
            self.call(None, 'scan')
            worker = self.b if version <= PAGE_SIZE // 2 else self.c
            last = self.call(worker, 'take', self.take | {'version': version + 1}, str(version))
        ref = dict(attempt_id=last['attempt_id'])
        self.call(self.c, 'submit', ref | {'body': 'private delivery'})
        self.call(self.a, 'accept', ref)
        self.assertIs(self.call(self.b, 'me')['has_accepted_task'], False)
        self.assertIs(self.call(self.c, 'me')['has_accepted_task'], True)
        first = self.call(self.b, 'history', query)
        self.assertEqual(len(first['items']), PAGE_SIZE)
        second = self.call(self.b, 'history', query | {'before': first['next_before']})
        self.assertIsNone(second['next_before'])
        losses = PAGE_SIZE // 2 + 1
        self.assertEqual(first['task_totals'], dict(transfer_count=2 * losses, available_delta_g=-losses,
                                                    escrow_delta_g=0, net_delta_g=-losses))
        self.assertNotIn('task_totals', second)
        rows = first['items'] + second['items']
        self.assertEqual([r['kind'] for r in rows], ['forfeit', 'lock'] * (PAGE_SIZE // 2 + 1))
        self.assertEqual([r['seq'] for r in rows], sorted({r['seq'] for r in rows}, reverse=True))
        self.assertEqual({r['event_task']['task_id'] for r in rows}, {self.task['task_id']})
        self.assertNotIn(last['attempt_id'], str(rows))
        ledger = self.call(self.c, 'history', query)
        self.assertEqual(ledger['task_totals'], dict(transfer_count=3, available_delta_g=500 + losses,
                                                     escrow_delta_g=0, net_delta_g=500 + losses))
        paid = ledger['items']
        self.assertEqual([r['kind'] for r in paid], ['return', 'pay', 'lock'])
        self.assertEqual({r['event_task']['attempt_id'] for r in paid}, {last['attempt_id']})
        self.assert_ledger(3000)

    def test_dispute_is_not_payment_and_full_refund_is_not_acceptance(self):
        self.start_contract(OPTIONS | {'allow_dispute': True})
        self.call(self.b, 'submit', self.ref | {'body': 'private delivery'})
        case = self.call(self.a, 'dispute', self.ref | {'body': 'private reason'})
        self.now = at(100)
        offer = self.call(self.b, 'propose', self.ref | {'after_id': case['event_id'], 'publisher_refund_g': 500})
        pending = self.records(self.b)
        self.assertEqual(pending['counts']['disputed'], 1)
        self.publish_record()
        self.check_record()
        self.assertIsNone(pending['items'][0]['closing_event_id'])
        for actor in (self.a, self.b):
            self.assertNotIn('closing', self.call(actor, 'show', self.task))
        self.assertNotIn('private', str(pending))
        self.assertNotIn(offer['event_id'], str(pending))
        self.assertEqual(self.closed(self.b)['items'], [])
        args = self.ref | {'offer_id': offer['event_id'], 'publisher_refund_g': 500}
        self.reject('forbidden', self.b, 'settle', args)
        self.assertEqual(self.records(self.b), pending)
        receipt = self.call(self.a, 'settle', args)
        self.assertEqual(self.call(self.a, 'settle', args), receipt)
        self.check_record(settled=1)
        self.assertEqual(self.call(self.b, 'credit')['credit']['samples'], 0)
        for actor in (self.a, self.b):
            self.assertIs(self.call(actor, 'me')['has_accepted_task'], False)
        closed = self.records(self.b)
        self.assertNotIn('private', str(closed))
        self.assertEqual((closed['total'], closed['counts']['settled']), (1, 1))
        row = closed['items'][0]
        self.assertEqual((row['worker_reward_g'], row['deposit_returned_g'], row['forfeit_g']), (0, 100, 0))
        self.assertEqual(row['closing_event_id'], receipt['event_id'])
        result, = self.closed(self.b)['items']
        self.assertEqual(result, row | {'seq': result['seq']})
        outcome, = self.call(self.a, 'outcomes', {'before': 0})['items']
        self.assertEqual((outcome['state'], outcome['publisher_refund_g'], outcome['publisher_spent_g'],
                          outcome['worker_reward_g'], outcome['closing_event_id']),
                         ('settled', 500, 0, 0, receipt['event_id']))
        # A full refund has no pay transfer. Both parties must still see the settlement.
        for actor, returned in ((self.a, 500), (self.b, 100)):
            self.assertEqual(self.call(actor, 'history', dict(before=0, payments=True))['items'], [])
            event = self.call(actor, 'history', dict(before=0, event_id=receipt['event_id']))
            self.assertEqual(event['event_totals'], dict(available_delta_g=returned, escrow_delta_g=-returned,
                                                         net_delta_g=0))
        common = dict(state='settled', closed_at=at(100), closing_event_id=receipt['event_id'], worker_reward_g=0)
        self.assertEqual(self.show()['closing'], common | dict(funding_event_id=outcome['funding_event_id'],
                         publisher_funding_g=500, publisher_refund_g=500, publisher_spent_g=0, prior_forfeit_g=0))
        self.assertEqual(self.call(self.b, 'show', self.task)['closing'], common | dict(deposit_returned_g=100))
        self.assert_ledger(2000)

    def test_no_history_for_priority_or_other_members_and_rotation_keeps_attempts(self):
        self.call(self.c, 'join', self.invitation())
        member = self.call(self.b, 'me')
        post = POST | OPTIONS | {'target_member_id': member['member_id'], 'priority_seconds': 30}
        task = {'task_id': self.call(self.a, 'post', post)['task_id']}
        self.call(self.b, 'decline-priority', task | {'version': 1})
        self.assertEqual(self.records(self.b)['total'], 0)
        claim = self.call(self.b, 'take', task | OPTIONS | {'version': 2})
        self.now = at(60)
        self.call(None, 'scan')
        self.call(self.c, 'take', task | OPTIONS | {'version': 3})
        record = self.records(self.b)
        self.assertEqual((record['total'], record['items'][0]['version']), (1, 2))
        self.assertEqual(self.records(self.a)['items'], [])
        other = self.records(self.c)
        self.assertEqual((other['total'], other['counts']['working']), (1, 1))
        self.assertNotIn(claim['attempt_id'], str(other))
        for actor in (self.a, self.c):
            self.assertEqual(self.closed(actor)['items'], [])
            self.reject('not_found', actor, 'attempt', {'attempt_id': claim['attempt_id']})
        self.reject('not_found', self.b, 'attempt', {'attempt_id': task['task_id']})
        self.reject('invalid_text', self.b, 'attempt', {'attempt_id': 'bad'})
        self.reject('invalid_fields', self.c, 'attempt', {'attempt_id': claim['attempt_id'],
                                                        'member_id': member['member_id']})
        self.assertEqual(self.closed(self.b)['items'][0]['attempt_id'], claim['attempt_id'])
        self.reject('invalid_fields', self.b, 'attempts', {'before': 0, 'closed': 1})
        self.reject('invalid_fields', self.a, 'attempts', {'before': 0, 'member_id': member['member_id']})
        self.reject('invalid_integer', self.b, 'attempts', {'before': -1})
        replacement = key_hash()
        self.call(self.b, 'rotate', {'credential_id': member['credential_id'], 'new_key_hash': replacement})
        self.reject('unauthorized', self.b, 'attempts', {'before': 0})
        self.assertEqual(self.records(replacement), record)

    def test_payments_with_one_member_filter_before_paging_in_both_directions(self):
        self.call(self.c, 'join', self.invitation())
        a, b, c = (self.call(actor, 'me')['member_id'] for actor in (self.a, self.b, self.c))

        def pay(publisher, worker, key):
            task = self.call(publisher, 'post', POST | {'reward_g': 1, 'deposit_g': 1}, key)
            take = self.call(worker, 'take', dict(task_id=task['task_id'], version=1), key)
            ref = {'attempt_id': take['attempt_id']}
            self.call(worker, 'submit', ref | {'body': 'private'}, key)
            return self.call(publisher, 'accept', ref, key)['event_id']

        events = [pay(self.a, self.b, str(i)) for i in range(PAGE_SIZE)]
        events.append(pay(self.b, self.a, 'reverse'))
        pay(self.a, self.c, 'unrelated')
        pay(self.c, self.b, 'other')
        for actor, peer, direction in ((self.a, b, 1), (self.b, a, -1)):
            query = dict(before=0, counterparty_id=peer)
            first = self.call(actor, 'history', query)
            self.assertEqual(len(first['items']), PAGE_SIZE)
            last = self.call(actor, 'history', query | {'before': first['next_before']})
            self.assertIsNone(last['next_before'])
            rows = first['items'] + last['items']
            self.assertEqual([row['event_id'] for row in rows], events[::-1])
            self.assertEqual({row['counterparty_id'] for row in rows}, {peer})
            self.assertEqual([row['available_delta_g'] + row['escrow_delta_g'] for row in rows],
                             [direction] + [-direction] * PAGE_SIZE)
            for row in rows:
                if row['available_delta_g'] > 0:
                    self.assertEqual(row['deposit_returned_g'], 1)
                    self.assertNotIn('publisher_refund_g', row)
                else:
                    self.assertEqual(row['publisher_refund_g'], 0)
                    self.assertNotIn('deposit_returned_g', row)
        for peer in (a, '0' * 32):
            page = self.call(self.a, 'history', dict(before=0, counterparty_id=peer))
            self.assertEqual((page['items'], page['next_before']), ([], None))
        self.reject('invalid_text', self.a, 'history', dict(before=0, counterparty_id='nickname'))
        for extra in (dict(task_id=a), dict(event_id=b), dict(payments=True)):
            self.reject('invalid_fields', self.a, 'history', dict(before=0, counterparty_id=c) | extra)
        self.assert_ledger(3000)

    def test_closed_pages_follow_payment_order_not_take_order(self):
        worker = {'member_id': self.call(self.b, 'me')['member_id']}
        self.call(self.b, 'publish-profile', {'body': 'editor', 'share_credit': True})
        self.assertEqual(self.call(self.a, 'profile', worker)['credit']['level'], 'unrated')
        attempts = []
        for n in range(PAGE_SIZE + 2):
            task = self.call(self.a, 'post', POST | {'reward_g': 1, 'deposit_g': 1}, str(n))
            claim = self.call(self.b, 'take', {'task_id': task['task_id'], 'version': 1}, str(n))
            ref = {'attempt_id': claim['attempt_id']}
            self.call(self.b, 'submit', ref | {'body': 'done'}, str(n))
            attempts.append(ref)
        # All timestamps are identical. Pay the oldest submission last.
        order = attempts[2:] + [attempts[0]]
        for ref in order:
            self.call(self.a, 'accept', ref, ref['attempt_id'])
        page = self.closed(self.b)
        self.assertEqual(page['total'], PAGE_SIZE + 1)
        self.assertEqual(page['credit'], dict(version=1, level='A', samples=PAGE_SIZE + 1, score=100))
        self.assertEqual(self.call(self.a, 'profile', worker)['credit'], dict(version=1, level='A'))
        self.assertEqual([row['attempt_id'] for row in page['items']],
                         [ref['attempt_id'] for ref in order[:0:-1]])
        payments = dict(before=0, payments=True)
        for invalid in ({'event_id': task['event_id']}, {'task_id': task['task_id']}, {'payments': 1}):
            self.reject('invalid_fields', self.b, 'history', payments | invalid)
        first = self.call(self.b, 'history', payments)
        self.assertEqual(len(first['items']), PAGE_SIZE)
        self.assertEqual(first['next_before'], first['items'][-1]['seq'])
        self.call(self.a, 'accept', attempts[1], 'last')
        last = self.call(self.b, 'history', payments | {'before': first['next_before']})
        self.assertIsNone(last['next_before'])
        rows = first['items'] + last['items']
        self.assertEqual([r['event_task']['attempt_id'] for r in rows], [r['attempt_id'] for r in reversed(order)])
        self.assertEqual({r['kind'] for r in rows}, {'pay'})
        older = self.closed(self.b, page['next_before'])
        self.assertEqual(older['counts']['accepted'], PAGE_SIZE + 2)
        self.assertEqual(older['credit']['samples'], PAGE_SIZE + 2)
        self.assertEqual([row['attempt_id'] for row in older['items']], [order[0]['attempt_id']])
        self.assertIsNone(older['next_before'])
        self.assertEqual(self.closed(self.b)['items'][0]['attempt_id'], attempts[1]['attempt_id'])
        self.assertEqual(self.records(self.b)['items'][0]['attempt_id'], attempts[-1]['attempt_id'])
        self.assert_ledger(2000)

    def test_cursor_uses_take_order_not_wall_time_or_later_activity(self):
        def take(n):
            task = self.call(self.a, 'post', POST | OPTIONS | {'reward_g': 1, 'deposit_g': 1}, str(n))
            data = OPTIONS | {'task_id': task['task_id'], 'version': 1}
            return self.call(self.b, 'take', data, str(n))['attempt_id']

        ids = [take(i) for i in range(PAGE_SIZE + 1)]
        page = self.records(self.b)
        self.assertEqual(page['counts']['working'], len(ids))
        self.assertEqual([i['attempt_id'] for i in page['items']], ids[:0:-1])
        # The oldest attempt gets a new lock after the cursor was issued. It must
        # stay on the second page while all other original attempts become due.
        self.call(self.b, 'extend', {'attempt_id': ids[0], 'add_deposit_g': 1})
        self.now = at(60)
        self.call(self.b, 'submit', {'attempt_id': ids[0], 'body': 'done'})
        take(len(ids))
        older = self.records(self.b, page['next_before'])
        self.assertEqual(older['total'], len(ids) + 1)
        self.assertEqual({k: v for k, v in older['counts'].items() if v},
                         {'submitted': 1, 'pending_timeout': PAGE_SIZE, 'working': 1})
        self.assertEqual(older['items'][0]['total_deposit_g'], 2)
        self.assertEqual([(i['attempt_id'], i['state']) for i in older['items']], [(ids[0], 'submitted')])
        record = self.call(self.b, 'attempt', {'attempt_id': ids[0]})
        self.assertEqual((record['state'], record['deadline_at'], record['total_deposit_g']), ('submitted', at(90), 2))
        self.assertNotIn('done', str(record))
        self.assertIsNone(older['next_before'])


class Postings(ContractCase):
    def postings(self, actor, before=0):
        return self.call(actor, 'postings', {'before': before})

    def test_effective_deadline_and_current_worker_until_submission(self):
        other = self.call(self.c, 'join', self.invitation())['member_id']
        self.start_contract(OPTIONS | {'allow_dispute': True})
        self.call(self.b, 'extend', self.ref | {'add_deposit_g': 100})
        self.now = at(60)
        page = self.postings(self.a)
        self.assertEqual(page['counts'], {'open': 0, 'working': 1, 'pending_timeout': 0})
        row, = page['items']
        self.assertEqual((row['worker'], row['attempt_id']),
                         (self.call(self.b, 'me')['member_id'], self.ref['attempt_id']))
        self.assertEqual((row['duration_seconds'], row['deadline_at']), (60, at(90)))
        self.assertIs(row['can_cancel'], False)
        self.assertEqual(self.postings(self.b)['total'], 0)
        self.assertEqual(self.postings(self.c)['items'], [])
        self.reject('invalid_fields', self.b, 'postings', {'before': 0, 'publisher': self.show()['publisher']})
        self.reject('invalid_integer', self.a, 'postings', {'before': -1})

        self.now = at(90)
        due = self.postings(self.a)
        self.assertEqual(due['counts']['pending_timeout'], 1)
        self.assertEqual(due['items'], [row | {'state': 'pending_timeout'}])
        self.assertEqual(self.call(self.b, 'wallet')['escrow_g'], 200)
        self.assertEqual(self.call(None, 'scan'), 1)
        reopened, = self.postings(self.a)['items']
        self.assertEqual(reopened, row | {'version': 2, 'state': 'open', 'reward_g': 700,
                                         'worker': None, 'attempt_id': None, 'taken_at': None, 'deadline_at': None})
        claim = self.call(self.c, 'take', self.take | {'version': 2})
        ref = {'attempt_id': claim['attempt_id']}
        active, = self.postings(self.a)['items']
        self.assertEqual((active['worker'], active['attempt_id'], active['deadline_at']),
                         (other, ref['attempt_id'], at(150)))
        self.call(self.c, 'submit', ref | {'body': 'private'})
        self.assertEqual(self.postings(self.a)['items'], [])
        self.call(self.a, 'dispute', ref | {'body': 'objection'})
        self.assertEqual(self.postings(self.a)['total'], 0)
        self.assertEqual(self.call(self.a, 'me')['review_counts']['disputed'], 1)
        self.assert_ledger(3000)

    def test_post_order_survives_priority_change_cancel_and_new_posts(self):
        worker = self.call(self.b, 'me')['member_id']
        terms = POST | {'reward_g': 1, 'target_member_id': worker, 'priority_seconds': 30}
        ids = [self.call(self.a, 'post', terms, str(n))['task_id'] for n in range(PAGE_SIZE + 1)]
        self.call(self.b, 'post', POST)
        first = self.postings(self.a)
        self.assertEqual(first['counts']['open'], len(ids))
        self.assertEqual([r['task_id'] for r in first['items']], ids[:0:-1])
        self.assertNotIn(worker, str(first))
        self.call(self.b, 'decline-priority', {'task_id': ids[0], 'version': 1})
        self.call(self.a, 'cancel', {'task_id': ids[1], 'version': 1})
        new = self.call(self.a, 'post', terms, 'new')
        last = self.postings(self.a, first['next_before'])
        self.assertIsNone(last['next_before'])
        self.assertEqual(last['total'], len(ids))
        row, = last['items']
        self.assertEqual((row['task_id'], row['version'], row['duration_seconds']), (ids[0], 2, None))
        self.assertIs(row['can_cancel'], True)
        refreshed = self.postings(self.a)
        self.assertEqual(refreshed['items'][0]['task_id'], new['task_id'])
        self.assertNotIn(ids[1], str(refreshed))
        self.assert_ledger(2000)


class Reviews(ContractCase):
    def reviews(self, actor, before=0):
        return self.call(actor, 'reviews', {'before': before})

    def deliveries(self, actor, before=0):
        return self.call(actor, 'deliveries', {'before': before})

    def test_delivery_counts_include_disputes_once_and_exclude_jobs_i_published(self):
        self.call(self.c, 'join', self.invitation())
        self.start_contract(OPTIONS | {'allow_dispute': True})
        self.call(self.b, 'submit', self.ref | {'body': 'first'})
        self.call(self.a, 'dispute', self.ref | {'body': 'reason'})
        for publisher, worker in ((self.a, self.b), (self.b, self.c)):
            job = self.call(publisher, 'post', POST, 'manual')
            take = self.call(worker, 'take', {'task_id': job['task_id'], 'version': 1}, 'manual')
            self.call(worker, 'submit', {'attempt_id': take['attempt_id'], 'body': 'manual'}, 'manual')

        snapshot = self.call(self.b, 'lobby')
        self.assertEqual(snapshot['delivery_counts'], {'submitted': 1, 'disputed': 1})
        self.assertEqual(snapshot['review_counts'], {'submitted': 1, 'disputed': 0})
        self.assertEqual(snapshot['dispute_counts'], {'incoming': 0, 'outgoing': 0, 'no_offer': 1})
        page = self.deliveries(self.b)
        self.assertEqual(page['counts'], snapshot['delivery_counts'])
        self.assertEqual(page['total'], 2)
        self.assertEqual([item['state'] for item in page['items']], ['submitted', 'disputed'])
        self.assertNotIn(take['attempt_id'], str(page))  # C's delivery to B
        self.assertEqual(self.call(self.b, 'disputes', {'before': 0})['total'], 1)
        self.assert_ledger(3000)

    def test_filter_before_paging_and_order_by_dispute_not_offer(self):
        options = OPTIONS | {'allow_dispute': True}
        refs = []
        for n in range(PAGE_SIZE + 2):
            post = self.call(self.a, 'post', POST | options | {'reward_g': 1, 'deposit_g': 1}, str(n))
            take = self.call(self.b, 'take', options | {'task_id': post['task_id'], 'version': 1}, str(n))
            ref = {'attempt_id': take['attempt_id']}
            self.call(self.b, 'submit', ref | {'body': 'done'}, str(n))
            refs.append(ref)
        deliveries = self.deliveries(self.b)
        self.assertEqual(deliveries['counts'], {'submitted': PAGE_SIZE + 2, 'disputed': 0})
        offers = {}
        # Identical wall times, reverse submission order, newest dispute has no offer.
        for n, ref in enumerate(reversed(refs)):
            case = self.call(self.a, 'dispute', ref | {'body': 'reason'}, str(n))
            if ref != refs[0]:
                proposal = ref | {'after_id': case['event_id'], 'publisher_refund_g': 0}
                offers[ref['attempt_id']] = self.call(self.a, 'propose', proposal, str(n))['event_id']
        query = {'before': 0, 'incoming': True}
        first = self.call(self.b, 'disputes', query)
        self.assertEqual(first['total'], PAGE_SIZE + 1)
        self.assertEqual([r['attempt_id'] for r in first['items']], [r['attempt_id'] for r in refs[1:-1]])
        # Replace the oldest proposal, settle one on the first page, then continue.
        oldest, recent = refs[-1], refs[1]
        self.call(self.a, 'propose', oldest | {'after_id': offers[oldest['attempt_id']], 'publisher_refund_g': 1})
        self.call(self.b, 'settle', recent | {'offer_id': offers[recent['attempt_id']], 'publisher_refund_g': 0})
        # The dispute and offer order must not move the submission cursor.
        remaining = self.deliveries(self.b, deliveries['next_before'])
        self.assertEqual([r['attempt_id'] for r in remaining['items']], [refs[0]['attempt_id']])
        self.assertIsNone(remaining['items'][0]['latest_offer_actor'])
        self.assertEqual(remaining['counts'], {'submitted': 0, 'disputed': PAGE_SIZE + 1})
        older = self.call(self.b, 'disputes', query | {'before': first['next_before']})
        self.assertEqual(older['total'], PAGE_SIZE)
        self.assertIsNone(older['next_before'])
        self.assertEqual([r['attempt_id'] for r in older['items']], [refs[-1]['attempt_id']])
        self.assert_ledger(2000)

    def test_pending_queues_are_independent_for_publishers_sharing_a_worker(self):
        self.call(self.c, 'join', self.invitation())
        refs = []
        for n, publisher in enumerate((self.a, self.c)):
            post = self.call(publisher, 'post', POST)
            take = self.call(self.b, 'take', {'task_id': post['task_id'], 'version': 1}, str(n))
            ref = {'attempt_id': take['attempt_id']}
            self.call(self.b, 'submit', ref | {'body': 'done'}, str(n))
            refs.append(ref)

        both = self.deliveries(self.b)
        self.assertEqual([item['attempt_id'] for item in both['items']], [r['attempt_id'] for r in reversed(refs)])
        self.assertEqual(both['counts'], self.call(self.b, 'lobby')['delivery_counts'])
        self.assertFalse(any(i['allows_dispute'] or i['timed'] for i in both['items']))
        for publisher, ref in zip((self.a, self.c), refs):
            pending = self.reviews(publisher)
            self.assertEqual(pending['counts'], {'submitted': 1, 'disputed': 0})
            self.assertEqual(pending['counts'], self.call(publisher, 'me')['review_counts'])
            self.assertEqual([item['attempt_id'] for item in pending['items']], [ref['attempt_id']])
        self.call(self.a, 'accept', refs[0])
        self.assertEqual(self.reviews(self.a)['total'], 0)
        self.assertEqual(self.reviews(self.c)['total'], 1)
        self.assertEqual(self.deliveries(self.b), self.reviews(self.c))
        self.assert_ledger(3000)

    def test_publisher_reviews_and_current_worker_disputes_follow_latest_offer(self):
        self.call(self.c, 'join', self.invitation())
        self.start_contract(OPTIONS | {'allow_dispute': True})
        self.assertEqual(self.reviews(self.a)['total'], 0)
        self.now = at(60)
        self.call(None, 'scan')
        self.assertEqual(self.reviews(self.a)['items'], [])
        claim = self.call(self.c, 'take', self.take | {'version': 2})
        ref = {'attempt_id': claim['attempt_id']}
        self.call(self.c, 'extend', ref | {'add_deposit_g': 100})
        submission = ref | {'body': 'private delivery'}
        receipt = self.call(self.c, 'submit', submission)
        self.assertEqual(self.call(self.c, 'submit', submission), receipt)
        self.now = at(3600)
        pending = self.reviews(self.a)
        self.assertEqual(pending['counts'], {'submitted': 1, 'disputed': 0})
        self.assertEqual(pending['counts'], self.call(self.a, 'me')['review_counts'])
        row, = pending['items']
        self.assertEqual((row['attempt_id'], row['version'], row['reward_g'], row['total_deposit_g']),
                         (ref['attempt_id'], 2, 600, 200))
        self.assertTrue(row['timed'])
        self.assertEqual(row['submitted_at'], at(60))
        self.assertNotIn('private', str(pending))
        self.assertTrue(row['allows_dispute'])
        self.assertEqual(self.deliveries(self.c), pending)
        self.assertEqual(self.call(self.c, 'me')['delivery_counts'], pending['counts'])
        query = {'before': 0}
        incoming = query | {'incoming': True}
        self.assertEqual(self.call(self.c, 'disputes', query)['total'], 0)
        case = self.call(self.c, 'dispute', ref | {'body': 'private reason'})
        self.assertIsNone(self.reviews(self.a)['items'][0]['latest_offer_actor'])
        publisher = self.call(self.a, 'me')['member_id']
        no_offer = self.call(self.c, 'disputes', query)
        self.assertEqual(no_offer['counts'], {'no_offer': 1, 'incoming': 0, 'outgoing': 0})
        alert, = no_offer['items']
        self.assertEqual(alert, self.task | ref | dict(seq=alert['seq'], version=2, title=POST['title'],
                                                      disputed_at=self.now, publisher=publisher, offer_status='no_offer'))
        proposal = ref | {'after_id': case['event_id'], 'publisher_refund_g': 100}
        first = self.call(self.a, 'propose', proposal)
        offers = self.call(self.c, 'disputes', incoming)
        self.assertEqual(offers['items'], [alert | {'offer_status': 'incoming'}])
        self.assertEqual(offers['counts'], self.call(self.c, 'lobby')['dispute_counts'])
        self.assertEqual(offers['counts']['incoming'], 1)
        self.assertEqual(self.call(self.c, 'disputes', query), offers)  # not marked read
        for other in (self.a, self.b):  # publisher and previous worker
            self.assertEqual(self.call(other, 'disputes', query)['items'], [])
            self.assertEqual(sum(self.call(other, 'lobby')['dispute_counts'].values()), 0)
            self.reject('invalid_fields', other, 'disputes', query | {'worker': row['worker']})
            self.assertEqual(self.deliveries(other)['total'], 0)
            self.assertEqual(sum(self.call(other, 'me')['delivery_counts'].values()), 0)
            self.reject('invalid_fields', other, 'deliveries', query | {'worker': row['worker']})
        self.reject('invalid_fields', self.c, 'disputes', query | {'incoming': 1})
        self.assertEqual(self.reviews(self.a)['items'][0]['latest_offer_actor'], publisher)
        last = self.call(self.c, 'propose', proposal | {'after_id': first['event_id'], 'publisher_refund_g': 150})
        self.assertEqual(self.call(self.a, 'propose', proposal), first)  # replay cannot restore the old offer
        self.assertEqual(self.call(self.c, 'disputes', incoming)['total'], 0)
        self.assertEqual(self.call(self.c, 'disputes', query)['items'], [alert | {'offer_status': 'outgoing'}])
        self.assertEqual(self.call(self.c, 'me')['dispute_counts']['outgoing'], 1)
        disputed = self.reviews(self.a)
        self.assertEqual(disputed['counts'], {'submitted': 0, 'disputed': 1})
        self.assertEqual(disputed['counts'], self.call(self.a, 'me')['review_counts'])
        updated, = disputed['items']
        self.assertEqual(updated, row | {'state': 'disputed', 'latest_offer_actor': row['worker']})
        self.assertEqual(self.deliveries(self.c), disputed)
        self.assertEqual(self.call(self.c, 'lobby')['delivery_counts'], disputed['counts'])
        for hidden in ('private', last['event_id'], 'publisher_refund_g'):
            self.assertNotIn(hidden, str(disputed))
        for worker in (self.b, self.c):
            self.assertEqual(self.reviews(worker)['items'], [])
            self.assertEqual(self.call(worker, 'me')['review_counts'], {'submitted': 0, 'disputed': 0})
            self.reject('invalid_fields', worker, 'reviews', {'before': 0, 'publisher': publisher})
        self.reject('state_changed', self.a, 'accept', ref)
        self.assertEqual(self.reviews(self.a), disputed)
        self.assertEqual(self.call(self.c, 'wallet')['escrow_g'], 200)
        self.call(self.a, 'settle', ref | {'offer_id': last['event_id'], 'publisher_refund_g': 150})
        self.assertEqual(self.reviews(self.a)['total'], 0)
        self.assertEqual(self.call(self.a, 'me')['review_counts']['disputed'], 0)
        self.assertEqual(self.call(self.c, 'disputes', query)['total'], 0)
        self.assertEqual(self.deliveries(self.c)['total'], 0)
        self.assertEqual(sum(self.call(self.c, 'lobby')['delivery_counts'].values()), 0)
        self.assertEqual(sum(self.call(self.c, 'lobby')['dispute_counts'].values()), 0)
        self.assert_ledger(3000)

    def test_submission_order_and_cursor_survive_acceptance_and_new_work(self):
        refs = []
        for n in range(PAGE_SIZE + 2):
            post = self.call(self.a, 'post', POST | {'reward_g': 1, 'deposit_g': 1}, str(n))
            claim = self.call(self.b, 'take', {'task_id': post['task_id'], 'version': 1}, str(n))
            refs.append({'attempt_id': claim['attempt_id']})
        # Submit in reverse task order, at identical timestamps.
        for ref in reversed(refs[1:]):
            self.call(self.b, 'submit', ref | {'body': 'ok'}, ref['attempt_id'])
        pending = self.reviews(self.a)
        self.assertEqual(pending['total'], PAGE_SIZE + 1)
        self.assertEqual([i['attempt_id'] for i in pending['items']], [r['attempt_id'] for r in refs[1:-1]])
        self.assertEqual(self.deliveries(self.b), pending)
        self.call(self.a, 'accept', refs[-2])
        self.call(self.b, 'submit', refs[0] | {'body': 'new'})
        older = self.reviews(self.a, pending['next_before'])
        self.assertEqual(self.deliveries(self.b, pending['next_before']), older)
        self.assertEqual([i['attempt_id'] for i in older['items']], [refs[-1]['attempt_id']])
        self.assertIsNone(older['next_before'])
        refreshed = self.reviews(self.a)
        self.assertEqual(self.deliveries(self.b), refreshed)
        self.assertEqual(refreshed['items'][0]['attempt_id'], refs[0]['attempt_id'])
        self.assertNotIn(refs[-2]['attempt_id'], str(refreshed))
        self.assert_ledger(2000)


class Outcomes(ContractCase):
    def outcomes(self, actor, before=0):
        return self.call(actor, 'outcomes', {'before': before})

    def test_settlement_by_worker_counts_once_for_publisher_only(self):
        worker = self.call(self.c, 'join', self.invitation())['member_id']
        self.start_contract(OPTIONS | {'allow_dispute': True})
        self.now = at(60)
        self.call(None, 'scan')
        claim = self.call(self.c, 'take', self.take | {'version': 2})
        ref = {'attempt_id': claim['attempt_id']}
        self.call(self.c, 'extend', ref | {'add_deposit_g': 100})
        self.call(self.c, 'submit', ref | {'body': 'private delivery'})
        case = self.call(self.c, 'dispute', ref | {'body': 'private objection'})
        offer = self.call(self.a, 'propose', ref | {'after_id': case['event_id'], 'publisher_refund_g': 125})
        self.assertEqual(self.outcomes(self.a)['total'], 0)
        self.now = at(120)
        args = ref | {'offer_id': offer['event_id'], 'publisher_refund_g': 125}
        receipt = self.call(self.c, 'settle', args)
        self.assertEqual(self.call(self.c, 'settle', args), receipt)
        page = self.outcomes(self.a)
        self.assertEqual(page['counts'], {'accepted': 0, 'settled': 1, 'claimed': 0, 'arbitrated': 0, 'fallback': 0, 'cancelled': 0})
        row, = page['items']
        self.assertEqual((row['attempt_id'], row['worker'], row['closed_at'], row['closing_event_id']),
                         (ref['attempt_id'], worker, at(120), receipt['event_id']))
        self.assertEqual((row['publisher_funding_g'], row['publisher_refund_g'], row['publisher_spent_g'],
                          row['prior_forfeit_g'], row['worker_reward_g'], row['reward_g']),
                         (500, 125, 375, 100, 475, 600))
        publisher = self.show()['closing']
        self.assertEqual(publisher, {key: row[key] for key in publisher})
        self.assertEqual((publisher['prior_forfeit_g'], publisher['publisher_spent_g']), (100, 375))
        self.assertNotIn('deposit_returned_g', publisher)
        self.assertEqual(self.call(self.c, 'show', self.task)['closing'],
                         dict(state='settled', closed_at=at(120), closing_event_id=receipt['event_id'],
                              worker_reward_g=475, deposit_returned_g=200))
        self.assertNotIn('closing', self.call(self.b, 'show', self.task))  # previous worker
        # A partial refund and payment share one closing event, but only pay is the cursor.
        ledger = self.call(self.a, 'history', {'before': 0})['items']
        payment, = [t for t in ledger if t['event_id'] == receipt['event_id'] and t['kind'] == 'pay']
        self.assertEqual(row['seq'], payment['seq'])
        self.assertEqual(self.outcomes(self.a, payment['seq'])['items'], [])
        self.assertNotIn('private', str(page))
        for actor in (self.b, self.c):
            self.assertEqual(self.outcomes(actor)['items'], [])
            self.reject('invalid_fields', actor, 'outcomes', {'before': 0, 'publisher': self.show()['publisher']})
        self.reject('invalid_integer', self.a, 'outcomes', {'before': -1})
        self.assert_ledger(3000)

    def test_cursor_follows_closure_not_publication_or_wall_time(self):
        posts = [self.call(self.a, 'post', POST | {'reward_g': 1}, str(n)) for n in range(PAGE_SIZE + 2)]

        def cancel(post):
            return self.call(self.a, 'cancel', {'task_id': post['task_id'], 'version': 1}, post['task_id'])

        self.start_contract(OPTIONS | {'allow_dispute': True})
        self.call(self.b, 'submit', self.ref | {'body': 'done'})
        case = self.call(self.b, 'dispute', self.ref | {'body': 'check'})
        offer = self.call(self.a, 'propose', self.ref | {'after_id': case['event_id'], 'publisher_refund_g': 1})
        self.call(self.b, 'settle', self.ref | {'offer_id': offer['event_id'], 'publisher_refund_g': 1})

        oldest = cancel(posts[-1])
        for post in reversed(posts[1:-1]):
            cancel(post)
        # A newer closure by a different publisher must not displace the last row of page one.
        other = self.call(self.b, 'post', POST)
        self.call(self.b, 'cancel', {'task_id': other['task_id'], 'version': 1})
        first = self.outcomes(self.a)
        self.assertEqual([r['task_id'] for r in first['items']], [p['task_id'] for p in posts[1:-1]])
        claim = self.call(self.b, 'take', {'task_id': posts[0]['task_id'], 'version': 1}, 'later')
        ref = {'attempt_id': claim['attempt_id']}
        self.call(self.b, 'submit', ref | {'body': 'ok'}, 'later')
        self.call(self.a, 'accept', ref)
        last = self.outcomes(self.a, first['next_before'])
        self.assertEqual(last['counts'], {'accepted': 1, 'settled': 1, 'claimed': 0, 'arbitrated': 0, 'fallback': 0, 'cancelled': len(posts) - 1})
        self.assertIsNone(last['next_before'])
        row, settled = last['items']
        self.assertEqual((settled['state'], settled['attempt_id']), ('settled', self.claim['attempt_id']))
        self.assertEqual((row['funding_event_id'], row['closing_event_id']),
                         (posts[-1]['event_id'], oldest['event_id']))
        self.assertEqual((row['attempt_id'], row['worker'], row['publisher_refund_g'],
                          row['publisher_spent_g'], row['worker_reward_g']), (None, None, 1, 0, 0))
        task = {'task_id': posts[-1]['task_id']}
        cancelled = self.call(self.a, 'show', task)['closing']
        self.assertEqual((cancelled['state'], cancelled['closing_event_id'], cancelled['publisher_refund_g']),
                         ('cancelled', oldest['event_id'], 1))
        self.assertNotIn('closing', self.call(self.b, 'show', task))
        self.assertEqual(self.outcomes(self.a)['items'][0]['task_id'], posts[0]['task_id'])
        own, = self.outcomes(self.b)['items']
        self.assertEqual(own['funding_event_id'], other['event_id'])
        self.assert_ledger(2000)
