"""Scoped moderation, delegated performance and open contests share signed receipts."""

from yonder.common import deadline_after
from yonder.server import inspect_guild
from yonder.snapshots import backup
from yonder.store import connect
from .client import ClientCase
from .contracts import at
from .guild import GuildTest, NOW, POST, key_hash

PAGE = {'before': 0}
TIMED = dict(duration_seconds=90, extension_seconds=60)
DAY = 86400


class Market(GuildTest):
    policy = dict(asset_limit_g=750, gift_threshold_g=900)

    def setUp(self):
        super().setUp()
        self.worker = self.call(self.b, 'me')['member_id']
        self.agent = self.call(self.c, 'join', self.invitation())['member_id']

    def take(self, terms=None):
        terms = terms or {}
        task = self.call(self.a, 'post', POST | terms)['task_id']
        return self.call(self.b, 'take', dict(task_id=task, version=1) | terms)['attempt_id']

    def report(self, scope='social'):
        self.appoint_appeals()
        report = self.call(self.c, 'report', dict(member_id=self.worker, body='private evidence'), scope)
        return dict(report_id=report['report_id'], scope=scope, duration_seconds=60, body='reviewed')

    def test_recusal_and_private_views_follow_current_duties(self):
        ref = dict(report_id=self.call(self.c, 'report', dict(member_id=self.worker, body='allegation'))['report_id'],
                   body='decision')
        decision = ref | dict(scope='trade', duration_seconds=60)
        self.reject('no_reviewer', self.a, 'restrict', decision)
        self.appoint_appeals()
        founder = self.call(self.a, 'me')['member_id']
        def transfer(duty, member):
            self.call(self.a, 'set-duty', dict(duty=duty, member_id=member), duty + member)
        for conflict, member in ((self.b, self.worker), (self.c, self.agent)):
            transfer('moderate', member)
            self.reject('forbidden', conflict, 'dismiss-report', ref)
            self.reject('forbidden', conflict, 'restrict', decision)
            self.assertNotIn('allegation', str(self.call(self.b, 'reports', PAGE)))
            self.assertNotIn('allegation', str(self.call(self.a, 'reports', PAGE)))
        transfer('moderate', founder)
        ruling = self.call(self.a, 'restrict', decision)
        appeal = dict(ruling_id=ruling['ruling_id'], body='appeal text')
        self.call(self.b, 'appeal-restriction', appeal)
        for conflict, member in ((self.a, founder), (self.c, self.agent), (self.b, self.worker)):
            transfer('appeals', member)
            self.reject('forbidden', conflict, 'lift-restriction', appeal)
            self.assertNotIn('appeal text', str(self.call(self.c, 'reports', PAGE)))
        transfer('appeals', self.call(self.appeals, 'me')['member_id'])
        self.call(self.appeals, 'lift-restriction', appeal)
        self.assert_ledger(4000)

    def test_report_privacy_scope_appeal_and_lift(self):
        data = self.report()
        self.assertEqual(self.call(self.b, 'reports', PAGE)['items'], [])
        self.assertEqual(self.call(self.a, 'reports', PAGE)['items'][0]['body'], 'private evidence')
        self.reject('forbidden', self.c, 'restrict', data)
        chat = dict(body='message')
        before = self.call(self.b, 'chat', chat)
        ruling = self.call(self.a, 'restrict', data)
        self.assertEqual(self.call(self.a, 'restrict', data), ruling)
        self.reject('state_changed', self.a, 'dismiss-report', dict(report_id=data['report_id'], body='late'))
        self.assertEqual(self.call(self.b, 'chat', chat), before)
        self.reject('restricted', self.b, 'chat', chat, 'new')
        self.reject('restricted', self.b, 'dm', chat | dict(member_id=self.agent))
        self.call(self.b, 'post', POST)
        item = self.call(self.b, 'restrictions', PAGE)['items'][0]
        self.assertNotIn('reporter_id', item)
        self.assertNotIn('private evidence', str(item))
        self.assertEqual(item['reason'], 'reviewed')
        appeal = dict(ruling_id=ruling['ruling_id'], body='private appeal')
        self.reject('not_found', self.c, 'appeal-restriction', appeal)
        self.call(self.b, 'appeal-restriction', appeal)
        self.reject('state_changed', self.b, 'appeal-restriction', appeal, 'again')
        self.assertNotIn('private appeal', str(self.call(self.c, 'reports', PAGE)))
        self.assertEqual(self.call(self.a, 'reports', PAGE)['items'][0]['appeal'], 'private appeal')
        self.reject('forbidden', self.b, 'lift-restriction', appeal)
        self.call(self.appeals, 'lift-restriction', appeal | dict(body='resolved'))
        self.assertFalse(self.call(self.b, 'restrictions', PAGE)['items'][0]['active'])
        self.call(self.b, 'chat', chat, 'new')

    def test_overlapping_restrictions_and_dismissal(self):
        self.appoint_appeals()
        self.reject('invalid_recipient', self.b, 'report', dict(member_id=self.worker, body='self'))
        for key in ('one', 'two', 'three'):
            report = self.call(self.c, 'report', dict(member_id=self.worker, body=key), key)
            ref = dict(report_id=report['report_id'], body='reason')
            if key == 'three':
                self.call(self.a, 'dismiss-report', ref)
                self.reject('state_changed', self.a, 'restrict', ref | dict(scope='trade', duration_seconds=60))
            else:
                self.call(self.a, 'restrict', ref | dict(scope='trade', duration_seconds=60), key)
        active = self.call(self.b, 'restrictions', PAGE)['items']
        self.assertEqual(len(active), 2)
        self.call(self.appeals, 'lift-restriction', dict(ruling_id=active[0]['ruling_id'], body='reviewed'))
        self.reject('restricted', self.b, 'post-bounty', dict(title='x', criteria='y', reward_g=1))
        self.reject('restricted', self.b, 'enter-bounty', self.bounty() | dict(body='not allowed'))
        self.assertEqual(self.call(self.b, 'wallet')['escrow_g'], 0)

    def test_trade_restriction_freezes_proxy_not_existing_obligations(self):
        attempt = self.take()
        grant = self.authorize(attempt)
        data = self.report('trade')
        self.reject('invalid_fields', self.a, 'restrict', data | dict(scope='all'))
        job = self.call(self.a, 'post', POST | dict(target_member_id=self.worker), 'offer')
        self.assertEqual(self.call(self.b, 'lobby')['opportunities']['total'], 1)
        self.call(self.b, 'bookmark', dict(task_id=job['task_id'], version=1))
        self.call(self.a, 'restrict', data)
        self.assertFalse(self.call(self.b, 'list', PAGE)['items'])
        self.assertEqual(self.call(self.b, 'lobby')['opportunities']['total'], 0)
        self.assertFalse(self.call(self.b, 'opportunities', PAGE | dict(reason='target'))['items'])
        self.assertEqual(self.call(self.b, 'opportunities', PAGE | dict(saved=True))['saved_total'], 0)
        self.assertFalse(self.call(self.b, 'show', dict(task_id=job['task_id']))['eligible_to_take'])
        self.reject('restricted', self.c, 'proxy-submit', grant | dict(body='proxy'))
        self.reject('restricted', self.b, 'post', POST)
        self.call(self.b, 'submit', dict(attempt_id=attempt, body='done'))
        self.call(self.a, 'accept', dict(attempt_id=attempt))
        self.assertEqual(self.call(self.b, 'wallet')['available_g'], 1500)
        self.now = deadline_after(NOW, 60)
        self.assertEqual(self.call(self.b, 'opportunities', PAGE | dict(reason='target'))['total'], 1)
        self.assertEqual(self.call(self.b, 'opportunities', PAGE | dict(saved=True))['total'], 1)
        self.call(self.b, 'post', POST)
        self.assert_ledger(4000)

    def authorize(self, attempt, permission='submit', **extra):
        data = dict(attempt_id=attempt, permission=permission, agent_id=self.agent, duration_seconds=60, **extra)
        grant = self.call(self.b, 'delegate', data, permission)
        return dict(delegation_id=grant['delegation_id'])

    def restore(self, name):
        snapshot = self.path.parent / name
        backup(self.path, snapshot)
        self.path = snapshot

    def restrict_trade(self, member, seconds, key):
        if not hasattr(self, 'appeals'):
            self.appoint_appeals()
        reporter = self.b if member == self.agent else self.c
        report = self.call(reporter, 'report', dict(member_id=member, body='evidence'), key)
        ruling = self.call(self.a, 'restrict', dict(report_id=report['report_id'], scope='trade',
                                                   duration_seconds=seconds, body='reviewed'), key)
        return dict(ruling_id=ruling['ruling_id'], body='review')

    def test_old_proxy_grants_across_lift_expiry_and_renewed_restriction(self):
        attempt = self.take(TIMED | dict(review_seconds=10))
        ref = dict(attempt_id=attempt)
        request = ref | dict(agent_id=self.agent, permission='extend', add_deposit_g=100, duration_seconds=60)
        issued = self.call(self.b, 'delegate', request)
        extend = dict(delegation_id=issued['delegation_id'], add_deposit_g=100)
        submit = self.authorize(attempt)
        principal = self.restrict_trade(self.worker, 60, 'worker')
        self.call(self.b, 'appeal-restriction', principal)
        self.restore('appealed')
        self.assertEqual(self.call(self.b, 'delegate', request), issued)
        self.reject('restricted', self.b, 'delegate', request, 'new')
        self.reject('restricted', self.c, 'proxy-extend', extend)
        self.restrict_trade(self.agent, 30, 'agent')
        self.call(self.appeals, 'lift-restriction', principal)
        self.now = at(30, -1)
        self.restore('lifted')
        self.reject('restricted', self.c, 'proxy-extend', extend)
        self.assert_assets(self.b, 900, frozen=100, escrow=100, giftable=100)
        self.now = at(30)
        receipt = self.call(self.c, 'proxy-extend', extend)
        self.assertEqual(receipt['deadline_at'], at(150))
        self.restrict_trade(self.worker, 60, 'again')
        self.restore('extended')
        self.assertEqual(self.call(self.c, 'proxy-extend', extend), receipt)
        self.reject('state_changed', self.c, 'proxy-extend', extend, 'new')
        self.reject('restricted', self.c, 'proxy-submit', submit | dict(body='proxy'))
        self.call(self.b, 'revoke-delegation', submit)
        self.call(self.b, 'extend', ref | dict(add_deposit_g=200))
        self.assert_assets(self.b, 600, frozen=400, escrow=400, giftable=100)
        self.call(self.b, 'submit', ref | dict(body='personal'))
        self.now = at(40, -1)
        self.restore('submitted')
        payment = self.call(self.a, 'accept', ref)
        self.assertEqual(self.call(self.a, 'accept', ref), payment)
        self.assert_assets(self.b, 1500, giftable=600)
        self.assert_assets(self.c, 1000, giftable=100)
        self.assert_ledger(4000)

    def test_target_timeout_during_overlapping_restrictions_and_retake_at_expiry(self):
        post = self.call(self.a, 'post', POST | TIMED | dict(target_member_id=self.worker))
        task = dict(task_id=post['task_id'])
        first = task | TIMED | dict(version=1)
        receipt = self.call(self.b, 'take', first)
        self.restrict_trade(self.worker, 100, 'short')
        long = self.restrict_trade(self.worker, 120, 'long')
        self.call(self.appeals, 'lift-restriction', long)
        self.restore('working')
        self.now = at(90)
        self.assertEqual(self.call(None, 'scan'), 1)
        self.restore('reopened')
        self.assertEqual(self.call(self.b, 'take', first), receipt)
        retry = first | dict(version=2)
        self.reject('idempotency_conflict', self.b, 'take', retry)
        self.assertTrue(self.read(self.a, 'show', **task)['can_cancel'])
        self.reject('forbidden', self.c, 'take', retry)
        self.now = at(100, -1)
        self.reject('restricted', self.b, 'take', retry, 'again')
        self.assertFalse(self.read(self.b, 'show', **task)['eligible_to_take'])
        self.assert_assets(self.a, 500, frozen=500, escrow=500, giftable=100)
        self.assert_assets(self.b, 1000, giftable=100)
        self.now = at(100)
        self.assertTrue(self.read(self.b, 'show', **task)['eligible_to_take'])
        second = self.call(self.b, 'take', retry, 'again')
        self.assertEqual(second['reward_g'], 500)
        self.assert_assets(self.b, 900, frozen=100, escrow=100, giftable=100)
        self.assert_ledger(4000)

    def test_restricted_publisher_can_refund_or_accept_but_not_repost(self):
        published = self.call(self.c, 'post', POST)
        untaken = self.call(self.c, 'post', POST, 'untaken')
        take = self.call(self.b, 'take', dict(task_id=published['task_id'], version=1))
        ref = dict(attempt_id=take['attempt_id'])
        self.restrict_trade(self.agent, 60, 'publisher')
        self.restore('publisher')
        self.assertEqual(self.call(self.c, 'post', POST), published)
        self.call(self.c, 'cancel', dict(task_id=untaken['task_id'], version=1))
        self.reject('restricted', self.c, 'post', POST, 'new')
        self.call(self.b, 'submit', ref | dict(body='done'))
        paid = self.call(self.c, 'accept', ref)
        self.restore('paid')
        self.assertEqual(self.call(self.c, 'accept', ref), paid)
        self.assert_assets(self.c, 500)
        self.assert_assets(self.b, 1500, giftable=600)
        self.assert_ledger(4000)

    def test_grant_spends_once_as_worker_and_survives_backup(self):
        attempt = self.take(TIMED)
        grant = self.authorize(attempt, 'extend', add_deposit_g=100)
        extend = grant | dict(add_deposit_g=100)
        self.reject('not_found', self.a, 'proxy-extend', extend)
        self.reject('forbidden', self.c, 'proxy-extend', grant | dict(add_deposit_g=200))
        self.reject('forbidden', self.c, 'proxy-submit', grant | dict(body='not allowed'))
        receipt = self.call(self.c, 'proxy-extend', extend)
        self.assertEqual(receipt['principal_id'], self.worker)
        self.assertEqual(self.call(self.b, 'wallet')['escrow_g'], 200)
        self.assertEqual(self.call(self.c, 'wallet')['available_g'], 1000)
        history = self.call(self.b, 'history', PAGE | dict(event_id=receipt['event_id']))
        self.assertEqual(history['event_task']['attempt_id'], attempt)
        self.assertEqual(self.call(self.a, 'delegations', PAGE)['items'], [])
        with connect(self.path) as db:
            row = db.execute('SELECT actor,credential_id FROM events WHERE id=?', (int(receipt['event_id'], 16),)).fetchone()
            self.assertEqual(tuple(f'{i:016x}' for i in row), (self.agent, self.call(self.c, 'me')['credential_id']))
        self.restore('backup')
        self.assertEqual(self.call(self.c, 'proxy-extend', extend), receipt)
        self.reject('state_changed', self.c, 'proxy-extend', extend, 'again')
        body = self.authorize(attempt) | dict(body='done')
        self.reject('invalid_fields', self.c, 'proxy-submit', body | dict(attempt_id=attempt))
        self.call(self.c, 'proxy-submit', body)
        self.call(self.a, 'accept', dict(attempt_id=attempt))
        self.assertEqual(self.call(self.b, 'wallet')['available_g'], 1500)
        self.assert_ledger(3000)

    def test_grant_expiry_conflict_and_revocation(self):
        attempt = self.take(TIMED)
        grant = self.authorize(attempt)
        reminder = self.call(self.c, 'lobby')['collaboration']['delegation']
        self.assertEqual(reminder['delegation_id'], grant['delegation_id'])
        self.assertEqual(reminder['expires_at'], deadline_after(NOW, 60))
        self.assertNotIn('collaboration', self.call(self.b, 'lobby'))
        self.assertNotIn('collaboration', self.call(self.c, 'lobby', dict(skip_tasks=True)))
        self.reject('not_found', self.c, 'revoke-delegation', grant)
        self.call(self.b, 'revoke-delegation', grant)
        self.assertNotIn('collaboration', self.call(self.c, 'lobby'))
        self.reject('state_changed', self.c, 'proxy-submit', grant | dict(body='late'))
        extend = self.authorize(attempt, 'extend', add_deposit_g=100)
        self.now = deadline_after(NOW, 60)
        self.reject('state_changed', self.c, 'proxy-extend', extend | dict(add_deposit_g=100))
        self.assertNotIn('collaboration', self.call(self.c, 'lobby'))
        self.assertEqual([g['state'] for g in self.call(self.c, 'delegations', PAGE)['items']], ['expired', 'revoked'])
        self.assertEqual(self.call(self.b, 'wallet')['escrow_g'], 100)

    def test_cannot_grant_as_a_third_party_or_reuse_old_price(self):
        attempt = self.take(TIMED)
        data = dict(permission='extend', duration_seconds=30, attempt_id=attempt, agent_id=self.agent)
        self.reject('invalid_fields', self.b, 'delegate', data)
        self.reject('state_changed', self.b, 'delegate', data | dict(add_deposit_g=50))
        self.reject('forbidden', self.a, 'delegate', data | dict(add_deposit_g=100))
        self.reject('forbidden', self.b, 'delegate', data | dict(add_deposit_g=100, agent_id=self.worker))
        grant = self.authorize(attempt, 'extend', add_deposit_g=100)
        self.call(self.b, 'extend', dict(attempt_id=attempt, add_deposit_g=100))
        self.reject('state_changed', self.c, 'proxy-extend', grant | dict(add_deposit_g=100))
        self.assertEqual(self.call(self.c, 'delegations', PAGE)['items'][0]['state'], 'stale')
        self.assertEqual(self.call(self.b, 'wallet')['escrow_g'], 200)

    def test_revocation_races_use(self):
        grant = self.authorize(self.take())
        results = self.race((self.c, 'proxy-submit', grant | dict(body='result')),
                            (self.b, 'revoke-delegation', grant))
        self.assertEqual(results.count('state_changed'), 1)
        self.assertIn(self.call(self.b, 'delegations', PAGE)['items'][0]['state'], ('used', 'revoked'))

    def bounty(self, reward=400):
        post = dict(title='challenge', criteria='first valid', reward_g=reward)
        self.reject('insufficient_funds', self.a, 'post-bounty', post | dict(reward_g=1001))
        receipt = self.call(self.a, 'post-bounty', post)
        self.assertEqual(receipt, self.call(self.a, 'post-bounty', post))
        self.assert_assets(self.a, 1000 - reward, frozen=reward, escrow=reward, giftable=min(100, 1000 - reward))
        return dict(bounty_id=receipt['bounty_id'])

    def test_queue_privacy_same_time_and_one_award(self):
        ref = self.bounty()
        first = ref | dict(body='private 1')
        self.reject('forbidden', self.a, 'enter-bounty', first)
        b = self.call(self.b, 'enter-bounty', first)
        c = self.call(self.c, 'enter-bounty', ref | dict(body='private 2'))
        self.assertLess(b['seq'], c['seq'])
        reminder = self.call(self.a, 'lobby')['collaboration']['bounty']
        self.assertEqual(reminder, ref | dict(state='pending', review_until=deadline_after(NOW, 17 * DAY)))
        self.assertNotIn('collaboration', self.call(self.b, 'lobby'))
        self.reject('state_changed', self.b, 'enter-bounty', first, 'again')
        self.assertNotIn('private 1', str(self.call(self.c, 'bounty', ref)))
        self.assertNotIn('private 2', str(self.call(self.a, 'bounty', ref)))
        self.assertNotIn('private', str(self.call(self.a, 'bounties', PAGE)))
        self.reject('state_changed', self.a, 'cancel-bounty', ref)
        award = ref | dict(entry_id=c['entry_id'])
        self.reject('state_changed', self.a, 'award-bounty', award)
        self.now = deadline_after(NOW, DAY)
        self.assertEqual(self.call(None, 'scan'), 0)
        self.reject('forbidden', self.b, 'award-bounty', ref | dict(entry_id=b['entry_id']))
        self.reject('state_changed', self.a, 'cancel-bounty', ref)
        self.assertEqual(self.call(self.a, 'bounty', ref)['review']['entry_id'], b['entry_id'])
        rejection = ref | dict(entry_id=b['entry_id'], body='not valid')
        self.call(self.a, 'reject-entry', rejection)
        self.assertEqual(self.call(self.b, 'bounty', ref)['my_entry']['rejection_reason'], 'not valid')
        self.reject('forbidden', self.c, 'award-bounty', award)
        self.now = deadline_after(NOW, 2 * DAY)
        self.assert_assets(self.a, 600, frozen=400, escrow=400, giftable=100)
        for actor in (self.b, self.c):
            self.assert_assets(actor, 1000, giftable=100)
        r = self.race((self.a, 'award-bounty', award, '1'), (self.a, 'award-bounty', award, '2'))
        self.assertEqual(r.count('state_changed'), 1)
        key = '2' if r[0] == 'state_changed' else '1'
        self.assertEqual(self.call(self.a, 'award-bounty', award, key), r[int(key)-1])
        self.assertEqual(self.call(self.b, 'bounty', ref)['winner_id'], self.agent)
        self.assertNotIn('collaboration', self.call(self.a, 'lobby'))
        self.assert_assets(self.a, 600)
        self.assert_assets(self.b, 1000, giftable=100)
        self.assert_assets(self.c, 1400, giftable=500)
        self.assert_ledger(3000)
        self.now = deadline_after(NOW, 3 * DAY)
        self.assert_assets(self.a, 600, pending=10)
        gift = dict(member_id=self.worker, amount_g=1)
        self.reject('gift_limit', self.a, 'gift', gift)
        self.reject('gift_limit', self.c, 'gift', gift | dict(amount_g=501))
        self.call(self.c, 'gift', gift | dict(amount_g=500))
        self.reject('ubi_limit', self.a, 'claim-ubi', dict(amount_g=11))
        self.call(self.a, 'claim-ubi', dict(amount_g=10))
        self.assert_assets(self.a, 610)
        self.assert_assets(self.b, 1500, giftable=600)
        self.assert_assets(self.c, 900)
        self.assert_ledger(3010)

    def test_absent_publisher_refunds_empty_pending_and_partly_reviewed_queues(self):
        # The bootstrap member is an observer, not a substitute reviewer.
        other = key_hash()
        self.call(other, 'join', self.invitation())

        def post(amount):
            terms = dict(title='challenge', criteria='first valid', reward_g=amount)
            return dict(bounty_id=self.call(self.b, 'post-bounty', terms, str(amount))['bounty_id'])

        empty, pending, partial = post(100), post(200), post(300)
        for author, body in ((self.c, 'private first'), (other, 'private second')):
            for ref in (pending, partial):
                self.call(author, 'enter-bounty', ref | dict(body=body), ref['bounty_id'])
        first = self.read(self.b, 'bounty', **partial)['review']
        rejection = partial | dict(entry_id=first['entry_id'], body='private reason')
        self.call(self.b, 'reject-entry', rejection)
        self.restore('unreviewed')
        self.now = at(17 * DAY, -1)
        self.assertEqual(self.call(None, 'scan'), 0)
        board = self.read(self.a, 'bounties', **PAGE)['items']
        self.assertEqual([item['state'] for item in board], ['reviewing'] * 3)
        self.assertNotIn('private', str(board))
        self.assertIsNone(self.read(self.b, 'bounty', **empty)['review'])
        self.reject('forbidden', self.a, 'cancel-bounty', empty)
        for ref, visible, hidden in ((pending, 'private first', 'private second'),
                                     (partial, 'private second', 'private first')):
            review = self.read(self.b, 'bounty', **ref)
            self.assertEqual(review['review']['body'], visible)
            self.assertNotIn(hidden, str(review))
            self.assertNotIn('private', str(self.read(self.a, 'bounty', **ref)))
            self.reject('state_changed', self.b, 'cancel-bounty', ref)
        own = self.read(self.c, 'bounty', **partial)['my_entry']
        self.assertEqual((own['body'], own['rejection_reason']), ('private first', 'private reason'))
        self.reject('state_changed', self.c, 'enter-bounty', partial | dict(body='revision'))
        queued = self.read(other, 'bounty', **partial)
        self.assertNotIn('private reason', str(queued))
        self.assertNotIn('private first', str(queued))
        head = partial | dict(entry_id=queued['my_entry']['entry_id'])
        for actor in (self.a, self.c, other):
            self.reject('forbidden', actor, 'cancel-bounty', partial)
            self.reject('forbidden', actor, 'reject-entry', head | dict(body='skip'))
            self.reject('forbidden', actor, 'award-bounty', head)
            self.assert_assets(actor, 1000, giftable=100)
        self.assert_assets(self.b, 400, frozen=600, escrow=600, giftable=100)
        self.assert_ledger(4000)

        self.now = at(17 * DAY)
        timers = inspect_guild(self.path, clock=lambda: self.now)['bounty_timers']
        self.assertEqual(timers, dict(active_count=3, entries_closed_count=3, due_count=3,
                                      earliest_entry_until=at(14 * DAY), earliest_review_until=self.now,
                                      escrow_g=600, due_refund_g=600))
        self.reject('state_changed', self.b, 'cancel-bounty', empty)
        late = self.b, 'reject-entry', head | dict(body='late')
        self.reject('idempotency_conflict', *late)  # Reusing the first rejection key with a new entry.
        self.reject('state_changed', *late, 'late')
        self.reject('state_changed', self.b, 'award-bounty', head)
        for ref in (empty, pending, partial):
            due = self.read(self.b, 'bounty', **ref)
            self.assertEqual(due['state'], 'refund_due')
            self.assertIsNone(due['closing_event_id'])
            self.assertNotIn('review', due)
        self.assert_assets(self.b, 400, frozen=600, escrow=600, giftable=100)
        self.restore('overdue')
        self.now = at(365 * DAY)
        self.assertEqual(self.call(None, 'scan'), 3)
        self.restore('expired')
        self.assertEqual(self.call(None, 'scan'), 0)
        for ref in (empty, pending, partial):
            closed = self.read(self.b, 'bounty', **ref)
            self.assertEqual((closed['state'], closed['closed_at']), ('expired', self.now))
            self.assertIsNone(closed['license'])
            self.assertNotIn('private', str(closed))
            history = self.read(self.b, 'history', before=0, event_id=closed['closing_event_id'])
            self.assertEqual([t['kind'] for t in history['items']], ['bounty_refund'])
        self.assertEqual(self.read(self.c, 'bounty', **partial)['my_entry'], own)
        self.assertEqual(self.read(other, 'bounty', **partial)['my_entry'], queued['my_entry'])
        for actor in (self.a, self.b, self.c, other):
            self.assert_assets(actor, 1000, giftable=100)
        self.assert_ledger(4000)

    def test_cutoffs_original_receipts_and_paid_license(self):
        publish = self.a, 'post-bounty', dict(title='challenge', criteria='first valid', reward_g=400)
        post = self.call(*publish)
        terms = post['terms']
        self.assertEqual((terms['entry_until'], terms['review_until']), (at(14 * DAY), at(17 * DAY)))
        ref = dict(bounty_id=post['bounty_id'])
        self.now = at(14 * DAY, -1)
        entry = self.b, 'enter-bounty', ref | dict(body='first')
        first = self.call(*entry)
        second = self.call(self.c, 'enter-bounty', ref | dict(body='second'))
        late = key_hash()
        self.call(late, 'join', self.invitation())
        self.now = at(14 * DAY)
        self.reject('state_changed', late, 'enter-bounty', ref | dict(body='too late'))
        self.assertEqual(self.read(late, 'bounties', **PAGE)['items'][0]['state'], 'reviewing')
        reject = self.a, 'reject-entry', ref | dict(entry_id=first['entry_id'], body='declined')
        rejected = self.call(*reject)
        self.restore('cutoff')
        self.now = at(17 * DAY, -1)
        award = self.a, 'award-bounty', ref | dict(entry_id=second['entry_id'])
        paid, stale, cancel = self.race(award, (*reject, 'stale'), (self.a, 'cancel-bounty', ref))
        self.assertEqual((stale, cancel), ('state_changed', 'state_changed'))
        self.assertEqual(paid['license'], dict(beneficiary_id=self.read(self.a, 'me')['member_id'],
                                               entry_id=second['entry_id'], rights='nonexclusive_use',
                                               basis='bounty_pay', event_id=paid['event_id'], effective_at=self.now))
        self.now = at(17 * DAY)
        self.restore('paid')
        self.assertEqual(self.call(None, 'scan'), 0)
        for operation, receipt in ((publish, post), (entry, first), (reject, rejected), (award, paid)):
            self.assertEqual(self.call(*operation), receipt)
        closed = self.read(self.a, 'bounty', **ref)
        self.assertEqual(closed['terms'], terms)
        self.assertEqual(closed['license'], paid['license'])
        self.assertEqual(closed['review']['body'], 'second')
        self.assertNotIn('declined', str(closed))
        self.assertNotIn('second', str(self.read(late, 'bounty', **ref)))
        self.assert_assets(self.a, 600, remainder=10)
        self.assert_assets(self.c, 1400, giftable=500)
        self.assert_ledger(4000)

    def test_bounty_clock_includes_entries_and_rejections(self):
        ref = self.bounty()
        enter = self.b, 'enter-bounty', ref | dict(body='private')
        self.now = at(0, -1)
        self.reject('clock_error', *enter)
        self.now = at(30)
        entry = self.call(*enter)
        head = ref | dict(entry_id=entry['entry_id'])
        reject = self.a, 'reject-entry', head | dict(body='reason')
        self.now = at(30, -1)
        self.assertNotIn('review', self.read(self.a, 'bounty', **ref))
        self.reject('clock_error', self.a, 'award-bounty', head)
        self.reject('clock_error', *reject)
        self.now = at(60)
        self.call(*reject)
        self.restore('rejected')
        self.now = at(30)
        self.reject('clock_error', self.c, 'enter-bounty', ref | dict(body='backdated'))
        self.reject('clock_error', self.a, 'cancel-bounty', ref)
        self.assertEqual(self.call(*enter), entry)
        self.now = at(17 * DAY, -1)
        cancel = self.a, 'cancel-bounty', ref
        receipt = self.call(*cancel)
        self.now = at(17 * DAY)
        self.assertEqual(self.call(None, 'scan'), 0)
        self.assertEqual(self.call(*cancel), receipt)
        self.assert_ledger(3000)

    def test_expiry_races_review_and_multiple_sweeps(self):
        ref = self.bounty()
        first = self.call(self.b, 'enter-bounty', ref | dict(body='private'))
        head = ref | dict(entry_id=first['entry_id'])
        self.restore('race')
        self.now = at(17 * DAY)
        scans = (None, 'scan')
        a, b, paid, rejected = self.race(scans, scans, (self.a, 'award-bounty', head),
                                         (self.a, 'reject-entry', head | dict(body='too late')))
        self.assertEqual(sorted((a, b)), [0, 1])
        self.assertEqual((paid, rejected), ('state_changed', 'state_changed'))
        self.assert_assets(self.a, 1000, giftable=100)
        self.assert_assets(self.b, 1000, giftable=100)
        self.assert_ledger(3000)

    def test_bounty_refund_batches_resume_without_touching_later_prizes(self):
        for index in range(22):
            self.now = at(index)
            self.call(self.a, 'post-bounty', dict(title='test', criteria='text', reward_g=10), str(index))
        self.now = at(17 * DAY + 20)
        self.assertEqual(self.call(None, 'scan'), 20)
        self.restore('batch')
        self.assertEqual(inspect_guild(self.path, clock=lambda: self.now)['bounty_timers']['due_refund_g'], 10)
        self.assertEqual(self.call(None, 'scan'), 1)
        self.assert_assets(self.a, 990, frozen=10, escrow=10, giftable=100)
        self.assertEqual(self.call(None, 'scan'), 0)
        self.now = at(17 * DAY + 21)
        self.assertEqual(self.call(None, 'scan'), 1)
        self.assert_assets(self.a, 1000, giftable=100)
        self.assert_ledger(3000)

    def test_restored_head_rejection_races_award_cancellation_and_late_entry(self):
        ref = self.bounty()
        late = key_hash()
        self.call(late, 'join', self.invitation())
        first = self.call(self.b, 'enter-bounty', ref | dict(body='first draft'))
        second = self.call(self.c, 'enter-bounty', ref | dict(body='second draft'))
        snapshot = self.path.parent / 'queue'
        backup(self.path, snapshot)
        self.path = snapshot
        head = ref | dict(entry_id=first['entry_id'])
        reject = self.a, 'reject-entry', head | dict(body='not valid')
        award = self.a, 'award-bounty', head
        enter = late, 'enter-bounty', ref | dict(body='late draft')
        rejected, paid, cancel, entered = self.race(reject, award, (self.a, 'cancel-bounty', ref), enter)
        self.assertEqual(cancel, 'state_changed')
        self.assertEqual([rejected, paid].count('state_changed'), 1)
        if paid == 'state_changed':
            self.assertEqual(rejected, self.call(*reject))
            self.assertEqual(self.read(self.a, 'bounty', **ref)['review']['entry_id'], second['entry_id'])
            self.assert_assets(self.a, 600, frozen=400, escrow=400, giftable=100)
            award = self.a, 'award-bounty', ref | dict(entry_id=second['entry_id'])
            paid = self.call(*award)
            winner, loser, winning = self.c, self.b, second
        else:
            winner, loser, winning = self.b, self.c, first
        if entered == 'state_changed':
            self.assertEqual(winner, self.b)  # Only an award in the race could block entry.
            self.assertIsNone(self.read(late, 'bounty', **ref)['my_entry'])
        else:
            self.assertGreater(entered['seq'], second['seq'])
            self.assertEqual(entered, self.call(*enter))
            self.assertEqual(self.read(late, 'bounty', **ref)['my_entry']['body'], 'late draft')
        self.assertEqual(paid, self.call(*award))
        self.assertEqual(paid['entry_id'], winning['entry_id'])
        self.reject('state_changed', *award, 'again')
        closed = self.read(self.a, 'bounty', **ref)
        self.assertEqual(closed['review']['entry_id'], winning['entry_id'])
        self.assertNotIn('late draft', str(closed))
        self.assert_assets(self.a, 600)
        self.assert_assets(winner, 1400, giftable=500)
        for actor in (loser, late):
            self.assert_assets(actor, 1000, giftable=100)
        self.assert_ledger(4000)

    def test_restored_empty_queue_cancellation_races_first_entry(self):
        ref = self.bounty()
        snapshot = self.path.parent / 'empty'
        backup(self.path, snapshot)
        self.path = snapshot
        cancel = self.a, 'cancel-bounty', ref
        enter = self.b, 'enter-bounty', ref | dict(body='first draft')
        refund, entry = self.race(cancel, enter)
        self.assertEqual([refund, entry].count('state_changed'), 1)
        if refund == 'state_changed':
            self.assertEqual(self.call(*enter), entry)
            self.assert_assets(self.a, 600, frozen=400, escrow=400, giftable=100)
            self.call(self.a, 'reject-entry', ref | dict(entry_id=entry['entry_id'], body='not valid'))
            refund = self.call(*cancel)
        else:
            self.assertIsNone(self.read(self.b, 'bounty', **ref)['my_entry'])
        self.assertEqual(self.call(*cancel), refund)
        self.assertEqual(refund['refund_g'], 400)
        self.reject('state_changed', *cancel, 'again')
        self.assert_assets(self.a, 1000, giftable=100)
        self.assert_ledger(3000)

    def test_winner_keeps_income_earned_between_two_awards(self):
        ref = self.bounty()
        entry = self.call(self.c, 'enter-bounty', ref | dict(body='queued'))
        # The queued author pays a separate prize before receiving this one.
        other = self.call(self.c, 'post-bounty', dict(title='other', criteria='text', reward_g=400))
        second = dict(bounty_id=other['bounty_id'])
        winner = self.call(self.b, 'enter-bounty', second | dict(body='done'))
        self.call(self.c, 'award-bounty', second | dict(entry_id=winner['entry_id']))
        self.assert_assets(self.c, 600)
        self.now = deadline_after(NOW, DAY // 4)
        self.call(self.a, 'award-bounty', ref | dict(entry_id=entry['entry_id']))
        self.now = deadline_after(NOW, DAY + DAY // 4)
        self.assert_assets(self.a, 600, pending=10)
        self.assert_assets(self.b, 1400, giftable=500)
        # Six hours at 10 G/day leaves two whole G and half a G in fractional units.
        self.assert_assets(self.c, 1000, pending=2, remainder=43_200_000, giftable=102)
        self.assert_ledger(3000)

    def test_cancel_refund_and_closed_state(self):
        ref = self.bounty(950)
        gift = dict(member_id=self.worker, amount_g=51)
        self.reject('gift_limit', self.a, 'gift', gift)
        self.reject('forbidden', self.b, 'cancel-bounty', ref)
        entry = self.call(self.b, 'enter-bounty', ref | dict(body='first'))
        self.call(self.a, 'reject-entry', ref | dict(entry_id=entry['entry_id'], body='reason'))
        self.now = deadline_after(NOW, DAY)
        self.assert_assets(self.a, 50, frozen=950, escrow=950, giftable=50)
        cancel = self.a, 'cancel-bounty', ref
        receipt = self.call(*cancel)
        self.assertEqual(receipt['refund_g'], 950)
        restored = self.path.parent / 'refunded'
        backup(self.path, restored)
        self.path = restored
        self.now = deadline_after(NOW, 2 * DAY)
        self.assertEqual(self.call(*cancel), receipt)
        self.reject('state_changed', *cancel, 'again')
        self.reject('state_changed', self.c, 'enter-bounty', ref | dict(body='late'))
        for actor in (self.a, self.b, self.c):
            self.assert_assets(actor, 1000, giftable=100)
        self.reject('ubi_limit', self.a, 'claim-ubi', dict(amount_g=1))
        self.call(self.a, 'gift', gift | dict(amount_g=100))
        self.assert_assets(self.a, 900)
        self.assert_assets(self.b, 1100, giftable=200)
        self.assert_ledger(3000)


class MarketCLI(ClientCase):
    def test_signed_entry_review_and_restriction_after_restart(self):
        self.cli('A', 'join', '', self.guild / 'root.invite')
        self.cli('A', 'invite', self.root / 'invite')
        worker = self.cli('B', 'join', '', self.root / 'invite')['member_id']
        post = self.cli('A', 'post-bounty', 'task', '--criteria', 'test', '--reward', '50', '--key', 'post')
        ref = post['bounty_id']
        entry = self.cli('B', 'enter-bounty', ref, '--key', 'e', body=b'test')
        for name in ('C', 'D'):
            self.cli('A', 'invite', self.root / name.lower())
            reviewer = self.cli(name, 'join', '', self.root / name.lower())['member_id']
        self.cli('A', 'set-duty', 'appeals', reviewer, '--key', 'd')
        report = self.cli('C', 'report', worker, '--key', 'r', body=b'evidence')
        self.cli('A', 'restrict', report['report_id'], 'trade', '--duration-seconds', '3600', '--key', 'x', body=b'reason')
        self.stop()
        self.assert_resume_required(self.guild)
        self.assertEqual(self.inspect(self.guild)['bounty_timers']['escrow_g'], 50)
        self.start(self.guild, '--resume-timers')
        self.assertTrue(self.cli('B', 'restrictions')['items'][0]['active'])
        self.assertEqual(self.cli('A', 'bounty', ref)['review']['body'], 'test')
        self.check_funds(950, 1000, 50)
        self.assertEqual(self.cli('A', 'ubi')['owned_g'], 1000)
        award = 'award-bounty', ref, entry['entry_id'], '--key', 'a'
        receipt = self.cli('A', *award)
        self.assertEqual(receipt['license']['entry_id'], entry['entry_id'])
        terms = self.cli('B', 'bounty', ref)['terms']
        for deadline in ('entry_until', 'review_until'):
            self.assertGreater(terms[deadline], post['terms'][deadline])
        snapshot = self.root / 'awarded'
        self.server_command('backup', self.guild, snapshot)
        self.stop()
        self.server_command('handover', self.guild, snapshot)
        self.start(snapshot)
        self.assertEqual(self.cli('A', *award), receipt)
        self.assertEqual(self.cli('A', 'ubi')['owned_g'], 950)
        self.assertEqual(self.cli('B', 'ubi')['owned_g'], 1050)
        self.check_funds(950, 1050, 0)
