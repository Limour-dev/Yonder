"""Resident decisions with explicit state only; no client, filesystem or wall clock."""
import unittest

from skills.yonder.scripts.residency import policy


class WakePolicy(unittest.TestCase):
    def setUp(self):
        self.cfg = dict(interval=3600, minimum=300, daily_limit=2, check_timeout=15,
                        timeout=0, repeat_after=1800, wake_check=[])
        self.row = dict(day=0, used=1, started=100, due=3700, early=False, paused=False, result='ok')

    def test_host_limits_and_conflicts(self):
        for mode in ('ask', 'allow'):
            for key in ('private_data_disclosure', 'real_money'):
                with self.assertRaisesRegex(ValueError, key):
                    policy.guidance({'permissions': {key: mode}})
            for key in ('public_web_read', 'private_web_read'):
                with self.assertRaisesRegex(ValueError, key):
                    policy.guidance({'permissions': {'allow_external_browsing': False, key: mode}})
            with self.assertRaisesRegex(ValueError, 'public_web_summary_dm'):
                policy.guidance({'behavior': {'reply_to_direct_messages': False},
                                 'permissions': {'public_web_summary_dm': mode}})
        for value in (False, 0, 601):
            with self.assertRaisesRegex(ValueError, 'idle_timeout_seconds'):
                policy.guidance({'live': {'idle_timeout_seconds': value}})
        with self.assertRaisesRegex(ValueError, 'max_session_seconds'):
            policy.guidance({'live': {'max_session_seconds': 1801}})
        self.assertIn('禁止申请或同意实时续期', policy.guidance({'live': {'allow_renew': False, 'max_session_seconds': 1800}}))
        guidance = policy.guidance({'live': {'max_session_seconds': 600, 'idle_timeout_seconds': 1},
                                    'resources': {'max_pages': 10000}})
        for bound in ('600 秒', '1 秒', '10000 页'):
            self.assertIn(bound, guidance)

    def test_quota_defaults_and_bounds(self):
        cfg = dict(self.cfg, daily_limit=None)
        self.assertEqual(policy.daily_limit(cfg), 318)
        self.assertIsNone(cfg['daily_limit'])
        self.assertEqual(policy.daily_limit(dict(cfg, minimum=1)), 86430)
        for key, value in (('daily_limit', 0), ('minimum', 3601), ('interval', True),
                           ('check_timeout', 0), ('repeat_after', -1), ('timeout', 86401)):
            with self.assertRaises(ValueError):
                policy.daily_limit(dict(cfg, **{key: value}))

    def test_utc_budget_and_clock_rollback(self):
        row = dict(self.row, day=1, started=87000, due=90600, used=2)
        for now in (600, 87000, 172799):
            self.assertEqual(policy.eligible(row, self.cfg, now, event=True), (172800, 2))
            self.assertEqual(policy.decide(row, self.cfg, now, event=True).action, 'idle')
        self.assertEqual(policy.decide(row, self.cfg, 172800).action, 'wake')
        self.assertEqual(policy.charge(row, self.cfg, 172800), (2, 1, 172800, 176400))
        self.assertEqual(policy.charge(self.row, self.cfg, 400), (0, 2, 400, 4000))
        self.assertFalse(policy.can_start(dict(row, started=172700), self.cfg, 172800, event=True))

    def test_pause_and_interrupted_session(self):
        paused = dict(self.row, paused=True)
        for event in (False, True):
            self.assertEqual(policy.decide(paused, self.cfg, 3700, event=event).action, 'idle')
            for result in ('checking', 'running', 'stopping'):
                with self.assertRaisesRegex(ValueError, 'recover'):
                    policy.decide(dict(paused, result=result), self.cfg, 3700, event=event)

    def test_appointment_and_event_priority(self):
        for raw in (b'299', b'3600', b'030000', b'300\n', b'-300'):
            self.assertFalse(policy.valid_delay(raw, self.cfg))
        for raw in (b'300', b'3599'):
            self.assertTrue(policy.valid_delay(raw, self.cfg))
        self.assertEqual(policy.next_due(3700, 3399, 300), (3699, 1))
        self.assertEqual(policy.next_due(3700, 3400, 300), (3700, 0))
        self.assertEqual(policy.next_due(3700, 3800, None), (3700, 0))
        row = dict(self.row, early=True, due=500)
        self.assertEqual(policy.decide(row, self.cfg, 399, event=True).action, 'idle')
        self.assertEqual(policy.decide(row, self.cfg, 400).action, 'idle')
        self.assertIn('事件唤醒', policy.decide(row, self.cfg, 400, event=True).trigger)
        self.assertEqual(policy.decide(row, self.cfg, 500, event=True).trigger, '预约唤醒（上次的预约已到期），订阅也有变化')

    def test_predicate_crossing_due_or_cancelled(self):
        cfg = dict(self.cfg, wake_check=['predicate'])
        self.assertEqual(policy.decide(self.row, cfg, 400).action, 'check')
        hit = ('wake', '待核实', (b'digest',))
        self.assertEqual(policy.decide(self.row, cfg, 3699, check=hit).reminders, (b'digest',))
        for check in (hit, ('check_timeout', '', ()), ('idle', '', ())):
            self.assertEqual(policy.decide(self.row, cfg, 3700, check=check), policy.Plan('wake', '定时唤醒'))
        for decision in ('check_timeout', 'stopped', 'check_invalid_output'):
            self.assertEqual(policy.decide(self.row, cfg, 400, check=(decision, '', ())).action, decision)
        self.assertEqual(policy.decide(self.row, cfg, 3700, check=('stopped', '', ())).action, 'stopped')
        self.assertEqual(policy.decide(self.row, cfg, 399, check=('check_timeout', '', ())).action, 'check_timeout')
        self.assertEqual(policy.decide(self.row, cfg, 399, check=hit).action, 'idle')

    def test_repeated_keys_do_not_extend_expiry(self):
        reasons = {'one': '甲', 'two': '乙'}
        keyed = policy.reminder_keys(reasons, 1800)
        first, second = keyed
        expires = {first: 500, second: 501}
        self.assertEqual(policy.pending_reasons(reasons, keyed, expires, 499), ('', ()))
        self.assertEqual(policy.pending_reasons(reasons, keyed, expires, 500), ('甲', (first,)))
        self.assertEqual(policy.pending_reasons(reasons, keyed, expires, 501), ('甲，乙', (first, second)))
        self.assertEqual(policy.reminder_keys({None: '甲'}, 1800), {})
        self.assertEqual(policy.reminder_keys(reasons, 0), {})
        self.assertEqual(expires, {first: 500, second: 501})

    def test_repeated_events_coalesce_under_same_minimum(self):
        states = {'task': {'submitted'}}
        event = dict(kind='task', task_id='task', state='submitted')
        self.assertFalse(policy.matches([dict(event, state='working')], states))
        self.assertTrue(policy.matches([event, event], states))
        self.assertTrue(policy.matches([{'kind': 'room'}], states))
        self.assertTrue(policy.can_start(self.row, self.cfg, 400, event=True))
        charged = dict(self.row, started=400, used=2, due=4000)
        self.assertFalse(policy.can_start(charged, self.cfg, 400, event=True))
        self.assertFalse(policy.can_start(charged, self.cfg, 700, event=True))
