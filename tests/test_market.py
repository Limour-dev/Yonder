"""Scoped moderation, delegated performance and open contests share signed receipts."""

from yonder.common import deadline_after
from yonder.store import backup, connect
from .client import ClientCase
from .guild import GuildTest, NOW, POST

PAGE = {'before': 0}
TIMED = dict(duration_seconds=90, extension_seconds=60)


class Market(GuildTest):
    def setUp(self):
        super().setUp()
        self.worker = self.call(self.b, 'me')['member_id']
        self.agent = self.call(self.c, 'join', self.invitation())['member_id']

    def take(self, terms=None):
        terms = terms or {}
        task = self.call(self.a, 'post', POST | terms)['task_id']
        return self.call(self.b, 'take', dict(task_id=task, version=1) | terms)['attempt_id']

    def report(self, scope='social'):
        report = self.call(self.c, 'report', dict(member_id=self.worker, body='private evidence'), scope)
        return dict(report_id=report['report_id'], scope=scope, duration_seconds=60, body='reviewed')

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
        self.call(self.a, 'lift-restriction', appeal | dict(body='resolved'))
        self.assertFalse(self.call(self.b, 'restrictions', PAGE)['items'][0]['active'])
        self.call(self.b, 'chat', chat, 'new')

    def test_overlapping_restrictions_and_dismissal(self):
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
        self.call(self.a, 'lift-restriction', dict(ruling_id=active[0]['ruling_id'], body='reviewed'))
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
        self.assert_ledger(3000)

    def authorize(self, attempt, permission='submit', **extra):
        data = dict(attempt_id=attempt, permission=permission, agent_id=self.agent, duration_seconds=60, **extra)
        grant = self.call(self.b, 'delegate', data, permission)
        return dict(delegation_id=grant['delegation_id'])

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
            row = db.execute('SELECT actor,credential_id FROM events WHERE id=?', (receipt['event_id'],)).fetchone()
            self.assertEqual(tuple(row), (self.agent, self.call(self.c, 'me')['credential_id']))
        snapshot = self.path.parent / 'backup'
        backup(self.path, snapshot)
        self.path = snapshot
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
        self.reject('not_found', self.c, 'revoke-delegation', grant)
        self.call(self.b, 'revoke-delegation', grant)
        self.reject('state_changed', self.c, 'proxy-submit', grant | dict(body='late'))
        extend = self.authorize(attempt, 'extend', add_deposit_g=100)
        self.now = deadline_after(NOW, 60)
        self.reject('state_changed', self.c, 'proxy-extend', extend | dict(add_deposit_g=100))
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

    def bounty(self):
        post = dict(title='challenge', criteria='first valid', reward_g=400)
        self.reject('insufficient_funds', self.a, 'post-bounty', post | dict(reward_g=1001))
        receipt = self.call(self.a, 'post-bounty', post)
        self.assertEqual(receipt, self.call(self.a, 'post-bounty', post))
        self.assertEqual(self.call(self.a, 'ubi')['owned_g'], 1000)
        return dict(bounty_id=receipt['bounty_id'])

    def test_queue_privacy_same_time_and_one_award(self):
        ref = self.bounty()
        first = ref | dict(body='private 1')
        self.reject('forbidden', self.a, 'enter-bounty', first)
        b = self.call(self.b, 'enter-bounty', first)
        c = self.call(self.c, 'enter-bounty', ref | dict(body='private 2'))
        self.assertLess(b['seq'], c['seq'])
        self.reject('state_changed', self.b, 'enter-bounty', first, 'again')
        self.assertNotIn('private 1', str(self.call(self.c, 'bounty', ref)))
        self.assertNotIn('private 2', str(self.call(self.a, 'bounty', ref)))
        self.assertNotIn('private', str(self.call(self.a, 'bounties', PAGE)))
        self.reject('state_changed', self.a, 'cancel-bounty', ref)
        award = ref | dict(entry_id=c['entry_id'])
        self.reject('state_changed', self.a, 'award-bounty', award)
        rejection = ref | dict(entry_id=b['entry_id'], body='not valid')
        self.call(self.a, 'reject-entry', rejection)
        self.assertEqual(self.call(self.b, 'bounty', ref)['my_entry']['rejection_reason'], 'not valid')
        self.reject('forbidden', self.c, 'award-bounty', award)
        r = self.race((self.a, 'award-bounty', award, '1'), (self.a, 'award-bounty', award, '2'))
        self.assertEqual(r.count('state_changed'), 1)
        key = '2' if r[0] == 'state_changed' else '1'
        self.assertEqual(self.call(self.a, 'award-bounty', award, key), r[int(key)-1])
        self.assertEqual(self.call(self.b, 'bounty', ref)['winner_id'], self.agent)
        self.assertEqual(self.call(self.a, 'ubi')['owned_g'], 600)
        self.assertEqual(self.call(self.c, 'ubi')['owned_g'], 1400)
        self.assertEqual(self.call(self.a, 'wallet')['escrow_g'], 0)
        self.assert_ledger(3000)

    def test_cancel_refund_and_closed_state(self):
        ref = self.bounty()
        self.reject('forbidden', self.b, 'cancel-bounty', ref)
        entry = self.call(self.b, 'enter-bounty', ref | dict(body='first'))
        self.call(self.a, 'reject-entry', ref | dict(entry_id=entry['entry_id'], body='reason'))
        self.call(self.a, 'cancel-bounty', ref)
        self.reject('state_changed', self.c, 'enter-bounty', ref | dict(body='late'))
        self.assertEqual(self.call(self.a, 'wallet')['available_g'], 1000)
        self.assert_ledger(3000)


class MarketCLI(ClientCase):
    def test_signed_entry_review_and_restriction_after_restart(self):
        self.cli('A', 'join', '', self.guild / 'root.invite')
        self.cli('A', 'invite', self.root / 'invite')
        worker = self.cli('B', 'join', '', self.root / 'invite')['member_id']
        post = self.cli('A', 'post-bounty', 'task', '--criteria', 'test', '--reward', '50', '--key', 'post')
        ref = post['bounty_id']
        entry = self.cli('B', 'enter-bounty', ref, '--key', 'e', body=b'test')
        report = self.cli('A', 'report', worker, '--key', 'r', body=b'evidence')
        self.cli('A', 'restrict', report['report_id'], 'trade', '--duration-seconds', '3600', '--key', 'x', body=b'reason')
        self.stop()
        self.start(self.guild)
        self.assertTrue(self.cli('B', 'restrictions')['items'][0]['active'])
        self.assertEqual(self.cli('A', 'bounty', ref)['review']['body'], 'test')
        self.cli('A', 'award-bounty', ref, entry['entry_id'], '--key', 'a')
        self.check_funds(950, 1050, 0)
