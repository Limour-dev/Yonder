"""Ledger defects on disposable copies that still pass SQLite's structural checks."""

import json
import re
from unittest.mock import patch

from tests.contracts import ContractCase, DURATION, OPTIONS, POST, at, ballot
from tests.guild import key_hash
from yonder import audit, genesis, income, moderation, snapshots, store, transitions
from yonder.codes import ACTION
from yonder.common import digest, encode, epoch_ms, valid_id
from yonder.secret_files import invite_file


class LedgerAudit(ContractCase):
    policy = dict(asset_limit_g=500, gift_threshold_g=600)

    def damaged(self, problem, sql, params=(), *, rows=1, also=()):
        target = self.path.parent / ('copy-' + key_hash())

        def damage(statement, values):
            # Keep the corruption scenarios readable. Map only action literals in
            # fixture SQL, never arbitrary strings in the receipt or contract.
            statement = re.sub(r"action='([a-z-]+)'", lambda m: f'action={ACTION[m[1]]}', statement)
            params = tuple(int(v, 16) if valid_id(v) else
                           epoch_ms(v) if isinstance(v, str) and v.endswith('+00:00') else
                           bytes.fromhex(v) if isinstance(v, str) and len(v) == 64 else v for v in values)
            if 'action=?' in statement:
                params = (*params[:-1], ACTION[params[-1]])
            return db.execute(statement, params).rowcount
        snapshots.backup(self.path, target)
        with store.connect(target) as db:
            db.execute('BEGIN')
            guards = db.execute("""SELECT name,sql FROM sqlite_master WHERE type='trigger'
                                   AND tbl_name IN ('accounts','events','transfers','contracts',
                                                    'submissions','budgets','bounties','bounty_entries','disputes','offers',
                                                    'reports','rulings',
                                                    'attempts','extensions','failure_notes','delegations','delegation_ends',
                                                    'arbitration_seats','seat_departures','ballots',
                                                    'initial_decisions','appeals')""").fetchall()
            for name, _ in guards:
                db.execute('DROP TRIGGER ' + name)
            self.assertEqual(damage(sql, params), rows)
            for statement, args in also:
                self.assertEqual(damage(statement, args), 1)
            for _, guard in guards:
                db.execute(guard)
            db.commit()
        with store.connect(target, readonly=True) as db:
            db.execute('BEGIN')
            store.check_database(db)
            with self.assertRaisesRegex(audit.AuditError, problem) as failure:
                audit.verify(db)
            self.assertNotIn('private-marker', str(failure.exception))
            self.assertEqual(db.total_changes, 0)

    def test_recovery_authority_and_revocations_are_replayed(self):
        me = self.call(self.b, 'me')
        scope = {k: me[k] for k in ('member_id', 'guild_id', 'node_id')}
        offline = key_hash()
        self.call(self.b, 'enroll-recovery', scope | dict(new_key_hash=offline))
        recovery = scope | dict(new_key_hash=self.c)
        self.reject('forbidden', self.a, 'recover', recovery)
        self.reject('forbidden', self.b, 'recover', recovery)
        self.reject('forbidden', offline, 'recover', recovery | dict(node_id='7' * 16))
        self.reject('credential_used', offline, 'recover', scope | dict(new_key_hash=self.a))
        self.call(offline, 'recover', recovery)
        self.assert_ledger(2000)
        self.damaged('credential state', "UPDATE credentials SET revoked_at=NULL WHERE purpose=1")
        self.damaged('credential request', 'UPDATE credentials SET key_hash=? WHERE key_hash=?', (key_hash(), self.c))

    def test_seed_receipt_and_transfer_must_match_the_founding_commitment(self):
        self.path = self.path.parent / 'funded'
        genesis.initialize(self.path, 1000, public_fund_g=100000)
        self.assert_ledger(100000)
        self.damaged('seed fund', "UPDATE events SET result=json_object('amount_g',99999) WHERE action='seed-fund'",
                     also=[("UPDATE transfers SET amount_g=99999 WHERE kind=15", ())])
        self.damaged('seed fund', "DELETE FROM transfers WHERE kind=15",
                     also=[("DELETE FROM events WHERE action='seed-fund'", ())])

    def test_communication_bound_to_publication_and_reopening(self):
        task = self.call(self.a, 'post', POST | DURATION | dict(communication={'offline_plan': '留言'}))
        self.call(self.b, 'take', dict(task_id=task['task_id'], version=1) | DURATION)
        self.now = at(60)
        self.assertEqual(self.call(None, 'scan'), 1)
        self.assert_ledger(2000)
        self.damaged('post request', "UPDATE contracts SET terms=json_remove(terms,'$.communication') WHERE version=1")
        self.damaged('communication terms', "UPDATE contracts SET terms=json_set(terms,'$.communication.offline_plan',"
                     "'private-marker') WHERE version=2")

    def test_penalty_claim_and_actual_reopening_checked_separately(self):
        jury = list(self.add_jury().values())
        self.start_contract(DURATION | dict(penalty=True))
        self.now = at(30)
        first = self.call(self.b, 'abandon', self.ref | dict(body='private-marker'))
        self.damaged('penalty claim', "UPDATE events SET result=json_set(result,'$.penalty_claim.cap_g',51) "
                     "WHERE action='abandon'")
        for juror in jury[:2]:
            self.call(juror, 'vote', self.ref | dict(case_id=first['case_id'], performance='missing',
                                                      publisher_refund_g=0, deduction_g=50, liability='breach',
                                                      body='private-marker'))
        self.now = at(30 + 172800)
        self.call(None, 'scan')
        self.damaged('deposit split', "UPDATE events SET result=json_set(result,'$.reopening.forfeit_g',49,"
                     "'$.reopening.refund_g',51) WHERE action='award-dispute'")
        self.damaged('non-delivery terms', "UPDATE contracts SET terms=json_remove(terms,'$.penalty') WHERE version=2")

    def test_default_personal_draw_required_even_when_no_one_volunteers(self):
        self.start_contract(DURATION)
        self.assertFalse(self.claim['jury_ready'])
        self.assertEqual(self.show()['terms']['arbitration']['when'], 'automatic_on_dispute_or_review_expiry')
        self.call(self.b, 'submit', self.ref | dict(body='private-marker'))
        self.call(self.a, 'dispute', self.ref | dict(body='private-marker'))
        self.assertFalse(self.show()['arbitration']['panel_formed'])
        self.assert_ledger(2000)
        self.damaged('contract origin', "UPDATE contracts SET terms=json_set(terms,'$.initial_reward_g',1)")
        self.damaged('tree jury at post', "UPDATE events SET result=json_set(result,'$.jury_ready',json('true')) "
                     "WHERE action='post'")

    def test_subcontract_tree_and_private_jury_snapshots_are_reconstructed(self):
        self.start_contract(DURATION | dict(allow_subcontract=True))
        jury = self.add_jury()
        child = self.call(self.b, 'post', POST | dict(parent_attempt_id=self.ref['attempt_id']))
        member, key = next(iter(jury.items()))
        self.assertTrue(child['jury_ready'])
        take = self.call(key, 'take', dict(task_id=child['task_id'], version=1))
        self.assertFalse(take['jury_ready'])
        self.assert_ledger(5000)
        self.damaged('task tree root', 'UPDATE tasks SET root_task_id=id WHERE id=?', (child['task_id'],))
        self.damaged('tree jury at post', "DELETE FROM events WHERE actor=? AND action='volunteer-jury'", (member,))
        self.damaged('tree jury at take', '''UPDATE events SET result=replace(result,'"jury_ready":false',
                     '"jury_ready":true') WHERE id=?''', (take['event_id'],))

    def test_draw_is_replayed_from_prior_volunteers_not_present_membership(self):
        task = dict(task_id=self.call(self.a, 'post', POST)['task_id'])
        volunteers = self.add_jury()
        self.call(self.a, 'sponsor', task | dict(version=1, amount_g=25))
        taken = self.call(self.b, 'take', task | dict(version=2))
        ref = dict(attempt_id=taken['attempt_id'])
        self.call(self.b, 'submit', ref | dict(body='private-marker'))
        self.call(self.a, 'dispute', ref | dict(body='private-marker'))
        juror, key = next(iter(volunteers.items()))
        self.call(key, 'withdraw-jury')
        late = next(iter(self.add_jury(1)))
        self.assert_ledger(6000)
        self.damaged('arbitration_seats record', 'UPDATE arbitration_seats SET juror=? WHERE juror=?', (late, juror))
        self.damaged('public jury at sponsorship', "DELETE FROM events WHERE action='volunteer-jury' AND actor=?", (juror,))

    def test_waiting_timers_and_refunds_replayed_from_original_events(self):
        self.start_contract(DURATION)
        self.now = at(60)
        self.call(None, 'scan')
        self.add_jury()
        self.call(self.a, 'sponsor', self.task | dict(version=2, amount_g=50))
        self.damaged('waiting timer', 'UPDATE tasks SET open_until=?', (at(60),))
        self.damaged('sponsorship reference', 'UPDATE contracts SET sponsor_event_id=NULL WHERE version=3')
        self.damaged('execution windows', "UPDATE contracts SET terms=json_set(terms,'$.execution_until',?) "
                     'WHERE version=2', (at(31 * 86400),))
        self.now = at(60 + 7 * 86400)
        self.assertEqual(self.call(None, 'scan'), 1)
        self.damaged('task expiry', "UPDATE events SET created_at=? WHERE action='expire-task'", (at(61),))
        self.damaged('receipt mismatch', "UPDATE transfers SET destination=? WHERE kind=1 AND source IN (SELECT id FROM attempts)",
                     (self.read(self.a, 'me')['member_id'],))
        self.assert_ledger(5000)

    def test_same_read_snapshot_during_commit(self):
        with store.connect(self.path, readonly=True) as db:
            with self.assertRaisesRegex(audit.AuditError, 'snapshot'):
                audit.verify(db)
            db.execute('BEGIN')
            self.assertEqual(db.execute('SELECT count(*) FROM members').fetchone()[0], 2)
            self.call(self.c, 'join', self.invitation())
            self.assertEqual(audit.verify(db), 2000)
            self.assertEqual(db.total_changes, 0)
        self.assert_ledger(3000)

    def test_overdraft_even_when_later_receipts_cover_it(self):
        a, b = [self.read(key, 'me')['member_id'] for key in (self.a, self.b)]
        first = self.call(self.a, 'gift', dict(member_id=b, amount_g=1))
        self.call(self.b, 'gift', dict(member_id=a, amount_g=2))
        # Final balances would be +1 and +1999; the first debit still fails.
        self.damaged('overdraft at transfer 3', 'UPDATE transfers SET amount_g=1001 WHERE event_id=?',
                     (first['event_id'],))
        self.assert_ledger(2000)

    def test_balanced_wrong_owner_recipient_event_and_reference(self):
        self.start_contract(DURATION)
        self.call(self.b, 'submit', self.ref | dict(body='private-marker'))
        self.call(self.a, 'accept', self.ref)
        a = self.read(self.a, 'me')['member_id']
        self.damaged('account kind or owner', "UPDATE accounts SET owner=? WHERE kind=2", (a,))
        for change, params in [('destination=?', (a,)), ('reference=?', (999999,)),
                               ('event_id=?', (self.claim['event_id'],))]:
            with self.subTest(change=change):
                self.damaged('receipt mismatch', f"UPDATE transfers SET {change} WHERE kind=3", params)
        self.damaged('missing transfer', "DELETE FROM transfers WHERE kind=1")
        self.damaged('invalid financial record', "UPDATE events SET result='private-marker' WHERE action='take'")
        self.damaged('terminal task', "UPDATE tasks SET state=2,completed_at=NULL")
        self.assert_ledger(2000)

    def test_reservations_reopen_and_active_deposit_are_distinct(self):
        task = dict(task_id=self.call(self.a, 'post', POST | DURATION)['task_id'])
        self.add_jury()
        self.call(self.b, 'sponsor', task | dict(version=1, amount_g=75))
        self.assert_ledger(5000)
        self.call(self.b, 'take', task | DURATION | dict(version=2))
        self.assert_ledger(5000)
        self.now = at(60)
        self.assertEqual(self.call(None, 'scan'), 1)
        self.assert_ledger(5000)  # 675 held, only 500 still belongs to the publisher
        self.damaged('escrow balance', 'UPDATE contracts SET reward_g=500 WHERE version=3')
        self.damaged('open task', "UPDATE tasks SET state=4,cancelled_at=?", (self.now,))
        self.call(self.b, 'take', task | DURATION | dict(version=3), 'again')
        self.assert_ledger(5000)

    def test_reopened_funding_must_match_even_skipped_versions(self):
        self.start_contract(DURATION)
        self.now = at(60)
        self.call(None, 'scan')
        self.add_jury()
        self.call(self.b, 'sponsor', self.task | dict(version=2, amount_g=50))
        self.call(self.a, 'sponsor', self.task | dict(version=3, amount_g=25))
        self.assert_ledger(5000)
        # The final pool still holds 675. No one took the intervening versions.
        self.damaged('escrow balance', 'UPDATE contracts SET reward_g=650 WHERE version=2')
        self.damaged('sponsorship terms', '''UPDATE contracts SET terms=(SELECT terms FROM contracts
                     WHERE version=4) WHERE version=3''')
        with store.connect(self.path, readonly=True) as db:
            raw, = db.execute("SELECT result FROM events WHERE action=1").fetchone()
        altered = json.loads(raw) | dict(version=4)
        self.damaged('contract version', "UPDATE events SET result=? WHERE action='timeout'", (json.dumps(altered),))

    def test_priority_decline_is_authorized_timed_and_irreversible(self):
        target = self.read(self.b, 'me')['member_id']
        excluded = self.call(self.c, 'join', self.invitation())['member_id']
        post = self.call(self.a, 'post', POST | DURATION | dict(target_member_id=target, priority_seconds=90,
                                                               excluded_member_ids=[excluded]))
        task = dict(task_id=post['task_id'])
        self.call(self.b, 'take', task | DURATION | dict(version=1))
        self.now = at(60)
        self.call(None, 'scan')
        self.now = at(89)
        self.call(self.b, 'decline-priority', task | dict(version=2))
        take = self.call(self.b, 'take', task | DURATION | dict(version=3), 'again')
        self.call(self.b, 'abandon', dict(attempt_id=take['attempt_id'], body='private-marker'))
        self.assert_ledger(3000)
        for version, old, new in [(1, at(90), at(91)), (2, at(90), at(150)), (2, f'[{int(excluded, 16)}]', '[999999]'),
                                  (3, at(89), at(88)), (4, target, excluded), (4, 'priority_then_open', 'target_only'),
                                  (4, 'priority_declined_at', 'removed'), (4, 'task_only', 'all_children')]:
            with self.subTest(version=version, old=old):
                self.damaged('post request|eligibility terms',
                             'UPDATE contracts SET terms=replace(terms,?,?) WHERE version=?', (old, new, version))
        with self.subTest(change='not the target'):
            self.damaged('priority decline', '''UPDATE events SET actor=?,credential_id=(SELECT id FROM credentials
                         WHERE member_id=?) WHERE action='decline-priority' ''', (excluded, excluded))
        with self.subTest(change='missing receipt time'):
            self.damaged('priority decline', '''UPDATE events SET result=replace(result,?,?)
                         WHERE action='decline-priority' ''', ('priority_declined_at', 'removed'))
        for stamp in (at(59), at(90)):
            with self.subTest(stamp=stamp):
                self.damaged('priority decline', '''UPDATE events SET created_at=?,result=replace(result,?,?)
                             WHERE action='decline-priority' ''', (stamp, at(89), stamp),
                             also=[('UPDATE contracts SET terms=replace(terms,?,?) WHERE version=3', (at(89), stamp))])

    def test_original_filter_and_take_authority_are_independent_checks(self):
        target = self.call(self.c, 'join', self.invitation())['member_id']
        worker = self.read(self.b, 'me')['member_id']
        post = self.call(self.a, 'post', POST | DURATION)
        self.call(self.b, 'take', DURATION | dict(task_id=post['task_id'], version=1))
        for key, options in [('permanent', dict(target_member_id=target)), ('excluded', dict(excluded_member_ids=[worker])),
                             ('priority', dict(target_member_id=target, priority_seconds=1))]:
            other = self.call(self.a, 'post', POST | DURATION | options, key)
            change = 'UPDATE contracts SET terms=(SELECT terms FROM contracts WHERE task_id=?) WHERE task_id=?'
            args = (other['task_id'], post['task_id'])
            with self.subTest(key=key, matching_request=False):
                self.damaged('post request', change, args)
            with self.subTest(key=key, matching_request=True):
                # Even matching the original request fingerprint cannot legitimize this worker.
                swap = 'UPDATE events SET request_hash=(SELECT request_hash FROM events WHERE id=?) WHERE id=?'
                self.damaged('worker eligibility', change, args, also=[(swap, (other['event_id'], post['event_id']))])
            self.call(self.a, 'cancel', dict(task_id=other['task_id'], version=1), key)
        self.assert_ledger(3000)

    def test_sponsorship_cannot_add_or_bypass_a_filter(self):
        worker = self.read(self.b, 'me')['member_id']
        post = self.call(self.a, 'post', POST | DURATION)
        self.add_jury()
        self.call(self.b, 'sponsor', dict(task_id=post['task_id'], version=1, amount_g=25))
        other = self.call(self.a, 'post', POST | DURATION | dict(target_member_id=worker), 'direct')
        self.assert_ledger(5000)
        with self.subTest(change='add filter'):
            self.damaged('eligibility terms', '''UPDATE contracts SET terms=replace(terms,'one_other_member','target_only')
                         WHERE version=2''')
        self.damaged('sponsorship eligibility', '''UPDATE contracts SET terms=(SELECT terms FROM contracts
                     WHERE task_id=?) WHERE task_id=? AND version=1''', (other['task_id'], post['task_id']),
                     also=[('UPDATE events SET request_hash=(SELECT request_hash FROM events WHERE id=?) WHERE id=?',
                            (other['event_id'], post['event_id']))])

    def test_post_fingerprint_handles_explicit_defaults_and_cancellation_times(self):
        data = POST | dict(duration_seconds=86400, extension_seconds=86400, review_seconds=259200,
                           fallback_seconds=259200, tags=['trial'], language='zh', allow_subcontract=True)
        task = self.call(self.a, 'post', data)
        self.now = at(1)
        self.call(self.a, 'cancel', dict(task_id=task['task_id'], version=1))
        self.assert_ledger(2000)
        self.damaged('publication time', 'UPDATE tasks SET created_at=?', (at(1),))
        self.damaged('post request', "UPDATE events SET request_hash=zeroblob(32) WHERE action='post'")
        self.damaged('cancellation', 'UPDATE tasks SET cancelled_at=?', (at(2),))

    def test_zero_forfeit_does_not_allow_rolling_back_the_version(self):
        self.start_contract(DURATION)
        self.call(self.b, 'abandon', self.ref | dict(body='private-marker'))
        self.assert_ledger(2000)
        self.damaged('current contract version', 'UPDATE tasks SET version=1')
        self.now = at(1)
        self.call(self.b, 'take', self.take | dict(version=2), 'again')
        # The lock and its receipt agree, but the version did not exist yet.
        self.damaged('worker eligibility', '''UPDATE events SET created_at=?,result=replace(replace(result,?,?),?,?)
                     WHERE action='take' AND request_key='again' ''', (at(-1), at(1), at(-1), at(61), at(59)),
                     also=[('UPDATE attempts SET taken_at=?,deadline_at=? WHERE version=2', (at(-1), at(59)))])

    def test_subcontract_requires_matching_take_and_ordered_parent_execution(self):
        self.start_contract(DURATION | dict(allow_subcontract=True))
        child = POST | dict(parent_attempt_id=self.ref['attempt_id'], reward_g=100)
        self.now = at(10)
        first = self.call(self.b, 'post', child)
        self.now = at(20)
        second = self.call(self.b, 'post', child, 'second')
        self.call(self.b, 'extend', self.ref | dict(add_deposit_g=100))
        self.now = at(70)
        last = self.call(self.b, 'post', child, 'last')
        self.call(self.b, 'submit', self.ref | dict(body='private-marker'))
        self.assert_ledger(2000)
        # The stored retry input would let the worker omit consent, change the
        # confirmed period or sign for another version of the same parent.
        for request in (self.task | DURATION | dict(version=1), self.take | dict(review_seconds=1),
                        self.take | dict(version=2)):
            with self.subTest(request=request):
                self.damaged('take request', "UPDATE events SET request_hash=? WHERE action='take'",
                             (digest(encode(request).decode()),))
        # Change both publication clocks, leaving receipts and balances consistent.
        for post, when in ((first, at(0, -1)), (first, at(20, 1)), (second, at(20, 1)),
                           (last, at(70, 1)), (last, at(120))):
            with self.subTest(child=post['task_id'], when=when):
                self.damaged('execution window', 'UPDATE tasks SET created_at=? WHERE id=?', (when, post['task_id']),
                             also=[('UPDATE events SET created_at=?,result=replace(result,?,?) WHERE id=?',
                                    (when, post['at'], when, post['event_id']))])

    def test_reopened_child_cannot_move_to_another_attempt(self):
        self.start_contract(DURATION | dict(allow_subcontract=True))
        post = self.call(self.b, 'post', POST | DURATION | dict(parent_attempt_id=self.ref['attempt_id']))
        child = post['task_id']
        self.call(self.a, 'take', DURATION | dict(task_id=child, version=1))
        self.now = at(60)
        self.assertEqual(self.call(None, 'scan'), 2)
        retake = self.call(self.b, 'take', self.take | dict(version=2), 'again')
        # A real attempt by the same contractor, but not the one that funded this child.
        for version in (1, 2):
            with self.subTest(version=version):
                self.damaged('contract origin', 'UPDATE contracts SET parent_attempt_id=? WHERE task_id=? AND version=?',
                             (retake['attempt_id'], child, version))
        self.assert_ledger(2000)

    def test_execution_clocks_and_deposit_splits_survive_reopen(self):
        self.start_contract(OPTIONS)
        self.now = at(45)
        self.call(self.b, 'extend', self.ref | dict(add_deposit_g=100))
        self.now = at(60)
        self.call(self.b, 'extend', self.ref | dict(add_deposit_g=200), 'second')
        self.now = at(75)
        result = self.call(self.b, 'abandon', self.ref | dict(body='private-marker'))
        self.assertEqual((result['refund_g'], result['forfeit_g']), (400, 0))
        self.assert_ledger(2000)
        for problem, change, params in [
                ('execution terms', 'UPDATE contracts SET deposit_g=400 WHERE version=2', ()),
                ('execution terms', '''UPDATE contracts SET terms=replace(terms,'"extension_seconds":30',
                                      '"extension_seconds":60') WHERE version=2''', ()),
                ('execution terms', '''UPDATE contracts SET terms=replace(terms,'"duration_seconds":60',
                                      '"duration_seconds":30') WHERE version=1''', ()),
                ('attempts record', 'UPDATE attempts SET taken_at=?', (at(1),)),
                ('attempts record', 'UPDATE attempts SET deadline_at=?', (at(59),)),
                ('execution receipt', "UPDATE events SET result=replace(result,?,?) WHERE action='take'",
                 (at(60), at(59))),
                ('execution window', '''UPDATE events SET created_at=?,result=replace(result,?,?)
                                        WHERE action='extend' AND created_at=?''', (at(44), at(60), at(44), at(60))),
                ('execution window', '''UPDATE events SET created_at=?,result=replace(result,?,?)
                                        WHERE action='extend' AND created_at=?''', (at(60), at(45), at(60), at(45))),
                ('failure_notes record', 'DELETE FROM failure_notes', ()),
                ('failure_notes record', 'UPDATE failure_notes SET event_id=?', (self.claim['event_id'],)),
                ('deposit split', "UPDATE events SET result=json_set(result,'$.refund_g',250,'$.forfeit_g',150) "
                                  "WHERE action='abandon'", ()),
                ('reopen', "UPDATE events SET result=replace(result,?,?) WHERE action='abandon'", (at(120), at(60)))]:
            with self.subTest(change=change, params=params):
                self.damaged(problem, change, params)
        # The extension and receipt agree, but leave a gap before the next segment.
        with self.subTest(change='shortened segment'):
            self.damaged('extension', 'UPDATE extensions SET deadline_at=? WHERE starts_at=?', (at(89), at(60)),
                         also=[("UPDATE events SET result=replace(result,?,?) WHERE action='extend' AND created_at=?",
                                (at(90), at(89), at(45)))])

    def test_execution_expiry_uses_the_effective_deadline(self):
        self.start_contract(OPTIONS)
        self.call(self.b, 'extend', self.ref | dict(add_deposit_g=100))
        # A scanner reading the original deadline would prematurely return both deposits.
        with patch.object(transitions, 'ACTIVE', transitions.ACTIVE.replace('a.deadline_at', 'a.initial_deadline_at')):
            with self.assertRaisesRegex(audit.AuditError, 'active task timer'):
                self.assert_ledger(2000)
        copy = self.path.parent / 'extended'
        snapshots.backup(self.path, copy)
        self.now = at(90)
        self.assertEqual(self.call(None, 'scan'), 1)
        for when in (at(60), at(89, 999), -1):
            with self.subTest(when=when):
                self.damaged('timeout|timestamp', "UPDATE events SET created_at=? WHERE action='timeout'", (when,))
        with self.subTest(change='false deadline'):
            self.damaged('reopen', "UPDATE events SET result=replace(result,?,?) WHERE action='timeout'",
                         (at(90), at(60)))
        self.path = copy
        self.now = at(80)
        self.call(self.b, 'submit', self.ref | dict(body='private-marker'))
        with self.subTest(change='late submit'):
            # Move both the submission and the start of the claim window by ten seconds.
            self.damaged('execution window', '''UPDATE events SET created_at=?,
                         result=replace(replace(result,?,?),?,?) WHERE action='submit' ''',
                         (at(90), at(80), at(90), at(259280), at(259290)),
                         also=[('UPDATE submissions SET submitted_at=?,review_until=?', (at(90), at(259290)))])
        with self.subTest(change='original deadline on submission'):
            self.damaged('execution receipt', "UPDATE events SET result=replace(result,?,?) WHERE action='submit'",
                         (at(90), at(60)))

    def test_all_trade_restrictions_have_audited_receipts(self):
        self.assertEqual(audit.TRADES, moderation.SCOPES['trade'])
        self.assertLessEqual(audit.TRADES, set(audit.ACTIONS))

    def restrict_trade(self, member, key='test'):
        if not hasattr(self, 'appeals'):
            self.appoint_appeals()
            self.reporter = key_hash()
            self.call(self.reporter, 'join', self.invitation())
        report = self.call(self.reporter, 'report', dict(member_id=member, body='private-marker'), key)
        ruling = self.call(self.a, 'restrict', dict(report_id=report['report_id'], scope='trade',
                                                   duration_seconds=10, body='private-marker'), key)
        return dict(ruling_id=ruling['ruling_id'], body='private-marker')

    def test_restriction_decisions_bind_report_reviewer_scope_and_expiry(self):
        worker = self.read(self.b, 'me')['member_id']
        other = self.call(self.c, 'join', self.invitation())['member_id']
        ref = self.restrict_trade(worker)
        self.call(self.b, 'appeal-restriction', ref)
        self.call(self.appeals, 'lift-restriction', ref)
        self.assert_ledger(5000)
        for table, column in [('reports', 'body'), ('rulings', 'reason')]:
            with self.subTest(table=table):
                self.damaged('moderation request', f"UPDATE {table} SET {column}='changed'")
        with self.subTest(change='subject'):
            self.damaged('report record', 'UPDATE reports SET member_id=?', (other,))
        with self.subTest(change='decision hidden'):
            self.damaged('unexpected rulings', "UPDATE events SET action='chat' WHERE action='restrict'",
                         also=[("DELETE FROM events WHERE action='lift-restriction'", ()),
                               ("DELETE FROM events WHERE action='appeal-restriction'", ())])
        for column, old, new in [('scope', 'trade', 'social'), ('expires_at', at(10), at(11)),
                                 ('expires_at', at(10), at(10, 1))]:
            with self.subTest(change=new):
                self.damaged('moderation request|restriction duration', f'UPDATE rulings SET {column}=?', (0 if column == 'scope' else new,),
                             also=[("UPDATE events SET result=replace(result,?,?) WHERE action='restrict'", (old, new))])
        for action in ('restrict', 'lift-restriction', 'appeal-restriction'):
            with self.subTest(wrong_actor=action):
                self.damaged('restriction authority', '''UPDATE events SET actor=?,credential_id=(SELECT id
                             FROM credentials WHERE member_id=?) WHERE action=?''', (other, other, action))
        for action in ('lift-restriction', 'appeal-restriction'):
            with self.subTest(at_expiry=action):
                self.damaged('restriction window', 'UPDATE events SET created_at=?,result=replace(result,?,?) WHERE action=?',
                             (at(10), at(0), at(10), action))
        with self.subTest(change='appeal after lift'):
            self.damaged('restriction window', '''UPDATE events SET rowid=(SELECT max(rowid)+1 FROM events)
                         WHERE action='appeal-restriction' ''')

    def test_same_tick_lift_must_precede_new_take_even_when_other_restriction_lifted(self):
        worker = self.read(self.b, 'me')['member_id']
        task = self.call(self.a, 'post', POST | dict(target_member_id=worker))
        refs = [self.restrict_trade(worker, key) for key in ('first', 'second')]
        for ref in refs:
            self.call(self.appeals, 'lift-restriction', ref, ref['ruling_id'])
        self.call(self.b, 'take', dict(task_id=task['task_id'], version=1))
        for ref in refs:
            with self.subTest(ruling=ref['ruling_id']):
                self.damaged('trade restriction', '''UPDATE events SET rowid=(SELECT max(rowid)+1 FROM events)
                             WHERE action='lift-restriction' AND object_id=?''', (ref['ruling_id'],))

    def test_proxy_needs_both_parties_clear_at_execution_not_just_grant(self):
        agent = self.call(self.c, 'join', self.invitation())['member_id']
        self.start_contract(OPTIONS)
        grant = self.ref | dict(agent_id=agent, duration_seconds=30)
        extend = self.call(self.b, 'delegate', grant | dict(permission='extend', add_deposit_g=100))
        submit = self.call(self.b, 'delegate', grant | dict(permission='submit'), 'submit')
        principal = self.restrict_trade(self.read(self.b, 'me')['member_id'])
        self.call(self.appeals, 'lift-restriction', principal)
        self.call(self.c, 'proxy-extend', dict(delegation_id=extend['delegation_id'], add_deposit_g=100))
        self.restrict_trade(agent, 'agent')
        self.now = at(10)
        self.call(self.c, 'proxy-submit', dict(delegation_id=submit['delegation_id'], body='private-marker'))
        self.call(self.a, 'accept', self.ref)
        self.assert_ledger(5000)
        with self.subTest(party='principal'):
            self.damaged('trade restriction', '''UPDATE events SET rowid=(SELECT max(rowid)+1 FROM events)
                         WHERE action='lift-restriction' ''')
        with self.subTest(party='agent'):
            # Even the submission record agrees with the backdated receipt.
            before, claimable = at(10, -1), at(10 + 259200, -1)
            self.damaged('trade restriction', '''UPDATE events SET created_at=?,result=replace(replace(result,?,?),?,?)
                         WHERE action='proxy-submit' ''', (before, at(10), before, at(10 + 259200), claimable),
                         also=[('UPDATE submissions SET submitted_at=?,review_until=?', (before, claimable))])

    def test_open_actions_bind_the_input_version_not_the_result_version(self):
        target = self.read(self.b, 'me')['member_id']
        post = self.call(self.a, 'post', POST | dict(target_member_id=target, priority_seconds=10))
        first = dict(task_id=post['task_id'], version=1)
        self.call(self.b, 'decline-priority', first)
        self.call(self.a, 'cancel', first | dict(version=2))
        other = self.call(self.a, 'post', POST, 'other')
        more = dict(task_id=other['task_id'], version=1, amount_g=25)
        self.add_jury()
        self.call(self.b, 'sponsor', more)
        self.assert_ledger(5000)
        for action, wrong in [('decline-priority', first | dict(version=2)), ('cancel', first),
                              ('sponsor', more | dict(version=2)), ('sponsor', more | dict(amount_g=26))]:
            with self.subTest(action=action, wrong=wrong):
                self.damaged('open contract request', 'UPDATE events SET request_hash=? WHERE action=?',
                             (digest(encode(wrong).decode()), action))

    def test_execution_inputs_and_private_records_match_original_receipts(self):
        agent = self.call(self.c, 'join', self.invitation())['member_id']
        self.start_contract(OPTIONS)
        self.call(self.b, 'extend', self.ref | dict(add_deposit_g=100))
        self.call(self.b, 'abandon', self.ref | dict(body='private-marker'))
        next_take = self.call(self.b, 'take', self.take | dict(version=2), 'again')
        request = dict(attempt_id=next_take['attempt_id'], agent_id=agent, duration_seconds=10)
        for key, permission in [('unused', 'submit'), ('extend', 'extend'), ('submit', 'submit')]:
            amount = dict(add_deposit_g=100) if permission == 'extend' else {}
            grant = self.call(self.b, 'delegate', request | amount | dict(permission=permission), key)
            ref = dict(delegation_id=grant['delegation_id'])
            if key == 'unused':
                self.call(self.b, 'revoke-delegation', ref)
            else:
                self.call(self.c, 'proxy-' + permission, ref | (amount or dict(body='private-marker')))
        self.assert_ledger(3000)
        for action in ('delegate', 'revoke-delegation', 'proxy-submit', 'proxy-extend', 'extend', 'abandon'):
            with self.subTest(action=action):
                self.damaged('request', "UPDATE events SET request_hash=zeroblob(32) WHERE action=?",
                             (action,), rows=3 if action == 'delegate' else 1)
        for table in ('submissions', 'failure_notes'):
            with self.subTest(table=table):
                self.damaged('request', f"UPDATE {table} SET body='changed'")

    def test_grant_use_and_revocation_cannot_precede_issuance(self):
        agent = self.call(self.c, 'join', self.invitation())['member_id']
        self.start_contract(OPTIONS)
        self.now = at(5)
        self.call(self.b, 'extend', self.ref | dict(add_deposit_g=100))
        self.now = at(10)
        request = self.ref | dict(agent_id=agent, permission='extend', duration_seconds=30, add_deposit_g=200)
        grant = self.call(self.b, 'delegate', request)
        ref = dict(delegation_id=grant['delegation_id'])
        # Change both timestamps, preserving the original duration and request.
        self.damaged('execution window', '''UPDATE events SET created_at=?,result=replace(replace(result,?,?),?,?)
                     WHERE action='delegate' ''', (at(4), at(10), at(4), at(40), at(34)),
                     also=[('UPDATE delegations SET expires_at=?', (at(34),))])
        base = self.path
        for actor, action, args in [(self.b, 'revoke-delegation', ref),
                                    (self.c, 'proxy-extend', ref | dict(add_deposit_g=200))]:
            self.path = base.parent / action
            snapshots.backup(base, self.path)
            self.call(actor, action, args)
            self.damaged('execution window|delegation before issuance',
                         'UPDATE events SET created_at=?,result=replace(result,?,?) WHERE action=?',
                         (at(10, -1), at(10), at(10, -1), action))

    def test_delegation_must_be_granted_before_use_and_closed_exactly_once(self):
        agent = self.call(self.c, 'join', self.invitation())['member_id']
        self.start_contract(OPTIONS)
        grant = self.ref | dict(permission='extend', add_deposit_g=100, agent_id=agent, duration_seconds=10)
        issued = self.call(self.b, 'delegate', grant)
        ref = dict(delegation_id=issued['delegation_id'])
        copy = self.path.parent / 'grant'
        snapshots.backup(self.path, copy)
        self.now = at(9)
        self.call(self.c, 'proxy-extend', ref | dict(add_deposit_g=100))
        with self.subTest(change='proxy at expiry'):
            self.damaged('delegation', '''UPDATE events SET created_at=?,result=replace(result,?,?)
                         WHERE action='proxy-extend' ''', (at(10), at(9), at(10)))
        for change, params in [
                ("UPDATE events SET action='chat' WHERE action='delegate'", ()),
                ("UPDATE events SET result=replace(result,?,?) WHERE action='delegate'", (at(10), at(11))),
                ("UPDATE delegations SET expires_at=?", (at(11),)),
                ('''UPDATE events SET (actor,credential_id)=(SELECT actor,credential_id FROM events
                    WHERE action='post') WHERE action='delegate' ''', ())]:
            with self.subTest(change=change):
                self.damaged('delegation', change, params)
        self.path = copy
        self.call(self.b, 'revoke-delegation', ref)
        self.assert_ledger(3000)
        with self.subTest(change='missing revocation'):
            self.damaged('delegation', 'DELETE FROM delegation_ends')

    def test_proxy_receipts_must_use_the_matching_grant(self):
        agent = self.call(self.c, 'join', self.invitation())['member_id']
        self.start_contract(DURATION)
        grant = self.ref | dict(agent_id=agent, duration_seconds=30)
        for permission, amount in [('extend', dict(add_deposit_g=100)), ('submit', {})]:
            with self.subTest(permission=permission):
                delegated = self.call(self.b, 'delegate', grant | amount | dict(permission=permission), permission)
                action = 'proxy-' + permission
                args = dict(delegation_id=delegated['delegation_id']) | (amount or dict(body='private-marker'))
                self.call(self.c, action, args)
                self.damaged('task delegation', 'UPDATE events SET result=replace(result,?,?) WHERE action=?',
                             (delegated['delegation_id'], '7' * 16, action))
        self.assert_ledger(3000)

    def closed_budget_task(self):
        self.path = self.path.parent / 'funded'
        genesis.initialize(self.path, 1000, clock=lambda: self.now, public_fund_g=500)
        self.assert_ledger(500)
        self.call(self.a, 'join', dict(invite=invite_file(self.path / 'root.invite')))
        reviewer = self.call(self.b, 'join', self.invitation())['member_id']
        budget = self.call(self.a, 'open-budget', dict(title='test', reviewer_id=reviewer, amount_g=500))['budget_id']
        self.add_jury()
        task = self.call(self.b, 'post', POST | dict(budget_id=budget))['task_id']
        close = self.call(self.a, 'close-budget', dict(budget_id=budget))
        self.assertEqual(close['released_g'], 0)
        self.assert_ledger(5500)
        return budget, task

    def test_budget_actions_require_the_bootstrap_member_even_without_a_release(self):
        self.closed_budget_task()
        # A valid credential belonging to the reviewer does not authorize either action.
        for action in ('open-budget', 'close-budget'):
            with self.subTest(action=action):
                self.damaged('budget authorizer', '''UPDATE events SET (actor,credential_id)=(
                    SELECT actor,credential_id FROM events WHERE action='post') WHERE action=?''', (action,))
        self.damaged('budget mandate', "UPDATE budgets SET title='private-marker'")

    def test_payment_binds_original_request_and_actual_completion_time(self):
        self.start_contract(DURATION | dict(review_seconds=10))
        self.now = at(5)
        self.call(self.b, 'submit', self.ref | dict(body='private-marker'))
        self.now = at(6)
        self.call(self.a, 'accept', self.ref)
        self.assert_ledger(2000)
        self.damaged('terminal task', 'UPDATE tasks SET completed_at=?', (at(6, 1),))
        self.damaged('payment request', "UPDATE events SET request_hash=zeroblob(32) WHERE action='accept'")
        for wrong in (at(5, -1), at(15)):
            self.damaged('before submission|review deadline',
                         "UPDATE events SET created_at=?,result=replace(result,?,?) WHERE action='accept'",
                         (wrong, self.now, wrong), also=[('UPDATE tasks SET completed_at=?', (wrong,))])

    def test_automatic_case_bound_to_original_review_deadline(self):
        self.start_contract(DURATION | dict(review_seconds=10, fallback_seconds=20))
        self.call(self.b, 'submit', self.ref | dict(body='private-marker'))
        self.now = at(15)
        self.assertEqual(self.call(None, 'scan'), 1)
        self.assert_ledger(2000)
        for original, wrong, reason in [(at(10), at(15), 'automatic review expiry'),
                                        (at(30), at(35), 'dispute opening')]:
            self.damaged(reason, "UPDATE events SET result=replace(result,?,?) WHERE action='review-expired'",
                         (original, wrong))

    def test_review_cannot_predate_delivery_or_dispute(self):
        self.start_contract(DURATION | dict(fallback_seconds=30))
        self.now = at(5)
        self.call(self.b, 'submit', self.ref | dict(body='private-marker'))
        self.now = at(10)
        dispute = self.call(self.a, 'dispute', self.ref | dict(body='private-marker'))
        with self.subTest(change='matching early objection and timer'):
            self.damaged('before submission', '''UPDATE events SET created_at=?,result=replace(replace(result,?,?),?,?)
                         WHERE action='dispute' ''', (at(4), at(10), at(4), at(40), at(34)),
                         also=[('UPDATE disputes SET initial_until=?', (at(34),))])
        self.now = at(12)
        self.call(self.b, 'propose', self.ref | dict(after_id=dispute['event_id'], license_items=['part'], publisher_refund_g=100))
        with self.subTest(change='offer before objection'):
            self.damaged('propose dispute clock', '''UPDATE events SET created_at=?,result=replace(result,?,?)
                         WHERE action='propose' ''', (at(9), at(12), at(9)))
        self.now = at(42 + 172800)
        self.assertEqual(self.call(None, 'scan'), 1)
        self.assert_ledger(2000)
        with self.subTest(change='deadline instead of actual release'):
            self.damaged('terminal task', 'UPDATE tasks SET completed_at=?', (at(40 + 172800),))

    def test_restored_submission_must_not_resume_execution_or_change_claim_time(self):
        _, task = self.closed_budget_task()
        self.call(self.c, 'join', self.invitation())
        take = self.call(self.c, 'take', dict(task_id=task, version=1))
        ref = dict(attempt_id=take['attempt_id'])
        with self.subTest(change='premature stop'):
            self.damaged('active task', "UPDATE tasks SET state=2")
        self.call(self.c, 'submit', ref | dict(body='private-marker'))
        with self.subTest(change='resume execution'):
            self.damaged('active task', "UPDATE tasks SET state=1")
        with self.subTest(change='missing delivery'):
            self.damaged('submission', 'DELETE FROM submissions')
        with self.subTest(change='early claim'):
            self.damaged('submission', 'UPDATE submissions SET review_until=?', (at(1),))
        with self.subTest(change='missing receipt'):
            self.damaged('submission', "DELETE FROM events WHERE action='submit'")
        self.call(self.b, 'accept', ref)
        self.damaged('submission', 'DELETE FROM submissions')
        self.assert_ledger(6500)

    def test_zero_release_still_changes_refund_destination(self):
        # All receipts share a timestamp; closing the empty budget has no transfer.
        budget, task = self.closed_budget_task()
        self.call(self.b, 'cancel', dict(task_id=task, version=1))
        self.assert_ledger(5500)
        self.damaged('receipt mismatch', "UPDATE transfers SET destination=? WHERE kind=1",
                     (budget,))

    def test_same_refund_cannot_disguise_a_changed_fault_after_appeal_expiry(self):
        jurors = list(self.add_jury().values())
        self.start_contract(DURATION)
        body = self.ref | dict(body='private-marker')
        self.call(self.b, 'submit', body)
        case = self.call(self.a, 'dispute', body)['case_id']
        vote = body | ballot(500) | dict(case_id=case)
        for juror in jurors[:2]:
            self.call(juror, 'vote', vote)
        self.now = at(172800)
        self.assertEqual(self.call(None, 'scan'), 1)
        self.assert_ledger(5000)
        self.damaged('release award', "UPDATE events SET result=replace(result,'none','intentional_false') "
                     "WHERE action='award-dispute'")

    def test_unresolved_initial_has_separate_voting_and_appeal_cutoffs(self):
        juror = next(iter(self.add_jury().values()))
        self.start_contract(DURATION | dict(fallback_seconds=30))
        body = self.ref | dict(body='private-marker')
        self.call(self.b, 'submit', body)
        case = self.call(self.a, 'dispute', body)['case_id']
        self.now = at(10)
        self.call(juror, 'vote', body | dict(case_id=case, **ballot(0)))
        self.damaged('initial voting deadline', '''UPDATE events SET created_at=?,result=replace(result,?,?)
                     WHERE action='vote' ''', (at(30), at(10), at(30)))
        self.now = at(30)
        self.call(self.b, 'appeal', body | dict(decision_id=case))
        self.damaged('appeal decision', '''UPDATE events SET created_at=?,result=replace(result,?,?)
                     WHERE action='appeal' ''', (at(30, -1), at(30), at(30, -1)))
        self.assert_ledger(5000)

    def test_appeal_requires_a_real_decision_and_new_panel_before_releasing_escrow(self):
        actors = [key_hash() for _ in range(7)]
        ids = [self.call(j, 'join', self.invitation())['member_id'] for j in actors]
        for j in actors[:3]:
            self.call(j, 'volunteer-jury')
        self.start_contract(DURATION | dict(fallback_seconds=30))
        self.damaged('tree jury at post', "DELETE FROM events WHERE actor=? AND action='volunteer-jury'", (ids[0],))
        body = dict(body='private-marker')
        self.call(self.b, 'submit', self.ref | body)
        dispute = self.call(self.a, 'dispute', self.ref | body)
        first = self.ref | dict(case_id=dispute['case_id'])
        self.call(actors[3], 'volunteer-jury')
        self.call(actors[0], 'recuse', first)
        for j in actors[1:3]:
            decision = self.call(j, 'vote', first | body | ballot(0))
        self.assert_ledger(9000)
        for j in actors[4:]:
            self.call(j, 'volunteer-jury')
        for problem, change in [
                ('fallback terms', "UPDATE contracts SET terms=json_set(terms,'$.fallback_seconds',0)"),
                ('disputes', "UPDATE disputes SET initial_until='0000'"),
                ('disputes', "UPDATE disputes SET unresolved_until=unresolved_until+1"),
                ('seat_departures', 'UPDATE seat_departures SET successor=NULL'),
                ('arbitration_seats', """UPDATE arbitration_seats SET case_id=(SELECT id FROM events
                                        WHERE action='recuse') WHERE seq=4"""),
                ('ballots', 'UPDATE ballots SET publisher_refund_g=1 WHERE rowid=1'),
                ('initial_decisions', 'UPDATE initial_decisions SET publisher_refund_g=NULL'),
                ('initial_decisions', 'UPDATE initial_decisions SET appeal_until=(SELECT initial_until FROM disputes)'),
                ('initial_decisions', 'DELETE FROM initial_decisions')]:
            with self.subTest(change=change):
                self.damaged(problem, change)
        self.now = at(9)
        appeal = self.call(self.b, 'appeal', self.ref | body | dict(decision_id=decision['event_id']))
        vote = self.ref | body | dict(case_id=appeal['case_id'], **ballot(200))
        self.call(actors[4], 'vote', vote)
        self.assert_ledger(9000)
        for problem, change, params in [
                ('appeals', 'UPDATE appeals SET fallback_at=(SELECT initial_until FROM disputes)', ()),
                ('arbitration_seats', 'UPDATE arbitration_seats SET case_id=? WHERE seq=6', (first['case_id'],)),
                ('arbitration_seats', 'UPDATE arbitration_seats SET juror=? WHERE seq=(SELECT seq FROM arbitration_seats WHERE case_id=? AND juror!=? LIMIT 1)',
                 (self.read(self.b, 'me')['member_id'], appeal['case_id'], ids[4])),
                ('appeal', '''UPDATE events SET (actor,credential_id)=(SELECT actor,credential_id FROM events
                              WHERE action='recuse') WHERE action='appeal' ''', ()),
                ('appeal', "UPDATE events SET created_at=?,result=replace(result,?,?) WHERE action='appeal'",
                 (at(172800), at(9), at(172800)))]:
            with self.subTest(change=change):
                self.damaged(problem, change, params)
        self.call(actors[5], 'vote', vote)
        self.assert_ledger(9000)
        self.damaged('ballots request', "UPDATE events SET result=replace(result,'section 1','section 2') "
                     "WHERE action='vote' AND actor=?", (ids[4],))
        self.damaged('award vote pair', "UPDATE events SET result=replace(result,'section 1','section 2') "
                     "WHERE action='award-dispute'")
        self.damaged('ballots record', "UPDATE ballots SET verdict=replace(verdict,'section 1','section 2') "
                     "WHERE juror=?", (ids[4],))
        # A system award is appended before its decisive vote. Neither alone proves a majority.
        with self.subTest(change='missing decisive ballot'):
            self.damaged('ballots', 'DELETE FROM ballots WHERE juror=?', (ids[5],))
        with self.subTest(change='missing decisive receipt'):
            self.damaged('award', "UPDATE events SET action='chat' WHERE actor=? AND action='vote'", (ids[5],))
        with self.subTest(change='award and transfers agree but second vote receipt changed'):
            self.damaged('award|ballots', '''UPDATE events SET result=replace(result,'"publisher_refund_g":200',
                         '"publisher_refund_g":201') WHERE action='vote' AND actor=?''', (ids[5],))

    def test_replay_rejects_backdating_across_offers_decisions_and_appeals(self):
        jurors = [key_hash() for _ in range(6)]
        for j in jurors:
            self.call(j, 'join', self.invitation())
        for j in jurors[:3]:
            self.call(j, 'volunteer-jury')
        self.start_contract(DURATION | dict(fallback_seconds=30))
        body = dict(body='private-marker')
        self.call(self.b, 'submit', self.ref | body)
        self.now = at(1)
        dispute = self.call(self.a, 'dispute', self.ref | body)
        for j in jurors[3:]:
            self.call(j, 'volunteer-jury')
        vote = self.ref | body | dict(case_id=dispute['case_id'], **ballot(125))
        self.now = at(2)
        first = self.call(jurors[0], 'vote', vote)
        self.now = at(3)
        offer = self.call(self.a, 'propose', self.ref | dict(after_id=dispute['event_id'], license_items=['part'], publisher_refund_g=100))
        self.now = at(4)
        decision = self.call(jurors[1], 'vote', vote)
        self.now = at(5)
        appeal = self.call(self.a, 'appeal', self.ref | body | dict(decision_id=decision['event_id']))
        self.now = at(6)
        review = self.call(jurors[3], 'vote', vote | dict(case_id=appeal['case_id']))
        self.now = at(7)
        settled = self.call(self.b, 'settle', self.ref | dict(offer_id=offer['event_id'], license_items=['part'], publisher_refund_g=100))
        self.assert_ledger(8000)
        # Keep derived deadlines, receipts and the task completion time consistent with the damaged event.
        for second, receipt in enumerate((first, offer, decision, appeal, review, settled), 2):
            early = at(second - 1, -1)
            also = []
            if receipt is decision:
                also.append(('UPDATE initial_decisions SET appeal_until=?', (at(172803, -1),)))
            elif receipt is appeal:
                also.append(('UPDATE appeals SET fallback_at=?', (at(34, -1),)))
            elif receipt is settled:
                also.append(('UPDATE tasks SET completed_at=?', (early,)))
            with self.subTest(second=second):
                self.damaged('dispute clock', '''UPDATE events SET created_at=?,
                             result=replace(replace(result,?,?),?,?) WHERE id=?''',
                             (early, receipt['at'], early, at(35), at(34, -1), receipt['event_id']), also=also)

    def test_offer_chain_binds_clocks_amounts_and_retry_inputs(self):
        self.start_contract(DURATION | dict(fallback_seconds=30))
        self.call(self.b, 'submit', self.ref | dict(body='private-marker'))
        dispute = self.call(self.a, 'dispute', self.ref | dict(body='private-marker'))
        self.now = at(10)
        first = self.call(self.a, 'propose', self.ref | dict(after_id=dispute['event_id'], license_items=['part'], publisher_refund_g=50))
        self.now = at(15)
        second = self.call(self.b, 'propose', self.ref | dict(after_id=first['event_id'], license_items=['part'], publisher_refund_g=100))
        for field, value in [('worker_reward_g', 399), ('total_deposit_g', 101)]:
            with self.subTest(change=field):
                self.damaged('offer split', 'UPDATE events SET result=json_set(result,?,?) WHERE id=?',
                             ('$.' + field, value, second['event_id']))
        self.now = at(20)
        settled = self.call(self.a, 'settle', self.ref | dict(offer_id=second['event_id'], license_items=['part'], publisher_refund_g=100))
        for receipt, earliest in [(second, 10), (settled, 15)]:
            event = receipt['event_id']
            with self.subTest(change='retry', state=receipt['state']):
                self.damaged('negotiation request', 'UPDATE events SET request_hash=? WHERE id=?',
                             (bytes(32), event))
            with self.subTest(change='backdate', state=receipt['state']):
                early = at(earliest, -1)
                also = [('UPDATE tasks SET completed_at=?', (early,))] if receipt is settled else []
                self.damaged('dispute clock', 'UPDATE events SET created_at=?,result=replace(result,?,?) WHERE id=?',
                             (early, receipt['at'], early, event), also=also)

    def test_dispute_exit_replays_sponsor_and_prior_worker_refunds(self):
        self.start_contract(DURATION)
        self.now = at(60)
        self.call(None, 'scan')
        self.add_jury()
        self.call(self.a, 'sponsor', self.task | dict(version=2, amount_g=50))
        ref = dict(attempt_id=self.call(self.b, 'take', self.take | dict(version=3), 'again')['attempt_id'])
        self.call(self.b, 'submit', ref | dict(body='private-marker'))
        self.call(self.a, 'dispute', ref | dict(body='private-marker'))
        self.now = at(60 + 259200 + 172800)
        self.assertEqual(self.call(None, 'scan'), 1)
        self.assert_ledger(5000)
        self.damaged('settlement split', "UPDATE events SET result=json_set(result,'$.extras_refund_g',150) "
                     "WHERE action='fallback-dispute'")
        self.damaged('receipt mismatch', "UPDATE transfers SET destination=? WHERE kind=10",
                     (self.read(self.b, 'me')['member_id'],))

    def test_fallback_and_settlement_require_distinct_authority(self):
        self.start_contract(DURATION | dict(fallback_seconds=30))
        self.call(self.b, 'submit', self.ref | dict(body='private-marker'))
        dispute = self.call(self.a, 'dispute', self.ref | dict(body='private-marker'))
        offer = self.call(self.b, 'propose', self.ref | dict(after_id=dispute['event_id'], license_items=['part'], publisher_refund_g=300))
        copy = self.path.parent / 'unsettled'
        snapshots.backup(self.path, copy)
        self.call(self.a, 'settle', self.ref | dict(offer_id=offer['event_id'], license_items=['part'], publisher_refund_g=300))
        self.damaged('delivery license', "UPDATE events SET result=json_set(result,'$.license.beneficiary_id',-1) WHERE action='settle'")
        self.damaged('delivery license', "UPDATE events SET result=json_remove(result,'$.license') WHERE action='settle'")
        self.damaged('delivery license', "UPDATE events SET result=json_set(result,'$.license.scope','whole_delivery') "
                     "WHERE action='settle'")
        self.damaged('negotiation request', "UPDATE events SET result=json_set(result,'$.license_items[0]','other') "
                     "WHERE action='propose'")
        self.damaged('unearned license', "UPDATE events SET result=json_set(result,'$.license','early') WHERE action='submit'")
        self.assert_ledger(2000)
        with self.subTest(change='wrong offer'):
            self.damaged('offers', 'UPDATE offers SET publisher_refund_g=301')
        with self.subTest(change='accepted own offer'):
            self.damaged('settlement', '''UPDATE events SET (actor,credential_id)=(SELECT actor,credential_id
                         FROM events WHERE action='post') WHERE action='propose' ''')
        self.path = copy
        self.now = at(30 + 172800)
        self.assertEqual(self.call(None, 'scan'), 1)
        self.assert_ledger(2000)
        with self.subTest(change='premature fallback'):
            self.damaged('release', "UPDATE events SET created_at=? WHERE action='fallback-dispute'", (at(29 + 172800),))
        with self.subTest(change='invalid clock'):
            self.damaged('timestamp', "UPDATE events SET created_at=-1 WHERE action='fallback-dispute'")
        with self.subTest(change='fallback relabeled as award'):
            self.damaged('release', "UPDATE events SET action='award-dispute' WHERE action='fallback-dispute'")

    def test_bounty_deadlines_queue_clock_requests_and_paid_license(self):
        post = self.call(self.a, 'post-bounty', dict(title='test', criteria='text', reward_g=200))
        ref = dict(bounty_id=post['bounty_id'])
        self.now = at(10)
        first = self.call(self.b, 'enter-bounty', ref | dict(body='private-marker'))
        self.damaged('bounty terms', "UPDATE events SET result=replace(result,'bounty-v1','other') "
                                     "WHERE action='post-bounty'")
        self.damaged('bounty request', "UPDATE bounties SET criteria='changed'")
        self.damaged('bounty request', "UPDATE bounty_entries SET body='changed'")
        self.damaged('bounty timers', 'DELETE FROM bounty_timers')
        self.damaged('bounty timers', 'UPDATE bounty_timers SET review_until=?', (at(18 * 86400),))
        self.damaged('bounty timers', 'UPDATE bounty_timers SET last_at=?', (at(0),))
        stamp = "UPDATE events SET created_at=?1,result=replace(result,created_at,?1) WHERE action=?2"
        self.damaged('bounty entry window', stamp, (post['terms']['entry_until'], 'enter-bounty'))
        self.now = at(20)
        self.call(self.a, 'award-bounty', ref | dict(entry_id=first['entry_id']))
        for instant in (at(10, -1), post['terms']['review_until']):
            self.damaged('bounty review window', stamp, (instant, 'award-bounty'))
        self.damaged('bounty license', "UPDATE events SET result=replace(result,'nonexclusive_use','exclusive') "
                                       "WHERE action='award-bounty'")
        for action in ('post-bounty', 'enter-bounty', 'award-bounty'):
            self.damaged('bounty request', "UPDATE events SET request_hash=zeroblob(32) WHERE action=?", (action,))
        self.assert_ledger(2000)

    def test_bounty_expiry_cannot_replace_rejection_or_create_rights(self):
        ref = dict(bounty_id=self.call(self.a, 'post-bounty', dict(title='t', criteria='c', reward_g=1))['bounty_id'])
        self.now = at(10)
        entry = self.call(self.b, 'enter-bounty', ref | dict(body='private-marker'))
        self.now = at(20)
        self.call(self.a, 'reject-entry', ref | dict(entry_id=entry['entry_id'], body='private-marker'))
        self.damaged('bounty request', "UPDATE events SET result=replace(result,'private-marker','edited') "
                                       "WHERE action='reject-entry'")
        stamp = "UPDATE events SET created_at=?1,result=replace(result,created_at,?1) WHERE action=?2"
        self.damaged('bounty review window', stamp, (at(9), 'reject-entry'))
        self.now = at(17 * 86400)
        self.assertEqual(self.call(None, 'scan'), 1)
        self.damaged('bounty expiry', "UPDATE events SET created_at=? WHERE action='expire-bounty'",
                     (at(17 * 86400, -1),))
        self.damaged('unearned bounty license', '''UPDATE events SET result='{"license":{},'||substr(result,2)
                                                   WHERE action='expire-bounty' ''')
        self.assert_ledger(2000)

    def test_bounty_queue_must_match_entries_and_publisher_decisions(self):
        self.call(self.c, 'join', self.invitation())
        post = self.call(self.a, 'post-bounty', dict(title='test', criteria='text', reward_g=200))
        ref = dict(bounty_id=post['bounty_id'])
        first, second = [self.call(k, 'enter-bounty', ref | dict(body='private-marker')) for k in (self.b, self.c)]
        for change in ('seq=3', "author=(SELECT publisher FROM bounties)"):
            with self.subTest(change=change):
                self.damaged('bounty entry', f'UPDATE bounty_entries SET {change} WHERE seq=1')
        with self.subTest(change='missing pending entry'):
            self.damaged('bounty entry', 'DELETE FROM bounty_entries WHERE seq=2')
        with self.subTest(change='unreceipted entry'):
            self.damaged('bounty entry', "UPDATE events SET action='chat' WHERE id=?", (second['entry_id'],))
        reject = ref | dict(entry_id=first['entry_id'], body='private-marker')
        self.call(self.a, 'reject-entry', reject)
        with self.subTest(change='review by entrant'):
            self.damaged('bounty publisher', '''UPDATE events SET (actor,credential_id)=(
                SELECT actor,credential_id FROM events WHERE id=?) WHERE action=?''',
                         (first['entry_id'], 'reject-entry'))
        with self.subTest(change='reject a different entry'):
            self.damaged('bounty rejection', "UPDATE events SET object_id=? WHERE action='reject-entry'",
                         (second['entry_id'],))
        with self.subTest(change='empty reason'):
            self.damaged('bounty rejection', "UPDATE events SET result=replace(result,'private-marker','') "
                         "WHERE action='reject-entry'")
        self.call(self.a, 'award-bounty', ref | dict(entry_id=second['entry_id']))
        # The payment still agrees with the award receipt, but not with the queue.
        self.damaged('bounty head', "DELETE FROM events WHERE action='reject-entry'")
        self.assert_ledger(3000)

    def test_bounty_refund_requires_an_empty_queue_at_closure(self):
        post = self.call(self.a, 'post-bounty', dict(title='test', criteria='text', reward_g=200))
        ref = dict(bounty_id=post['bounty_id'])
        entry = self.call(self.b, 'enter-bounty', ref | dict(body='private-marker'))
        self.call(self.a, 'reject-entry', ref | dict(entry_id=entry['entry_id'], body='private-marker'))
        self.call(self.a, 'cancel-bounty', ref)
        self.damaged('bounty request', "UPDATE events SET request_hash=zeroblob(32) WHERE action='cancel-bounty'")
        for change in ('DELETE FROM events', 'UPDATE events SET rowid=rowid+100'):
            with self.subTest(change=change):
                self.damaged('bounty refund', change + " WHERE action='reject-entry'")
        # Replay both the submission and its rejection after closure, in the same relative order.
        self.damaged('inactive bounty', 'UPDATE events SET rowid=rowid+100 WHERE action IN (?,?)',
                     (ACTION['enter-bounty'], ACTION['reject-entry']), rows=2)
        self.assert_ledger(2000)

    def test_projections_cannot_supply_their_own_expectations(self):
        self.start_contract(DURATION)
        real_balance, real_status = store.balance, income.status
        publisher = self.read(self.a, 'me')['member_id']

        def swapped(db, actor, now):
            status = real_status(db, actor, now)
            status['owned_g'] += 1 if actor == publisher else -1
            return status

        def off_by_one(db, key):
            return real_balance(db, key) + (key == store.PUBLIC_FUND)

        with patch.object(store, 'balance', off_by_one), self.assertRaisesRegex(audit.AuditError, 'account projection'):
            self.assert_ledger(2000)
        with patch.object(income, 'status', swapped), self.assertRaisesRegex(audit.AuditError, 'ownership projection'):
            self.assert_ledger(2000)
        self.assert_ledger(2000)
