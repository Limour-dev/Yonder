"""Private handoff and review queues."""

from tests.guild import GuildTest, NOW, POST
from yonder.common import deadline_after


class PeerQueues(GuildTest):
    def setUp(self):
        super().setUp()
        self.bid = self.call(self.b, 'me')['member_id']
        self.cid = self.call(self.c, 'join', self.invitation())['member_id']

    def check_queues(self, action, anchor):
        # B sent one item to C. Even the founder cannot enumerate it or use its cursor.
        self.reject('not_found', self.a, action, dict(before=anchor))
        self.reject('invalid_fields', self.b, action, dict(before=0, sent=True, closed=True))
        for flags in ({}, dict(sent=True), dict(closed=True)):
            self.assertFalse(self.call(self.a, action, dict(before=0) | flags)['items'])
        incoming = self.call(self.c, action, dict(before=0))
        sent = self.call(self.b, action, dict(before=0, sent=True))
        self.assertEqual((incoming['queue'], sent['queue']), ('incoming', 'sent'))
        self.assertEqual(incoming['items'], sent['items'])
        self.assertFalse(self.call(self.b, action, dict(before=0))['items'])
        item, = incoming['items']
        self.assertEqual(item['status'], 'pending')
        return item


class Handoffs(PeerQueues):
    def setUp(self):
        super().setUp()
        self.plan = dict(member_id=self.cid, purpose='private review', forwarding='no', goal='fix links',
                         progress='index', unverified='appendix', next_step='check', sources='v1', duration_seconds=60)

    def offer(self, key='open'):
        return dict(handoff_id=self.call(self.b, 'offer-handoff', self.plan, key)['handoff_id'])

    def test_only_parties_see_terms_and_acceptance_does_not_extend_access(self):
        for peer in (self.bid, '7' * 16):
            self.reject('invalid_members', self.b, 'offer-handoff', self.plan | dict(member_id=peer))
        self.reject('invalid_text', self.b, 'offer-handoff', self.plan | dict(forwarding=' '))
        ref = self.offer()
        self.assertEqual(self.offer(), ref)
        self.reject('idempotency_conflict', self.b, 'offer-handoff', self.plan | dict(goal='new'), 'open')
        self.reject('not_found', self.a, 'handoff', ref)
        self.reject('not_found', self.a, 'decide-handoff', ref | dict(response='accept'))
        item = self.check_queues('handoffs', ref['handoff_id'])
        self.assertTrue(item.keys().isdisjoint(self.plan))
        self.assertEqual(self.call(self.a, 'me')['pending_handoff_count'], 0)
        self.assertEqual(self.call(self.c, 'lobby')['pending_handoff_count'], 1)
        terms = self.call(self.c, 'handoff', ref)
        self.assertEqual((terms['purpose'], terms['forwarding']), ('private review', 'no'))
        self.assertNotIn('goal', terms)
        self.assertNotIn('sources', terms)
        self.reject('forbidden', self.b, 'decide-handoff', ref | dict(response='accept'))
        self.reject('forbidden', self.c, 'decide-handoff', ref | dict(response='withdraw'))
        self.now = deadline_after(NOW, 59)
        accept = (self.c, 'decide-handoff', ref | dict(response='accept'), 'yes')
        first, second = self.race(accept, accept)
        self.assertEqual(first, second)
        self.assertEqual(self.call(self.c, 'handoff', ref)['goal'], 'fix links')
        self.assertEqual(self.call(self.c, 'me')['pending_handoff_count'], 0)
        self.now = deadline_after(NOW, 60)
        for actor in (self.b, self.c):
            expired = self.call(actor, 'handoff', ref)
            self.assertEqual((expired['status'], expired['decision']), ('expired', 'accepted'))
            self.assertTrue(expired.keys().isdisjoint(self.plan))
            self.assertEqual(self.call(actor, 'handoffs', dict(before=0, closed=True))['items'][0]['status'], 'expired')
        self.assertEqual(self.call(*accept), first)
        self.assertNotIn('goal', first)
        self.assertEqual(self.offer(), ref)
        self.assertNotIn('goal', self.call(self.c, 'handoff', ref))
        # A replacement has its own ID and requires fresh consent even for the same pair.
        self.plan.update(goal='new edition')
        replacement = self.offer('new')
        self.assertNotEqual(ref, replacement)
        self.assertEqual(self.call(*accept), first)
        self.assertNotIn('goal', self.call(self.c, 'handoff', replacement))
        self.reject('idempotency_conflict', self.c, 'decide-handoff', replacement | dict(response='accept'), 'yes')
        self.assert_ledger(3000)

    def test_snooze_only_one_reminder_not_the_material_or_new_offers(self):
        ref = self.offer()
        pending, delayed = dict(before=0, pending=True), dict(before=0, snoozed=True)
        data = ref | dict(snooze_seconds=30)
        for other in (self.a, self.b):
            self.reject('not_found', other, 'snooze-handoff', data)
            for queue in (pending, delayed):
                self.reject('not_found', other, 'handoffs', queue | dict(before=ref['handoff_id']))
        for flag in ('sent', 'closed', 'updates', 'snoozed'):
            self.reject('invalid_fields', self.c, 'handoffs', pending | {flag: True})
        self.reject('invalid_integer', self.c, 'snooze-handoff', ref | dict(snooze_seconds=0))
        self.reject('invalid_duration', self.c, 'snooze-handoff', ref | dict(snooze_seconds=60))
        delay = (self.c, 'snooze-handoff', data, 'later')
        receipt = self.call(*delay)
        self.assertEqual(receipt['snoozed_until'], deadline_after(NOW, 30))
        self.assertEqual(receipt['expires_at'], deadline_after(NOW, 60))
        self.assertFalse(self.call(self.c, 'handoffs', pending)['items'])
        self.assertEqual(self.call(self.c, 'lobby')['pending_handoff_count'], 0)
        self.assertFalse(self.call(self.b, 'handoffs', dict(before=0, updates=True))['items'])
        self.assertNotIn('snoozed_until', self.call(self.b, 'handoff', ref))
        self.assertNotIn('snoozed_until', self.call(self.b, 'handoffs', dict(before=0, sent=True))['items'][0])
        terms = self.call(self.c, 'handoff', ref)
        self.assertEqual((terms['purpose'], terms['snoozed_until']), ('private review', receipt['snoozed_until']))
        self.assertNotIn('goal', terms)
        self.reject('not_found', *delay[:-1], 'again')
        new = self.offer('new')
        self.reject('idempotency_conflict', self.c, 'snooze-handoff', new | dict(snooze_seconds=30), 'later')
        self.assertEqual(len(self.call(self.c, 'handoffs', dict(before=0))['items']), 2)
        self.assertEqual(self.call(self.c, 'me')['pending_handoff_count'], 1)
        self.assertEqual(self.call(self.c, 'handoffs', pending)['items'][0]['handoff_id'], new['handoff_id'])
        item, = self.call(self.c, 'handoffs', delayed)['items']
        self.assertEqual(item['snoozed_until'], receipt['snoozed_until'])
        self.assertTrue(item.keys().isdisjoint(self.plan))
        self.now = receipt['snoozed_until']
        self.assertEqual(self.call(*delay), receipt)
        self.assertFalse(self.call(self.c, 'handoffs', delayed)['items'])
        self.assertEqual(self.call(self.c, 'me')['pending_handoff_count'], 2)
        self.assertNotIn('snoozed_until', self.call(self.c, 'handoff', ref))
        repeat = (self.c, 'snooze-handoff', ref | dict(snooze_seconds=29))
        self.assertEqual(self.race((*repeat, 'one'), (*repeat, 'two')).count('not_found'), 1)
        self.assertEqual(self.call(*delay), receipt)
        self.assertEqual(self.call(self.c, 'handoff', ref)['snoozed_until'], deadline_after(NOW, 59))
        self.now = receipt['expires_at']
        self.reject('not_found', *repeat, 'late')
        self.assertFalse(self.call(self.c, 'handoffs', pending)['items'])
        self.assertEqual(self.call(self.c, 'me')['pending_handoff_count'], 0)
        self.assert_ledger(3000)

    def test_snoozed_cursor_survives_decision_but_reminder_does_not(self):
        ids = sorted((self.offer(str(i))['handoff_id'] for i in range(21)), reverse=True)
        queue = dict(before=0, snoozed=True)
        for ref in ids:
            self.call(self.c, 'snooze-handoff', dict(handoff_id=ref, snooze_seconds=10), ref)
        page = self.call(self.c, 'handoffs', queue)
        for ref, decision in zip(ids[-4:-1], ('accept', 'decline', 'withdraw')):
            actor = self.b if decision == 'withdraw' else self.c
            self.call(actor, 'decide-handoff', dict(handoff_id=ref, response=decision), decision)
            self.assertNotIn('snoozed_until', self.call(self.c, 'handoff', dict(handoff_id=ref)))
            data = dict(handoff_id=ref, snooze_seconds=10)
            self.call(self.c, 'snooze-handoff', data, ref)  # Old receipt cannot revive the reminder.
            self.reject('not_found', self.c, 'snooze-handoff', data, 'retry')
        last, = self.call(self.c, 'handoffs', queue | dict(before=page['next_before']))['items']
        self.assertEqual([i['handoff_id'] for i in page['items'] + [last]], ids)
        self.assertEqual(len(self.call(self.c, 'handoffs', queue)['items']), 18)
        self.now = deadline_after(NOW, 10)
        self.assertEqual(self.call(self.c, 'lobby')['pending_handoff_count'], 18)
        self.assertEqual(len(self.call(self.c, 'handoffs', dict(before=0, pending=True))['items']), 18)
        self.assertEqual(self.call(self.c, 'handoff', dict(handoff_id=ids[-4]))['goal'], 'fix links')

    def test_author_checks_one_response_per_handoff_not_per_access_state(self):
        queue = dict(before=0, updates=True)
        ref = self.offer()
        self.reject('not_found', self.b, 'ack-handoff', ref)
        self.assertFalse(self.call(self.b, 'handoffs', queue)['items'])
        self.call(self.c, 'decide-handoff', ref | dict(response='accept'), 'first')
        item, = self.call(self.b, 'handoffs', queue)['items']
        self.assertEqual((item['outcome'], item['status']), ('accepted', 'accepted'))
        self.assertTrue(item.keys().isdisjoint(self.plan))
        self.assertNotIn('needs_ack', self.call(self.c, 'handoff', ref))
        for other in (self.a, self.c):
            self.assertFalse(self.call(other, 'handoffs', queue)['items'])
            self.reject('not_found', other, 'handoffs', queue | dict(before=ref['handoff_id']))
            self.reject('not_found', other, 'ack-handoff', ref)
        ack = (self.b, 'ack-handoff', ref, 'seen')
        receipt = self.call(*ack)
        self.assertTrue(receipt.keys().isdisjoint(self.plan))
        self.assertFalse(self.call(self.b, 'handoff', ref)['needs_ack'])
        self.assertEqual(self.call(self.c, 'handoff', ref)['goal'], 'fix links')

        second, declined, unanswered, withdrawn = [self.offer(str(i)) for i in range(4)]
        self.call(self.c, 'decide-handoff', second | dict(response='accept'), 'second')
        self.call(self.c, 'decide-handoff', declined | dict(response='decline'), 'no')
        self.call(self.b, 'decide-handoff', withdrawn | dict(response='withdraw'), 'stop')
        self.now = deadline_after(NOW, 60)
        self.assertEqual(self.call(*ack), receipt)
        self.reject('idempotency_conflict', self.b, 'ack-handoff', second, 'seen')
        self.reject('not_found', self.b, 'ack-handoff', withdrawn)
        self.reject('not_found', self.b, 'ack-handoff', ref, 'again')
        detail = self.call(self.b, 'handoff', second)
        self.assertTrue(detail['needs_ack'])
        self.assertTrue(detail.keys().isdisjoint(self.plan))
        updates = self.call(self.b, 'handoffs', queue)
        self.assertEqual(updates['queue'], 'updates')
        self.assertTrue(all(i.keys().isdisjoint(self.plan) for i in updates['items']))
        self.assertEqual({i['handoff_id']: (i['outcome'], i['status']) for i in updates['items']}, {
            second['handoff_id']: ('accepted', 'expired'), declined['handoff_id']: ('declined', 'declined'),
            unanswered['handoff_id']: ('expired', 'expired')})
        results = self.race((self.b, 'ack-handoff', second, 'a'), (self.b, 'ack-handoff', second, 'b'))
        self.assertEqual(results.count('not_found'), 1)
        self.assertEqual(next(r for r in results if isinstance(r, dict))['outcome'], 'accepted')
        self.assertNotIn('goal', self.call(self.c, 'handoff', second))
        self.assertEqual(len(self.call(self.b, 'handoffs', queue)['items']), 2)
        self.assert_ledger(3000)

    def test_update_cursor_survives_check_at_tied_send_time(self):
        ids = sorted((self.offer(str(i))['handoff_id'] for i in range(21)), reverse=True)
        queue = dict(before=0, updates=True)
        for flag in ('sent', 'closed'):
            self.reject('invalid_fields', self.b, 'handoffs', queue | {flag: True})
        self.now = deadline_after(NOW, 60)
        page = self.call(self.b, 'handoffs', queue)
        cursor = page['next_before']
        self.call(self.b, 'ack-handoff', dict(handoff_id=cursor))
        last, = self.call(self.b, 'handoffs', queue | dict(before=cursor))['items']
        self.assertEqual([i['handoff_id'] for i in page['items'] + [last]], ids)

    def test_reading_a_source_still_requires_its_own_grant(self):
        article = self.call(self.a, 'publish-article', dict(title='manual', body='edition one', share_with_guild=True))
        self.plan.update(sources=article['article_id'])
        ref = self.offer()
        self.call(self.c, 'decide-handoff', ref | dict(response='accept'))
        source = dict(article_id=self.call(self.c, 'handoff', ref)['sources'])
        self.assertEqual(self.call(self.c, 'article', source)['body'], 'edition one')
        self.call(self.a, 'withdraw-article', source)
        self.reject('not_found', self.c, 'article', source)
        self.assertNotIn('edition one', str(self.call(self.c, 'handoff', ref)))
        self.assertFalse(self.call(self.a, 'search', dict(before=0, keyword='fix links'))['items'])

    def test_source_round_is_not_access_to_failures_or_new_contract(self):
        task = dict(task_id=self.call(self.a, 'post', POST)['task_id'])
        old = self.call(self.b, 'take', task | dict(version=1))['attempt_id']
        self.call(self.b, 'abandon', dict(attempt_id=old, body='private failure'))
        self.plan.update(attempt_id=old)
        ref = self.offer()
        self.call(self.c, 'take', task | dict(version=2))
        self.reject('not_found', self.c, 'offer-handoff', self.plan | dict(member_id=self.bid))
        before = self.call(self.a, 'show', task)
        self.call(self.c, 'decide-handoff', ref | dict(response='accept'))
        detail = self.call(self.c, 'handoff', ref)
        self.assertEqual(detail['attempt_id'], old)
        self.assertNotIn('private failure', str(detail))
        self.assertNotIn('private failure', str(self.call(self.c, 'failures', task | dict(before=0))))
        self.reject('not_found', self.c, 'messages', dict(attempt_id=old, before=0))
        self.assertEqual(self.call(self.a, 'show', task), before)
        self.assert_ledger(3000)

    def test_paging_race_restrictions_and_pending_expiry(self):
        ids = {self.offer(str(i))['handoff_id'] for i in range(21)}
        page = self.call(self.c, 'handoffs', dict(before=0))
        ref = dict(handoff_id=page['next_before'])
        race = self.race((self.b, 'decide-handoff', ref | dict(response='withdraw'), 'stop'),
                         (self.c, 'decide-handoff', ref | dict(response='accept'), 'yes'))
        self.assertEqual(race.count('handoff_changed'), 1)
        last, = self.call(self.c, 'handoffs', dict(before=ref['handoff_id']))['items']
        self.assertEqual([r['handoff_id'] for r in page['items'] + [last]], sorted(ids, reverse=True))
        self.appoint_appeals()
        report = self.call(self.b, 'report', dict(member_id=self.cid, body='report'))
        self.call(self.a, 'restrict', dict(report_id=report['report_id'], scope='social', duration_seconds=10, body='test'))
        ref = dict(handoff_id=last['handoff_id'])
        self.reject('restricted', self.c, 'decide-handoff', ref | dict(response='accept'))
        self.reject('restricted', self.c, 'offer-handoff', self.plan | dict(member_id=self.bid))
        self.call(self.c, 'decide-handoff', ref | dict(response='decline'))
        self.assertNotIn('purpose', self.call(self.c, 'handoff', ref))
        withdrawn = self.offer('withdraw')
        self.call(self.b, 'decide-handoff', withdrawn | dict(response='withdraw'), 'withdraw')
        self.assertNotIn('goal', self.call(self.b, 'handoff', withdrawn))
        self.now = deadline_after(NOW, 60)
        ref = dict(handoff_id=page['items'][0]['handoff_id'])
        self.reject('handoff_changed', self.c, 'decide-handoff', ref | dict(response='accept'), 'late')
        self.reject('handoff_changed', self.c, 'decide-handoff', withdrawn | dict(response='accept'), 'retry')
        self.assertFalse(self.call(self.c, 'handoffs', dict(before=0))['items'])
        self.assertEqual(self.call(self.c, 'me')['pending_handoff_count'], 0)


class PeerReviews(PeerQueues):
    def setUp(self):
        super().setUp()
        self.dm = self.call(self.b, 'dm', dict(member_id=self.cid, body='draft'))
        self.plan = dict(member_id=self.cid, message_id=self.dm['message_id'], body='check links', duration_seconds=60)

    def start(self, key='open'):
        return dict(request_id=self.call(self.b, 'request-review', self.plan, key)['request_id'])

    def test_lobby_only_exposes_first_incoming_id_and_applicable_time(self):
        accepted = self.start()
        self.call(self.c, 'respond', accepted | dict(response='accept'))
        self.start('later')
        self.plan['duration_seconds'] = 10
        first = self.start('first')
        snapshot = self.call(self.c, 'lobby')
        self.assertEqual(snapshot['request_counts'], dict(pending=2, accepted=1))
        self.assertEqual(snapshot['collaboration'], {
            'pending': first | dict(respond_by=deadline_after(NOW, 10)),
            'accepted': accepted | dict(accepted_at=NOW),
        })
        for actor in (self.a, self.b):
            self.assertNotIn('collaboration', self.call(actor, 'lobby'))
        self.assertNotIn('collaboration', self.call(self.c, 'me'))
        self.assertNotIn('collaboration', self.call(self.c, 'lobby', dict(skip_tasks=True)))
        self.now = deadline_after(NOW, 60)
        self.assertEqual(self.call(self.c, 'lobby')['collaboration'], {'accepted': accepted | dict(accepted_at=NOW)})

    def test_access_is_bound_to_dm_not_founder_or_other_shared_room(self):
        group = self.call(self.b, 'group', dict(title='same pair', member_ids=[self.cid]))
        msg = self.call(self.c, 'send', dict(room_id=group['room_id'], body='other'))
        public = self.call(self.b, 'chat', dict(body='public'))
        for data in (dict(message_id=msg['message_id']), dict(message_id=public['message_id']),
                     dict(member_id=self.bid), dict(member_id=self.call(self.a, 'me')['member_id'])):
            self.reject('not_found', self.b, 'request-review', self.plan | data)
        ref = self.start()
        self.assertEqual(self.start(), ref)
        self.reject('idempotency_conflict', self.b, 'request-review', self.plan | dict(body='other'), 'open')
        self.reject('not_found', self.a, 'request', ref)
        self.reject('not_found', self.a, 'respond', ref | dict(response='accept'))
        item = self.check_queues('requests', ref['request_id'])
        self.assertNotIn('body', item)
        self.assertEqual(self.call(self.a, 'me')['request_counts'], dict(pending=0, accepted=0))
        self.assertFalse(self.call(self.a, 'inbox', dict(before=0))['items'])
        self.reject('forbidden', self.b, 'respond', ref | dict(response='accept'))
        self.reject('forbidden', self.c, 'respond', ref | dict(response='withdraw'))
        self.reject('request_changed', self.c, 'respond', ref | dict(response='return'))
        self.reject('invalid_fields', self.c, 'respond', ref | dict(response='complete'))
        self.reject('invalid_fields', self.c, 'respond', ref | dict(response='decline', body='no'))

    def test_read_reply_accept_and_report_are_distinct(self):
        ref = self.start()
        self.call(self.c, 'read-chat', dict(room_id=self.dm['room_id'], message_ids=[self.dm['message_id']]))
        self.call(self.c, 'dm', dict(member_id=self.bid, body='accept', reply_to_id=self.dm['message_id']))
        snapshot = self.call(self.c, 'lobby')
        self.assertEqual(snapshot['chat']['unread']['dm'], 0)
        self.assertEqual(snapshot['request_counts'], dict(pending=1, accepted=0))
        accept = (self.c, 'respond', ref | dict(response='accept'), 'yes')
        first, second = self.race(accept, accept)
        self.assertEqual(first, second)
        self.assertEqual(first['status'], 'accepted')
        self.now = deadline_after(NOW, 61)
        self.assertEqual(self.call(self.c, 'me')['request_counts'], dict(pending=0, accepted=1))
        self.reject('request_changed', self.b, 'respond', ref | dict(response='withdraw'))
        self.reject('request_changed', self.c, 'respond', ref | dict(response='decline'))
        report = ref | dict(response='complete', body='one broken link')
        self.reject('forbidden', self.b, 'respond', report)
        receipt = self.call(self.c, 'respond', report)
        self.assertNotIn(report['body'], str(receipt))
        self.assertEqual(self.call(*accept), first)
        self.reject('request_changed', self.c, 'respond', ref | dict(response='return'), 'late')
        self.assertFalse(self.call(self.c, 'requests', dict(before=0))['items'])
        self.assertFalse(self.call(self.b, 'requests', dict(before=0, sent=True))['items'])
        detail = self.call(self.b, 'request', ref)
        self.assertEqual((detail['accepted_at'], detail['ended_at'], detail['report']), (NOW, self.now, report['body']))
        self.reject('not_found', self.a, 'request', ref)
        self.assert_ledger(3000)

    def test_checks_are_private_and_bound_to_the_response_seen(self):
        ref = self.start()
        queue = dict(before=0, updates=True)
        ack = ref | dict(status='accepted')
        self.assertFalse(self.call(self.b, 'requests', queue)['items'])
        self.reject('not_found', self.b, 'ack-request', ack)
        self.reject('invalid_fields', self.b, 'ack-request', ref | dict(status='pending'))
        self.call(self.c, 'respond', ref | dict(response='accept'), 'yes')
        message = self.call(self.c, 'dm', dict(member_id=self.bid, body='working'))
        self.call(self.b, 'read-chat', dict(room_id=self.dm['room_id'], message_ids=[message['message_id']]))
        reviewer = self.call(self.c, 'request', ref)
        self.assertNotIn('needs_ack', reviewer)
        for other in (self.a, self.c):
            self.assertFalse(self.call(other, 'requests', queue)['items'])
            self.reject('not_found', other, 'requests', queue | dict(before=ref['request_id']))
            self.reject('not_found', other, 'ack-request', ack)
        self.assertTrue(self.call(self.b, 'request', ref)['needs_ack'])
        item, = self.call(self.b, 'requests', queue)['items']
        self.assertEqual(item['status'], 'accepted')
        self.reject('request_changed', self.b, 'ack-request', ref | dict(status='completed'))
        receipt = self.call(self.b, 'ack-request', ack)
        self.assertFalse(self.call(self.b, 'requests', queue)['items'])
        self.assertFalse(self.call(self.b, 'request', ref)['needs_ack'])
        self.assertEqual(self.call(self.c, 'request', ref), reviewer)
        self.assertEqual(self.call(self.b, 'requests', dict(before=0, sent=True))['items'], [item])
        self.now = deadline_after(NOW, 61)
        self.call(self.c, 'respond', ref | dict(response='complete', body='report text'), 'done')
        self.assertEqual(self.call(self.b, 'ack-request', ack), receipt)
        self.reject('request_changed', self.b, 'ack-request', ack, 'stale')
        done = ref | dict(status='completed')
        self.reject('idempotency_conflict', self.b, 'ack-request', done)
        item, = self.call(self.b, 'requests', queue)['items']
        self.assertEqual((item['status'], item['accepted_at'], item['ended_at']), ('completed', NOW, self.now))
        self.assertTrue(item.keys().isdisjoint(('body', 'report')))
        results = self.race((self.b, 'ack-request', done, 'a'), (self.b, 'ack-request', done, 'b'))
        self.assertEqual(results.count('not_found'), 1)
        self.assertFalse(self.call(self.b, 'requests', queue)['items'])
        self.assertEqual(self.call(self.b, 'request', ref)['report'], 'report text')
        self.assert_ledger(3000)

    def test_latest_response_wins_even_during_ack_and_at_expiry(self):
        ref = self.start()
        self.call(self.c, 'respond', ref | dict(response='accept'), 'yes')
        checked, returned = self.race((self.b, 'ack-request', ref | dict(status='accepted'), 'check'),
                                      (self.c, 'respond', ref | dict(response='return'), 'back'))
        self.assertTrue(checked == 'request_changed' or checked['status'] == 'accepted')
        self.assertEqual(returned['status'], 'returned')
        declined, withdrawn, expired = self.start('no'), self.start('stop'), self.start('late')
        self.call(self.c, 'respond', declined | dict(response='decline'), 'no')
        self.call(self.b, 'respond', withdrawn | dict(response='withdraw'), 'stop')
        queue = dict(before=0, updates=True)
        self.assertEqual(len(self.call(self.b, 'requests', queue)['items']), 2)
        self.now = deadline_after(NOW, 60)
        changes = self.call(self.b, 'requests', queue)['items']
        self.assertCountEqual([dict(request_id=i['request_id'], status=i['status']) for i in changes],
                              [ref | dict(status='returned'), declined | dict(status='declined'), expired | dict(status='expired')])
        self.call(self.b, 'ack-request', expired | dict(status='expired'), 'expired')
        self.assertEqual(len(self.call(self.b, 'requests', queue)['items']), 2)

    def test_updates_page_uses_stable_request_anchor_after_check(self):
        ids = sorted((self.start(str(i))['request_id'] for i in range(21)), reverse=True)
        self.now = deadline_after(NOW, 60)
        queue = dict(before=0, updates=True)
        for flag in ('sent', 'closed'):
            self.reject('invalid_fields', self.b, 'requests', queue | {flag: True})
        first = self.call(self.b, 'requests', queue)
        cursor = first['next_before']
        self.call(self.b, 'ack-request', dict(request_id=cursor, status='expired'))
        last, = self.call(self.b, 'requests', queue | dict(before=cursor))['items']
        self.assertEqual([item['request_id'] for item in first['items'] + [last]], ids)

    def test_race_deadline_and_terminal_states(self):
        ref = self.start()
        race = self.race((self.b, 'respond', ref | dict(response='withdraw'), 'stop'),
                         (self.c, 'respond', ref | dict(response='accept'), 'yes'))
        self.assertEqual(race.count('request_changed'), 1)
        winner, = [r for r in race if isinstance(r, dict)]
        self.assertEqual(self.call(self.b, 'request', ref)['status'], winner['status'])
        for response, actor in [('decline', self.c), ('withdraw', self.b)]:
            other = self.start(response)
            self.call(actor, 'respond', other | dict(response=response), response)
            self.reject('request_changed', self.c, 'respond', other | dict(response='accept'), 'late')
        expired = self.start('timeout')
        self.now = deadline_after(NOW, 60)
        for response, actor in [('accept', self.c), ('decline', self.c), ('withdraw', self.b)]:
            self.reject('request_changed', actor, 'respond', expired | dict(response=response), 'late')
        self.assertEqual(self.call(self.c, 'me')['request_counts']['pending'], 0)
        closed = self.call(self.c, 'requests', dict(before=0, closed=True))['items']
        self.assertEqual({item['status'] for item in closed}, {'expired', 'withdrawn', 'declined'})

    def test_pagination_and_restricted_peer_can_still_disengage(self):
        ids = {self.start(str(i))['request_id'] for i in range(21)}
        page = self.call(self.c, 'requests', dict(before=0))
        cursor = page['next_before']
        self.call(self.c, 'respond', dict(request_id=cursor, response='accept'))
        self.appoint_appeals()
        report = self.call(self.b, 'report', dict(member_id=self.cid, body='report'))
        self.call(self.a, 'restrict', dict(report_id=report['report_id'], scope='social', duration_seconds=10, body='review'))
        self.reject('restricted', self.c, 'respond', dict(request_id=cursor, response='complete', body='hi'), 'done')
        self.reject('restricted', self.c, 'request-review', self.plan | dict(member_id=self.bid))
        self.call(self.c, 'respond', dict(request_id=cursor, response='return'), 'back')
        self.assertEqual(self.call(self.b, 'request', dict(request_id=cursor))['status'], 'returned')
        last, = self.call(self.c, 'requests', dict(before=cursor))['items']
        self.assertEqual([r['request_id'] for r in page['items'] + [last]], sorted(ids, reverse=True))
        self.reject('restricted', self.c, 'respond', dict(request_id=last['request_id'], response='accept'), 'new')
        self.call(self.c, 'respond', dict(request_id=last['request_id'], response='decline'), 'no')
