from io import BytesIO
import sqlite3
from unittest.mock import patch

from .guild import GuildTest, NOW, POST, key_hash
from yonder import audit, income, store
from yonder.common import DAY_MS, digest
from yonder.secret_files import invite_code
from yonder.genesis import initialize
from yonder.inspection import check_snapshot
from yonder.store import MAX_G, connect
from yonder.originals import Upload
from yonder.service import invoke
from yonder.store import Problem


class Issuance(GuildTest):
    policy = dict(public_fund_g=100000)

    def test_claim_once_and_keep_fractional_income(self):
        self.now = '2030-01-03T09:04:05.000+00:00'  # 30 hours after joining
        claim = (self.a, 'claim-ubi', dict(amount_g=10))
        receipt = self.call(*claim)
        self.assertEqual(self.call(*claim), receipt)
        self.assert_assets(self.a, 1010, pending=2, remainder=DAY_MS // 2)
        self.now = '2030-02-02T03:04:05.000+00:00'
        self.assert_assets(self.b, 1000, pending=300)
        self.assert_ledger(102010)

    def test_balanced_transfers_cannot_hide_an_early_claim(self):
        # Simulate a faulty projection authorizing issuance one millisecond early.
        self.now = '2030-01-02T05:28:04.999+00:00'
        with patch.object(income, 'status', return_value=dict(pending_g=1)):
            self.call(self.b, 'claim-ubi', dict(amount_g=1))
        self.now = '2030-01-04T03:04:05.000+00:00'
        self.call(self.a, 'claim-ubi', dict(amount_g=1))
        with self.assertRaisesRegex(audit.AuditError, 'unearned basic income'):
            self.assert_ledger(102002)

    def test_audit_detects_missing_fractional_accrual(self):
        self.now = '2030-01-02T04:16:05.000+00:00'
        self.call(self.a, 'post', POST)
        original = income.status

        def rounded(*args):
            return dict(original(*args), pending_remainder=0)

        with patch.object(income, 'status', rounded):
            with self.assertRaisesRegex(audit.AuditError, 'basic income projection'):
                self.assert_ledger(102000)


class Commissions(GuildTest):
    job = dict(title='校对', criteria='列出异文', reward_g=100)

    def test_unfunded_worker_can_take_but_restriction_still_applies(self):
        self.call(self.b, 'post', dict(self.job, reward_g=1000))
        worker = self.call(self.b, 'me')['member_id']
        job = self.call(self.a, 'post', dict(self.job, target_member_id=worker))
        task = dict(task_id=job['task_id'])
        self.assertEqual(self.read(self.b, 'opportunities')['items'][0]['deposit_g'], 0)
        self.assertEqual(self.read(self.a, 'show', **task)['terms']['member_filter'],
                         dict(target_member_id=worker, excluded_member_ids=[]))
        view = self.read(self.b, 'show', **task)
        self.assertNotIn('member_filter', view['terms'])
        self.assertTrue(view['eligible_to_take'])
        save = (self.b, 'bookmark', dict(task, version=1))
        saved = self.call(*save)
        self.appoint_appeals()
        self.call(self.c, 'join', self.invitation())
        complaint = self.call(self.c, 'report', dict(member_id=worker, body='check'))
        self.call(self.a, 'restrict', dict(report_id=complaint['report_id'], scope='trade', duration_seconds=60, body='hold'))
        self.assertFalse(self.read(self.b, 'show', **task)['eligible_to_take'])
        self.assertFalse(self.read(self.b, 'opportunities')['items'])
        self.reject('restricted', self.b, 'take', dict(task, version=1))
        self.now = '2030-01-02T03:05:05.000+00:00'
        self.assertEqual(self.read(self.b, 'list', max_deposit_g=0)['items'][0]['task_id'], job['task_id'])
        self.assertEqual(self.read(self.b, 'opportunities', saved=True)['saved_total'], 1)
        self.call(self.b, 'take', dict(task, version=1))
        self.assertEqual(self.call(*save), saved)
        self.reject('not_found', self.b, 'unbookmark', dict(bookmark_id=saved['bookmark_id']))
        self.assert_ledger(4000)

    def test_replay_binds_take_to_exact_version_and_complete_publication(self):
        job = dict(self.job, deposit_g=13, duration_seconds=60, review_seconds=1, fallback_seconds=17,
                   allow_subcontract=False, communication=dict(offline_plan='wait'), tags=['proof'], language='en')
        task = self.call(self.a, 'post', job)['task_id']
        original = dict(task_id=task, version=1)
        first = self.call(self.b, 'take', original)
        self.assertNotIn('specified_terms', first)
        self.call(self.b, 'abandon', dict(attempt_id=first['attempt_id'], body='missing page'))
        self.reject('state_changed', self.b, 'take', original, 'second')
        second = self.call(self.b, 'take', dict(task_id=task, version=2), 'second')
        self.assertEqual(second['deadline_at'], '2030-01-02T03:05:05.000+00:00')
        self.assertEqual(self.call(self.b, 'take', original), first)
        self.assert_ledger(2000)
        with connect(self.path) as db:
            db.execute('BEGIN')
            for statement in ('UPDATE contracts SET reward_g=1', 'INSERT OR REPLACE INTO contracts SELECT * FROM contracts',
                              'UPDATE tasks SET publisher=publisher', 'DELETE FROM originals',
                              'INSERT OR REPLACE INTO originals SELECT * FROM originals'):
                with self.subTest(statement=statement), self.assertRaisesRegex(sqlite3.IntegrityError, 'immutable'):
                    db.execute(statement)
            db.execute('DROP TRIGGER immutable_contracts_UPDATE')
            db.execute('DROP TRIGGER immutable_events_UPDATE')
            for field, value in [('review_seconds', 'true'), ('fallback_seconds', '20'), ('tags', '["other"]'),
                                 ('allow_subcontract', 'true'), ('extra', '1')]:
                db.execute('SAVEPOINT tamper')
                db.execute('UPDATE contracts SET terms=json_set(terms,?,json(?)) WHERE version=2', ('$.' + field, value))
                with self.subTest(field=field), self.assertRaisesRegex(audit.AuditError, 'contract terms'):
                    audit.verify(db)
                db.execute('ROLLBACK TO tamper')
            db.execute('UPDATE events SET request_hash=? WHERE id=?',
                       (store.request_digest(dict(task_id=int(task, 16), version=1)), int(second['event_id'], 16)))
            with self.assertRaisesRegex(audit.AuditError, 'open contract request'):
                audit.verify(db)

    def test_zero_deposit_retake_and_child_are_independent(self):
        self.call(self.c, 'join', self.invitation())
        root = self.call(self.a, 'post', self.job)
        task = dict(task_id=root['task_id'])
        first = self.call(self.b, 'take', dict(task, version=1))['attempt_id']
        child = self.call(self.b, 'post', dict(self.job, parent_attempt_id=first, deposit_g=0, allow_subcontract=False))
        child_task = dict(task_id=child['task_id'], version=1)
        attempt = self.call(self.c, 'take', child_task)['attempt_id']
        self.reject('state_changed', self.c, 'post', dict(self.job, parent_attempt_id=attempt))
        stop = self.call(self.b, 'abandon', dict(attempt_id=first, body='缺页'))
        self.assertEqual(stop['refund_g'], 0)
        second = self.call(self.b, 'take', dict(task, version=2), 'again')['attempt_id']
        self.reject('state_changed', self.b, 'submit', dict(attempt_id=first, body='old'))
        self.assert_ledger(3000)
        self.call(self.c, 'submit', dict(attempt_id=attempt, body='异文'))
        windows = self.read(self.b, 'lobby', skip_tasks=True)['review_windows']
        self.assertEqual(windows['children']['upcoming']['parent_attempt_id'], first)
        self.assertEqual(windows['children']['upcoming']['task_id'], child['task_id'])
        paid = self.call(self.b, 'accept', dict(attempt_id=attempt))
        self.assertEqual(self.call(self.b, 'accept', dict(attempt_id=attempt)), paid)
        view = self.read(self.c, 'show', task_id=child['task_id'])
        self.assertEqual(view['parent_attempt_id'], first)
        self.assertEqual(view['license']['beneficiary_id'], self.call(self.b, 'me')['member_id'])
        self.assertNotIn('license', self.read(self.a, 'show', task_id=child['task_id']))
        self.assertEqual(self.read(self.b, 'attempts', closed=True)['items'][0]['attempt_id'], first)
        self.assertEqual(self.read(self.b, 'work')['items'][0]['attempt_id'], second)
        self.assert_assets(self.b, 900)
        self.assert_assets(self.c, 1100)
        with connect(self.path, readonly=True) as db:
            self.assertFalse(db.execute('SELECT 1 FROM accounts WHERE kind=2').fetchone())
        self.assert_ledger(3000)

    def test_dispute_shortcuts_follow_the_latest_offer_on_both_sides(self):
        task = self.call(self.a, 'post', self.job)['task_id']
        attempt = self.call(self.b, 'take', dict(task_id=task, version=1))['attempt_id']
        self.call(self.b, 'submit', dict(attempt_id=attempt, body='private submission'))
        case = self.call(self.a, 'dispute', dict(attempt_id=attempt, body='reason'))

        def status(member, role):
            item, = self.read(member, 'lobby', skip_tasks=True)['collaboration']['disputes']
            self.assertEqual((item['task_id'], item['attempt_id'], item['role'], item['count']), (task, attempt, role, 1))
            self.assertEqual(item['release_at'], self.read(member, 'show', task_id=task)['auto_release']['release_at'])
            return item['offer_status']

        self.assertEqual(status(self.b, 'worker'), 'no_offer')
        offer = dict(attempt_id=attempt, publisher_refund_g=100)
        first = self.call(self.a, 'propose', dict(offer, after_id=case['event_id']))
        self.assertEqual(status(self.b, 'worker'), 'incoming')
        reply = self.call(self.b, 'propose', dict(offer, after_id=first['event_id']))
        self.assertEqual(status(self.a, 'publisher'), 'incoming')
        self.assertEqual(status(self.b, 'worker'), 'outgoing')
        self.call(self.a, 'settle', dict(offer, offer_id=reply['event_id']))
        closed = self.read(self.a, 'attempt', attempt_id=attempt)
        self.assertEqual((closed['worker_reward_g'], closed['closing']['publisher_refund_g']), (0, 100))
        refund, = self.read(self.a, 'history', attempt_id=attempt)['items']
        self.assertEqual((refund['event_id'], refund['kind']), (closed['closing_event_id'], 'return'))
        for member in (self.a, self.b):
            self.assertNotIn('collaboration', self.read(member, 'lobby', skip_tasks=True))

    def test_a_page_of_expired_work_cannot_hide_a_live_promise(self):
        for i in range(22):
            data = dict(self.job, reward_g=1, duration_seconds=120 if i == 21 else 60)
            task = self.call(self.a, 'post', data, str(i))['task_id']
            last = self.call(self.b, 'take', dict(task_id=task, version=1), str(i))['attempt_id']
        self.now = '2030-01-02T03:05:06.000+00:00'
        page = self.read(self.b, 'work')
        self.assertTrue(all(item['state'] == 'pending_timeout' for item in page['items']))
        self.assertEqual(page['counts'], {'working': 1, 'pending_timeout': 21})
        lobby = self.read(self.b, 'lobby', skip_tasks=True)['work']
        self.assertTrue(lobby['first']['pending_timeout'])
        for current in (page['next_working'], lobby['next_working']):
            self.assertEqual((current['attempt_id'], current['remaining_seconds']), (last, 59))
            self.assertEqual(current['deadline_at'], self.read(self.b, 'show', task_id=task)['deadline_at'])
        self.now = '2030-01-02T03:06:05.000+00:00'
        self.assertNotIn('next_working', self.read(self.b, 'work'))
        self.assertIsNone(self.read(self.b, 'lobby', skip_tasks=True)['work']['next_working'])

    def test_extension_is_exact_mutual_consent_not_an_execution_pause(self):
        agent = self.call(self.c, 'join', self.invitation())['member_id']
        task = dict(task_id=self.call(self.a, 'post', self.job)['task_id'])
        take = self.call(self.b, 'take', dict(task, version=1))
        attempt = take['attempt_id']
        ref = dict(attempt_id=attempt)
        proposal = dict(ref, after_id=attempt, extension_seconds=10)
        self.reject('forbidden', self.c, 'extend', proposal)
        self.reject('state_changed', self.a, 'extend', dict(proposal, extension_seconds=518401))
        grant = self.call(self.b, 'delegate', dict(ref, permission='extend', duration_seconds=30, agent_id=agent))
        summary = self.read(self.c, 'lobby', skip_tasks=True)['collaboration']
        self.assertEqual(summary, self.read(self.c, 'lobby')['collaboration'])
        self.assertEqual(summary['delegation']['permission'], 'extend')
        self.assertEqual(summary['delegation']['principal_id'], grant['principal_id'])
        proxy = dict(delegation_id=grant['delegation_id'], extension_seconds=10)
        offer = self.call(self.c, 'proxy-extend', proxy)
        self.assertNotIn('collaboration', self.read(self.c, 'lobby', skip_tasks=True))
        self.assertEqual(self.read(self.a, 'postings')['items'][0]['incoming_extension_seconds'], 10)
        self.assertEqual(offer['deadline_at'], take['deadline_at'])
        confirm = dict(ref, offer_id=offer['event_id'], extension_seconds=10)
        self.reject('state_changed', self.b, 'extend', confirm)
        self.reject('state_changed', self.a, 'extend', dict(confirm, extension_seconds=11))
        changed = self.call(self.a, 'extend', dict(ref, after_id=offer['event_id'], extension_seconds=60))
        self.reject('state_changed', self.a, 'extend', confirm, 'old')
        self.assertEqual(self.read(self.b, 'work')['items'][0]['incoming_extension_seconds'], 60)
        yes = dict(ref, offer_id=changed['event_id'], extension_seconds=60)
        results = self.race((self.b, 'extend', yes), (self.b, 'extend', yes, 'other'))
        self.assertEqual(results.count('state_changed'), 1)
        agreed = next(x for x in results if isinstance(x, dict))
        self.assertEqual(agreed['deadline_at'], changed['proposed_deadline_at'])
        self.assertEqual(self.call(self.c, 'proxy-extend', proxy), offer)
        pending = self.call(self.b, 'extend', dict(proposal, after_id=agreed['event_id']), 'later')
        self.assert_ledger(3000)
        self.now = agreed['deadline_at']
        self.reject('expired', self.a, 'extend', dict(confirm, offer_id=pending['event_id']), 'late')
        self.assertEqual(self.read(self.b, 'attempt', **ref)['state'], 'timed_out')
        self.assertEqual(self.read(self.b, 'show', **task)['version'], 2)
        self.assert_ledger(3000)


class PublicCommissions(GuildTest):
    policy = dict(public_fund_g=500)
    grant_g = 6000

    def test_accrual_starts_at_payment_not_at_funding(self):
        posted = self.call(self.a, 'post', dict(Commissions.job, reward_g=3500))
        task = dict(task_id=posted['task_id'])
        self.call(self.c, 'join', self.invitation())
        self.call(self.c, 'sponsor', dict(task, version=1, amount_g=50))
        self.assert_ledger(18500)
        self.now = '2030-01-03T03:04:05.000+00:00'
        self.assertEqual(self.read(self.a, 'ubi')['pending_g'], 0)
        ref = dict(attempt_id=self.call(self.b, 'take', dict(task, version=2))['attempt_id'])
        self.call(self.b, 'submit', dict(ref, body='异文'))
        self.call(self.a, 'accept', ref)
        self.now = '2030-01-04T03:04:05.000+00:00'
        self.assert_assets(self.a, 2500, pending=10)
        self.assert_assets(self.c, 5950, giftable=950)
        self.call(self.a, 'claim-ubi', dict(amount_g=10))
        self.assert_ledger(18510)

    def test_silence_without_a_panel_returns_each_source(self):
        self.call(self.c, 'join', self.invitation())
        reviewer = self.call(self.b, 'me')['member_id']
        budget = self.call(self.a, 'open-budget', dict(reviewer_id=reviewer, title='目录', amount_g=500))['budget_id']
        periods = dict(review_seconds=1, fallback_seconds=1)
        posted = self.call(self.b, 'post', dict(Commissions.job, budget_id=budget, **periods))
        task = dict(task_id=posted['task_id'])
        self.assertFalse(posted['jury_ready'])
        extra = dict(task, version=1, amount_g=50)
        self.call(self.a, 'sponsor', extra)
        self.assertEqual(self.read(self.a, 'ubi')['reserved_sponsorship_g'], 50)
        claim = self.call(self.c, 'take', dict(task, version=2))
        self.call(self.a, 'close-budget', dict(budget_id=budget))
        self.call(self.c, 'submit', dict(attempt_id=claim['attempt_id'], body='目录'))
        self.now = '2030-01-02T03:04:06.000+00:00'
        self.call(None, 'scan')
        self.assertEqual(self.read(self.b, 'show', **task)['state'], 'disputed')
        self.assert_ledger(18500)
        self.now = '2030-01-04T03:04:07.000+00:00'
        self.call(None, 'scan')
        self.assertEqual(self.call(None, 'scan'), 0)
        for who in (self.b, self.c):
            view = self.read(who, 'show', **task)
            self.assertNotIn('license', view)
            self.assertEqual(view['closing']['initial_refund_to'], 'fund')
            self.assertEqual(view['closing']['worker_reward_g'], 0)
        self.assert_assets(self.a, 6000, giftable=1000)
        self.assertEqual(self.read(self.a, 'fund')['available_g'], 500)
        self.assert_ledger(18500)


class Operations(GuildTest):
    def test_offline_round_upgrade(self):
        import sqlite3
        from contextlib import closing
        from yonder.upgrade import upgrade

        bob = self.read(self.b, 'me')['member_id']
        sent = dict(member_id=bob, body='private')
        receipt = self.call(self.a, 'dm', sent)
        task = self.call(self.a, 'post', POST)['task_id']
        snapshot = self.read(self.a, 'show', task_id=task)
        wallet = self.read(self.a, 'wallet')
        path = self.path / store.DB_NAME
        with closing(sqlite3.connect(path)) as db:
            db.executescript('''DROP TABLE collaborations; DROP TABLE resolutions; DROP TABLE letter_details;
                                ALTER TABLE profiles DROP COLUMN response; PRAGMA user_version=112;''')
        with patch.object(store, 'check_database', side_effect=[None, ValueError('interrupt')]):
            with self.assertRaisesRegex(ValueError, 'interrupt'):
                upgrade(self.path)
        with closing(sqlite3.connect(path)) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone(), (112,))
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_schema WHERE name='resolutions'").fetchone())
        upgrade(self.path)
        self.assertEqual(self.call(self.a, 'dm', sent), receipt)
        self.assertEqual(self.read(self.a, 'show', task_id=task), snapshot)
        self.assertEqual(self.read(self.a, 'wallet'), wallet)
        self.assertEqual(self.read(self.b, 'message', message_id=receipt['message_id'])['body'], 'private')
        self.call(self.c, 'join', self.invitation())
        self.reject('not_found', self.c, 'message', dict(message_id=receipt['message_id']), '')
        self.assertEqual(self.read(self.b, 'me')['member_id'], bob)
        self.call(self.b, 'resolve-chat', dict(room_id=receipt['room_id']))
        with self.assertRaises(ValueError):
            upgrade(self.path)

    def test_small_pages_preserve_the_nodes_order_and_terms(self):
        rules = self.read(self.a, 'lobby')['rules']['contract']
        for i, reward in enumerate((4, 2, 5, 2, 3)):
            task = self.call(self.a, 'post', POST | dict(reward_g=reward), str(i))['task_id']
        terms = self.read(self.b, 'show', task_id=task)['terms']
        self.assertEqual(terms['arbitration']['appeal_seconds'], rules['appeal_seconds'])
        self.assertEqual(terms['dispute']['fallback_seconds'], rules['fallback_seconds'])
        for field in ('duration_seconds', 'review_seconds', 'attempt_limit_seconds', 'execution_seconds',
                      'open_seconds', 'reopen_seconds'):
            self.assertEqual(terms[field], rules[field])
        for sort in ('reward', 'waiting'):
            all_rows = self.read(self.b, 'list', sort=sort)['items']
            self.assertEqual(len(all_rows), 5)
            items, continuation = [], {}
            for expected in (2, 2, 1):
                page = self.read(self.b, 'list', **continuation, sort=sort, page_size=2)
                self.assertEqual(len(page['items']), expected)
                items.extend(page['items'])
                cursor = page['next_before']
                continuation = dict(before=cursor)
            self.assertIsNone(cursor)
            self.assertEqual(items, all_rows)
        for size in (False, 0, -1, 21):
            self.reject('invalid_fields', self.a, 'list', dict(page_size=size))
        self.reject('invalid_fields', self.a, 'post', POST | dict(page_size=2))

    def test_refuse_unrecognized_database(self):
        for field, error in (('SCHEMA_VERSION', 'unsupported schema'),
                             ('CONTRACT_RULES', 'unsupported guild rules'),
                             ('INCOME_POLICY', 'unsupported guild rules')):
            with self.subTest(field=field), patch.object(store, field, -1):
                with self.assertRaisesRegex(ValueError, error):
                    self.call(self.a, 'me')

    def test_evidence_access_stops_when_juror_votes(self):
        juror = next(iter(self.add_jury().values()))
        task = self.call(self.a, 'post', POST)['task_id']
        attempt = self.call(self.b, 'take', dict(task_id=task, version=1))['attempt_id']
        self.call(self.b, 'submit', dict(attempt_id=attempt, body='原文' * 100000))
        case = self.call(self.a, 'dispute', dict(attempt_id=attempt, body='reason'))['case_id']
        seat = self.read(juror, 'lobby', skip_tasks=True)['collaboration']['jury']
        self.assertEqual((seat['task_id'], seat['case_id']), (task, case))
        page = self.read(juror, 'show', task_id=task)
        spec = page['submission']['body']

        def evidence(actor):
            return invoke(self.path, actor, 'show', dict(task_id=task), source=spec['source'], clock=lambda: self.now)

        self.assertEqual(evidence(juror).size, len(('原文' * 100000).encode()))
        self.call(juror, 'vote', dict(attempt_id=attempt, case_id=case, publisher_refund_g=0,
                                     performance='full', liability='none', body='checked'))
        self.assertNotIn('collaboration', self.read(juror, 'lobby', skip_tasks=True))
        with self.assertRaises(Problem) as denied:
            evidence(juror)
        self.assertEqual(denied.exception.code, 'not_found')
        self.assertEqual(evidence(self.a).size, spec['size'])
        self.assert_ledger(5000)

    def test_terms_and_entry_visibility(self):
        self.call(self.c, 'join', self.invitation())
        task = self.call(self.a, 'post', POST)['task_id']
        part = dict(task_id=task)
        self.assertEqual(self.call(self.c, 'show', part)['criteria'], POST['criteria'])
        attempt = self.call(self.b, 'take', dict(task_id=task, version=1))['attempt_id']
        self.reject('not_found', self.c, 'show', part)
        self.call(self.b, 'abandon', dict(attempt_id=attempt, body='stop'))
        self.assertNotEqual(self.call(self.c, 'show', part)['version'], 1)
        bounty = self.call(self.a, 'post-bounty', dict(title='map', criteria='a', reward_g=20))['bounty_id']
        first, second = [self.call(who, 'enter-bounty', dict(bounty_id=bounty, body='map'))['entry_id']
                         for who in (self.b, self.c)]
        read = dict(bounty_id=bounty)
        self.assertEqual(self.call(self.c, 'bounty', read)['my_entry']['entry_id'], second)
        self.assertEqual(self.call(self.a, 'bounty', read)['review']['entry_id'], first)
        self.call(self.a, 'reject-entry', dict(bounty_id=bounty, entry_id=first, body='missing scale'))
        self.assertEqual(self.call(self.a, 'bounty', read)['review']['entry_id'], second)
        self.assertEqual(self.call(self.b, 'bounty', read)['my_entry']['rejection_reason'], 'missing scale')
        self.assert_ledger(3000)

    def test_publication_incomplete_retry_and_original_audit(self):
        notes = {'offline_plan': '🌊', 'contact_method': '私聊'}
        content = '私聊🌊text'
        raw = content.encode()
        def publication(body):
            return POST | dict(criteria=Upload(BytesIO(body), 4, digest('text')), communication=notes)

        self.reject('invalid_original', self.a, 'post', publication(b'tex'))
        self.assert_assets(self.a, 1000)
        self.assertFalse(self.read(self.b, 'list')['items'])
        receipt = self.call(self.a, 'post', publication(b'text'))
        self.assertEqual(receipt, self.call(self.a, 'post', POST | dict(communication=notes)))
        self.assert_assets(self.a, 500, frozen=500, escrow=500)
        self.assert_ledger(2000)
        with connect(self.path) as db:
            db.execute('BEGIN')
            with self.assertRaisesRegex(sqlite3.IntegrityError, 'immutable publication'):
                db.execute('UPDATE originals SET content=? WHERE event_id=?', (raw[:-1] + b'X', int(receipt['event_id'], 16)))
            db.execute('DROP TRIGGER immutable_publication_UPDATE')
            db.execute('UPDATE originals SET content=? WHERE event_id=?', (raw[:-1] + b'X', int(receipt['event_id'], 16)))
            with self.assertRaisesRegex(ValueError, 'ledger audit failed'):
                check_snapshot(db)

    def test_genesis_racing_join_and_immutable_records(self):
        with self.assertRaises(FileExistsError):
            initialize(self.path, 999)
        self.reject('invalid_invite', self.c, 'join', dict(invite=self.root, name='C'))
        self.reject('forbidden', self.b, 'invite', {'invite_hash': digest('code')})
        invite = self.invitation()
        results = self.race(*[(key_hash(), 'join', invite) for _ in range(5)])
        self.assertEqual(results.count('invalid_invite'), 4)
        self.assertEqual(self.call(self.b, 'me')['joined_at'], NOW)
        with connect(self.path) as db:
            for sql in ('DELETE FROM events', 'UPDATE transfers SET amount_g=999'):
                with self.assertRaises(sqlite3.IntegrityError):
                    db.execute(sql)
            self.assertEqual(db.execute('SELECT count(*) FROM members').fetchone()[0], 3)
            dump = '\n'.join(db.iterdump())
            for secret in (invite['invite'], self.root):
                self.assertNotIn(secret, dump)
        self.assert_ledger(3000)

    def test_attempt_receipt_and_immutable_records(self):
        task = {'task_id': self.call(self.a, 'post', POST)['task_id']}
        take = task | {'version': 1}
        claimed = self.call(self.b, 'take', take)
        with connect(self.path) as db:
            for table in ('attempts', 'transfers', 'events'):
                with self.assertRaisesRegex(sqlite3.IntegrityError, 'immutable'):
                    db.execute(f'DELETE FROM {table}')
        self.assertEqual(self.call(self.b, 'take', take), claimed)
        self.assertEqual(self.call(self.a, 'show', task)['deadline_at'], claimed['deadline_at'])
        ref = {'attempt_id': claimed['attempt_id']}
        self.call(self.b, 'submit', ref | {'body': 'done'})
        self.call(self.a, 'accept', ref)
        self.assertEqual(self.call(self.b, 'wallet')['available_g'], 1500)
        self.assert_ledger(2000)

    def test_issuer_only_invite_status_and_revocation(self):
        code = invite_code()
        data = {'invite_hash': digest(code)}
        issued = self.call(self.a, 'invite', data)
        ref = {'invite_id': issued['invite_id']}
        self.reject('forbidden', self.b, 'invites', {})
        self.reject('forbidden', self.b, 'revoke-invite', ref)
        self.reject('unauthorized', self.c, 'revoke-invite', ref)
        self.reject('invalid_key', self.a, 'revoke-invite', ref, '')
        self.reject('invalid_fields', self.a, 'revoke-invite', {'invite_id': code})
        with connect(self.path) as db:
            bootstrap = db.execute('SELECT id FROM invites WHERE issuer IS NULL').fetchone()[0]
        self.reject('not_found', self.a, 'revoke-invite', {'invite_id': f'{bootstrap:016x}'})
        unused, used = self.call(self.a, 'invites', {})['items']
        self.assertEqual(unused, ref | {'state': 'unused', 'created_at': NOW, 'seq': unused['seq']})
        self.assertEqual(used['state'], 'used')
        self.reject('invite_unavailable', self.a, 'revoke-invite', {'invite_id': used['invite_id']})
        receipts = self.race(*[(self.a, 'revoke-invite', ref)] * 3)
        self.assertEqual(len({r['event_id'] for r in receipts}), 1)
        self.assertEqual(receipts[0]['invite_id'], ref['invite_id'])
        self.reject('idempotency_conflict', self.a, 'revoke-invite', {'invite_id': used['invite_id']})
        self.reject('invite_unavailable', self.a, 'revoke-invite', ref, 'again')
        self.assertEqual(self.call(self.a, 'invite', data), issued)
        self.reject('duplicate_invite', self.a, 'invite', data, 'again')
        self.reject('invalid_invite', self.c, 'join', {'invite': code, 'name': 'C'})
        self.reject('unauthorized', self.c, 'me')
        self.assertEqual(self.call(self.b, 'wallet')['available_g'], 1000)
        self.assert_ledger(2000)

    def test_join_and_revoke_have_one_winner(self):
        pending = self.invitation()
        item = self.call(self.a, 'invites', {})['items'][0]
        ref = {'invite_id': item['invite_id']}
        joined, revoked = self.race((self.c, 'join', pending), (self.a, 'revoke-invite', ref))
        state = self.call(self.a, 'invites', {})['items'][0]['state']
        if state == 'used':
            self.assertEqual(revoked, 'invite_unavailable')
            self.assertEqual(joined, self.call(self.c, 'join', pending))
            self.assert_ledger(3000)
        else:
            self.assertEqual(state, 'revoked')
            self.assertEqual(joined, 'invalid_invite')
            self.assertEqual(revoked, self.call(self.a, 'revoke-invite', ref))
            self.assert_ledger(2000)

    def test_invalid_or_unfunded_mutations_are_atomic(self):
        for bad in (True, -1, 0, 1.5, '5', MAX_G + 1, 10**100):
            self.reject('invalid_fields', self.a, 'post', POST | {'reward_g': bad})
            if bad != 0:
                self.reject('invalid_fields', self.a, 'post', POST | {'deposit_g': bad})
        self.reject('invalid_key', self.a, 'post', POST, '')
        self.reject('insufficient_funds', self.a, 'post', POST | {'reward_g': 1001})
        self.assertFalse(self.call(self.a, 'list', {})['items'])
        task = self.call(self.a, 'post', POST | {'deposit_g': 1001})['task_id']
        self.reject('insufficient_funds', self.b, 'take', dict(task_id=task, version=1))
        self.assertEqual(self.call(self.b, 'show', dict(task_id=task))['state'], 'open')
        self.assertEqual(self.call(self.b, 'wallet')['available_g'], 1000)
        with connect(self.path) as db:
            self.assertIsNone(db.execute('SELECT id FROM attempts').fetchone())
            self.assertIsNone(db.execute("SELECT id FROM accounts WHERE kind=2").fetchone())
        self.assert_ledger(2000)

    def test_permissions_version_and_visibility(self):
        self.reject('unauthorized', self.c, 'list', {})
        self.call(self.c, 'join', self.invitation())
        self.reject('invalid_fields', self.c, 'wallet', {'actor': self.a})
        self.reject('invalid_fields', self.b, 'post', POST | {'time': NOW})
        task = self.call(self.b, 'post', POST)['task_id']
        take = dict(task_id=task, version=1)
        self.reject('forbidden', self.b, 'take', take)
        self.reject('state_changed', self.c, 'take', take | {'version': 2})
        ref = dict(attempt_id=self.call(self.c, 'take', take)['attempt_id'])
        self.reject('state_changed', self.b, 'accept', ref)
        deliver = ref | {'body': 'private'}
        self.reject('forbidden', self.b, 'submit', deliver)
        self.call(self.c, 'submit', deliver)
        self.reject('state_changed', self.c, 'submit', deliver, 'again')
        self.reject('forbidden', self.c, 'accept', ref)
        self.reject('forbidden', self.a, 'accept', ref)
        self.reject('not_found', self.a, 'show', {'task_id': task})
        self.assertEqual(len(self.call(self.a, 'history', {})['items']), 1)
        credential = self.call(self.c, 'me')['credential_id']
        self.call(self.c, 'rotate', dict(credential_id=credential, new_key_hash=key_hash()))
        self.reject('unauthorized', self.c, 'submit', deliver)  # even receipt replay
        self.assert_ledger(3000)

    def test_concurrent_claim_and_release_with_rollback(self):
        self.call(self.c, 'join', self.invitation())
        task = self.call(self.a, 'post', POST)['task_id']
        take = dict(task_id=task, version=1)
        players = (self.b, self.c)
        results = self.race(*[(p, 'take', take) for p in players])
        self.assertEqual(results.count('state_changed'), 1)
        loser = results.index('state_changed')
        self.assertEqual(self.call(players[loser], 'wallet')['available_g'], 1000)
        winner = players[1 - loser]
        ref = {'attempt_id': results[1 - loser]['attempt_id']}
        self.call(winner, 'submit', ref | {'body': 'done'})
        with connect(self.path) as db:
            db.execute('''CREATE TRIGGER interrupt BEFORE INSERT ON transfers WHEN NEW.kind=1
                          BEGIN SELECT RAISE(ABORT,'simulate failure after pay'); END''')
            with self.assertRaises(sqlite3.IntegrityError):
                self.call(self.a, 'accept', ref)
            db.execute('DROP TRIGGER interrupt')
            self.assertIsNone(db.execute("SELECT seq FROM transfers WHERE kind=3").fetchone())
        self.assertEqual(self.call(winner, 'wallet')['available_g'], 900)
        self.assertEqual(self.call(self.a, 'show', {'task_id': task})['state'], 'submitted')
        results = self.race(*[(self.a, 'accept', ref, str(i)) for i in range(4)])
        self.assertEqual(results.count('state_changed'), 3)
        index = next(i for i, result in enumerate(results) if isinstance(result, dict))
        self.assertEqual(self.call(self.a, 'accept', ref, str(index)), results[index])
        self.assertEqual(self.call(winner, 'wallet')['available_g'], 1500)
        self.assert_ledger(3000)

    def test_concurrent_identical_retries_and_no_overdraft(self):
        results = self.race(*[(self.a, 'post', POST) for _ in range(4)])
        self.assertEqual(len({r['event_id'] for r in results}), 1)
        results = self.race(*[(self.a, 'post', POST, str(i)) for i in range(4)])
        self.assertEqual(results.count('insufficient_funds'), 3)
        self.assertEqual(self.call(self.a, 'wallet')['available_g'], 0)
        self.assert_ledger(2000)
