"""Voluntary, volatile signals never become DM messages, read marks or subscriptions."""

import asyncio
import re
import subprocess
import sys
import unittest
from unittest.mock import patch

from tests.client import ClientCase
from tests.guild import GuildTest, POST, key_hash
from tools.sync_skill import SCRIPTS
from yonder.common import epoch_ms
from yonder.presence import MINUTE, Presence
from yonder.server import GuildServer
from yonder.service import execute
from yonder.store import Problem, connect
from yonder.validation import validate


class RealtimeParameters(unittest.TestCase):
    def test_wait_reserved_sources_and_nested_anchors(self):
        sources = [dict(room_id=f'{n:016x}', incoming=True, after='start') for n in range(1, 8)]
        for invalid in (dict(sources=sources[:1]), dict(sources=[s | dict(signal='none') for s in sources]),
                        dict(baseline=sources), dict(sources=[sources[0] | dict(signal='none')], latest_incoming=True)):
            with self.assertRaises(Problem):
                validate('wait', dict(timeout_seconds=0, context=True, **invalid), '')
        data = dict(timeout_seconds=10, public_after='start', sources=sources[:6],
                    discussion_after='start', latest_incoming=True)
        self.assertEqual(validate('wait', data, ''), data)
        for extra in (dict(sources=sources), dict(timeout_seconds=11), dict(baseline=['public']),
                      dict(sources=[sources[0], sources[0]]), dict(sources=[dict(room_id='bad', after='start')])):
            with self.subTest(extra=extra), self.assertRaises(Problem):
                validate('wait', data | extra, '')

    def test_live_key_and_read_sharing_are_scoped(self):
        show = dict(room_id='0000000000000001', operation='show', share_read=True)
        self.assertEqual(validate('live', show, 'position')['room_id'], 1)
        for data, key, code in ((show, '', 'invalid_key'), (show | dict(operation='hide'), 'k', 'invalid_fields'),
                                (dict(public=True, operation='show', share_read=True), 'k', 'invalid_fields')):
            with self.subTest(data=data), self.assertRaises(Problem) as failure:
                validate('live', data, key)
            self.assertEqual(failure.exception.code, code)


class TemporaryDM(GuildTest):
    def setUp(self):
        super().setUp()
        self.now = epoch_ms(self.now)
        self.live = Presence()
        self.b_id = self.read(self.b, 'me')['member_id']
        self.room = self.call(self.a, 'dm', dict(member_id=self.b_id, body='hello'))['room_id']

    def signal(self, who, operation=None, key=None, room=None, **options):
        data = dict(room_id=room or self.room, **options)
        if operation:
            data['operation'] = operation
            if key is None:
                key = self.signal(who, room=room)['change_key']
        return execute(self.path, who, 'live' if operation else 'presence', data, key or '',
                       clock=lambda: self.now, presence=self.live)

    def denied(self, code, *args, **kwargs):
        with self.assertRaises(Problem) as error:
            self.signal(*args, **kwargs)
        self.assertEqual(error.exception.code, code)

    def context(self, who, **options):
        data = dict(room_id=self.room) | options
        return execute(self.path, who, 'context', data, clock=lambda: self.now, presence=self.live)['context']

    def test_only_explicit_first_replies_in_this_dm_window(self):
        hello, = self.context(self.b)['unread_ids']
        empty = self.signal(self.a)['peer_reply_metrics']
        self.assertEqual(empty, dict(sampled=1, replied=0, mean_reply_ms=None, median_reply_ms=None))

        def send(who, delay, target=None):
            self.now += delay
            data = dict(room_id=self.room, body='意向至明日，届时双方重确认')
            if target:
                data['reply_to_id'] = target
            return self.call(who, 'send', data, str(self.now))['message_id']

        send(self.a, 10, hello)  # self-quote
        send(self.b, 20)  # a turn is not a reply
        first = send(self.b, 70, hello)
        send(self.b, 1, hello)  # follow-up
        question = send(self.a, 9, first)
        send(self.b, 301, question)
        status = self.signal(self.a)
        self.assertEqual(status['peer_reply_metrics'],
                         dict(sampled=3, replied=2, mean_reply_ms=201, median_reply_ms=200.5))
        self.assertEqual(status['reply_metrics']['mean_reply_ms'], 10)
        self.assertEqual(self.signal(self.b)['reply_metrics']['multiple_replies'], 1)
        third = send(self.a, 10)
        send(self.b, 2000, third)
        self.assertEqual(self.signal(self.a)['peer_reply_metrics']['median_reply_ms'], 301)
        self.assertIsNone(self.signal(self.a)['meeting'])
        self.assertNotIn('peer_read_seq', status)
        cid = self.call(self.c, 'join', self.invitation())['member_id']
        other = self.call(self.a, 'dm', dict(member_id=cid, body='elsewhere'), 'other')['room_id']
        self.assertEqual(self.signal(self.a, room=other)['peer_reply_metrics'], empty)
        self.denied('not_found', self.c)
        for _ in range(99):
            send(self.b, 1)
        self.assertEqual(self.signal(self.a)['peer_reply_metrics'], empty | {'sampled': 0})

    def test_context_pages_shared_originals_and_private_boundaries(self):
        self.call(self.c, 'join', self.invitation())
        group = self.call(self.a, 'group', dict(member_ids=[self.b_id], title='private'))['room_id']
        for who, room in ((self.c, self.room), (self.a, group)):
            with self.assertRaises(Problem) as failure:
                self.context(who, room_id=room)
            self.assertEqual(failure.exception.code, 'not_found')
        old, = self.context(self.b)['unread_ids']
        self.call(self.b, 'read-chat', dict(room_id=self.room, message_ids=[old]))
        self.signal(self.a, 'show')
        self.signal(self.a, 'hide')
        self.signal(self.a, 'invite')
        sent = self.call(self.b, 'send', dict(room_id=self.room, body='mine', reply_to_id=old))['message_id']
        ids = [self.call(self.a, 'send', dict(room_id=self.room, body='信' * 1000), str(i))['message_id']
               for i in range(32)]
        first = self.context(self.b)
        self.assertEqual(first['unread_ids'], ids[:20])
        self.assertEqual(first['next_after_id'], ids[19])
        self.assertEqual((first['skipped'], first['remaining'], first['room']['read_seq']), (0, 12, 1))
        self.assertEqual(first['sent_ids'], [sent])
        self.assertEqual(first['recent_ids'], ids[:-11:-1])
        self.assertTrue(first['meeting']['incoming'])
        self.assertNotIn('peer_visible_until', first)
        self.assertNotIn('peer_read_seq', first)
        self.assertEqual([i['message_id'] for i in first['items']], [old, sent, *ids[:20], *ids[-10:]])
        second = self.context(self.b, after_id=ids[19])
        self.assertEqual(second['unread_ids'], ids[20:])
        self.assertEqual((second['skipped'], second['remaining'], second['next_after_id']), (20, 0, None))
        self.assertEqual(len(second['items']), 14)
        self.assertEqual(second['items'][-1]['body'], '信' * 1000)
        self.assertEqual(self.signal(self.b)['unread'], 32)
        for anchor in (old, sent):
            with self.assertRaises(Problem):
                self.context(self.b, after_id=anchor)

    def test_guarded_end_is_serial_and_old_retry_never_ends_replacement(self):
        self.signal(self.a, 'invite')
        self.signal(self.b, 'accept')
        original = self.context(self.b)
        end = dict(operation='end', room_id=self.room, if_no_unread=True)
        app = GuildServer(self.path)
        self.addCleanup(app.worker.shutdown)
        app.worker.clock = lambda: self.now
        app.presence = self.live

        async def compete():
            old = original['change_key']
            _, blocked = await app.outcome(self.b, 'live', end, old)
            self.assertFalse(blocked['ended'])
            self.assertEqual(blocked['reason'], 'unread')
            self.assertEqual(blocked['context']['items'][0]['body'], 'hello')
            self.call(self.b, 'read-chat', dict(room_id=self.room, message_ids=original['unread_ids']))
            self.assertFalse((await app.outcome(self.b, 'live', end, old))[1]['ended'])
            keys = {who: self.context(who)['change_key'] for who in (self.a, self.b)}
            replies = await asyncio.gather(*(app.outcome(who, 'live', end, key) for who, key in keys.items()))
            self.assertCountEqual([r['ended'] for status, r in replies if status == 200], [True, False])
            winner, = [who for who, (_, r) in zip(keys, replies) if r['ended']]
            self.signal(self.a, 'invite')
            self.assertTrue((await app.outcome(winner, 'live', end, keys[winner]))[1]['ended'])
            self.assertEqual(self.context(self.b)['meeting']['state'], 'pending')
            self.assertNotIn('hello', str(self.live.receipts))

        asyncio.run(compete())

    def test_hidden_is_indistinguishable_and_unrelated_rooms_never_see_presence(self):
        third = self.call(self.c, 'join', self.invitation())['member_id']
        other = self.call(self.a, 'dm', dict(member_id=third, body='other'), 'other')['room_id']
        group = self.call(self.a, 'group', dict(member_ids=[self.b_id], title='two'))['room_id']
        before = self.signal(self.b)
        self.assertNotIn('peer_visible_until', before)
        key = self.signal(self.a)['change_key']
        self.denied('not_found', self.c)
        self.denied('not_found', self.c, 'invite', key)
        self.denied('not_found', self.a, room=group)
        self.denied('state_changed', self.b, 'show', key)
        self.denied('state_changed', self.a, 'show', key, other)
        receipt = self.signal(self.a, 'show', key)
        self.assertNotIn('peer_visible_until', self.signal(self.c, room=other))
        self.assertEqual(self.signal(self.b)['peer_visible_until'], self.signal(self.a)['availability']['expires_at'])
        self.signal(self.a, 'hide')
        self.assertFalse(self.signal(self.a)['availability']['visible'])
        self.assertEqual(self.signal(self.b), before)
        self.signal(self.a, 'end')
        self.assertEqual(self.signal(self.a, 'show', key), receipt)
        self.denied('idempotency_conflict', self.a, 'end', key)
        self.assertIsNone(self.signal(self.a)['availability'])
        self.assertEqual(self.signal(self.b), before)

    def test_show_reports_limits_and_never_renews_or_expands_sharing(self):
        first = self.signal(self.a, 'show', duration_seconds=15)
        self.assertIsNone(first['previous_until'])
        self.assertFalse(first['extended'])
        self.assertTrue(self.signal(self.a, 'show', share_read=True)['extended'])
        self.signal(self.b, 'show', share_read=True)
        self.signal(self.a, 'invite')
        self.signal(self.b, 'accept')
        old = self.signal(self.b)
        self.assertIn('peer_read_seq', old)
        deadline = old['meeting']['expires_at']
        self.now += MINUTE
        key = self.signal(self.a)['change_key']
        shown = self.signal(self.a, 'show', key, duration_seconds=900)
        self.assertEqual((shown['previous_until'], shown['actual_until'], shown['meeting_until']), (deadline,) * 3)
        self.assertFalse(shown['extended'])
        self.assertEqual((shown['reason'], shown['next_action']), ('session_limit', 'renew'))
        self.assertNotIn('peer_read_seq', self.signal(self.b))
        brief = self.signal(self.a, 'show', duration_seconds=5)
        self.assertLess(brief['actual_until'], deadline)
        self.assertEqual(self.signal(self.a, 'show', key, duration_seconds=900), shown)
        self.now += 5000
        self.assertNotIn('peer_visible_until', self.signal(self.b))
        self.assertEqual(self.signal(self.b)['meeting'], old['meeting'])

    def test_renew_intersects_fixed_budgets_including_wait_without_renewing_visibility(self):
        start = self.now
        self.signal(self.a, 'invite')
        self.now += MINUTE
        self.signal(self.b, 'accept')
        self.signal(self.a, 'show', duration_seconds=900)
        old = self.signal(self.b)['meeting']['expires_at']
        request = dict(duration_seconds=300, budget_seconds=800)
        key = self.signal(self.a)['change_key']
        proposal = self.signal(self.a, 'renew', key, **request)
        self.assertEqual(proposal['reason'], 'awaiting_peer')
        self.assertEqual(proposal['actual_until'], old)
        self.denied('state_changed', self.a, 'renew', **request)
        other = self.context(self.b)
        self.assertTrue(other['meeting']['renewal']['incoming'])
        self.assertNotIn('budget_seconds', str(other['meeting']))
        self.assertEqual(other['budget_until'], other['meeting']['limit_until'])
        self.now += MINUTE
        answer = dict(duration_seconds=180, budget_seconds=770)
        extended = self.signal(self.b, 'renew', other['change_key'], **answer)
        self.assertTrue(extended['extended'])
        self.assertEqual(epoch_ms(extended['actual_until']), start + 770_000)
        self.assertEqual(self.signal(self.b)['peer_visible_until'], old)
        self.assertEqual(self.signal(self.a, 'renew', key, **request), proposal)
        self.assertEqual(self.signal(self.b, 'renew', other['change_key'], **answer), extended)
        self.denied('idempotency_conflict', self.b, 'renew', other['change_key'], **request)
        self.assertEqual(self.signal(self.b, 'renew', **request)['reason'], 'no_budget')
        self.assertEqual(self.context(self.a)['meeting']['expires_at'], extended['actual_until'])
        self.now = start + 770_000
        self.assertIsNone(self.signal(self.a)['meeting'])

    def test_renew_refusal_timeout_replacement_and_server_ceiling(self):
        start = self.now
        request = dict(duration_seconds=900, budget_seconds=3600)
        self.signal(self.a, 'invite')
        self.signal(self.b, 'accept')
        old = self.signal(self.b)['meeting']['expires_at']
        for cancel in (self.a, self.b, None):
            self.signal(self.a, 'renew', **request)
            stale = self.signal(self.b)['change_key']
            if cancel:
                self.signal(cancel, 'refuse')
            else:
                self.now += 2 * MINUTE
            code = 'idempotency_conflict' if cancel == self.b else 'state_changed'
            self.denied(code, self.b, 'renew', stale, **request)
            self.assertNotIn('renewal', self.context(self.a)['meeting'])
            self.assertEqual(self.context(self.a)['meeting']['expires_at'], old)
        for expected in (25, 30):
            self.signal(self.a, 'renew', **request)
            receipt = self.signal(self.b, 'renew', **request)
            self.assertEqual(epoch_ms(receipt['actual_until']), start + expected * MINUTE)
        self.assertEqual(self.signal(self.a, 'renew', **request)['reason'], 'no_budget')
        stale = self.signal(self.b)['change_key']
        self.signal(self.a, 'leave')
        self.signal(self.a, 'invite')
        self.signal(self.b, 'accept')
        self.signal(self.a, 'renew', **request)
        self.denied('state_changed', self.b, 'renew', stale, **request)
        self.now += 10 * MINUTE
        self.denied('state_changed', self.a, 'renew', **request)

    def test_racing_renew_and_cancel_cannot_both_commit(self):
        self.signal(self.a, 'invite')
        self.signal(self.b, 'accept')
        request = dict(duration_seconds=60, budget_seconds=900)
        self.signal(self.a, 'renew', **request)
        app = GuildServer(self.path)
        self.addCleanup(app.worker.shutdown)
        app.worker.clock = lambda: self.now
        app.presence = self.live
        target = dict(room_id=self.room)

        async def race():
            return await asyncio.gather(
                app.outcome(self.a, 'live', dict(target, operation='refuse'), self.signal(self.a)['change_key']),
                app.outcome(self.b, 'live', dict(target, operation='renew', **request), self.signal(self.b)['change_key']))

        cancel, renew = asyncio.run(race())
        self.assertCountEqual([cancel[0], renew[0]], [200, 409])
        meeting = self.signal(self.a)['meeting']
        self.assertNotIn('renewal', meeting)
        self.assertEqual(epoch_ms(meeting['expires_at']), self.now + (11 if renew[0] == 200 else 10) * MINUTE)

    def test_disconnect_deadlines_no_auto_renew_and_no_replay(self):
        key = self.signal(self.a)['change_key']
        self.signal(self.a, 'show', key)
        self.signal(self.a, 'invite')
        incoming = self.signal(self.b)
        self.now += 2 * MINUTE
        self.denied('state_changed', self.b, 'accept', incoming['change_key'])
        self.assertIsNone(self.signal(self.b)['meeting'])
        self.now += 3 * MINUTE - 1
        self.assertIn('peer_visible_until', self.signal(self.b))
        self.now += 1
        self.denied('state_changed', self.a, 'show', key)
        self.assertNotIn('peer_visible_until', self.signal(self.b))
        self.assertIsNone(self.signal(self.a)['availability'])
        self.signal(self.a, 'invite')
        self.signal(self.b, 'accept')
        self.now += 10 * MINUTE
        self.assertIsNone(self.signal(self.b)['meeting'])
        self.assertEqual(self.live.receipts, {})

    def test_communication_meeting_expiry_does_not_enforce_offline_plan(self):
        self.add_jury()
        terms = dict(penalty=True, duration_seconds=1200)
        notes = dict(contact_method='DM', response_expectation='5 min', offline_plan='扣押并改期')
        task = self.call(self.a, 'post', POST | terms | dict(communication=notes))['task_id']
        claim = self.call(self.b, 'take', terms | dict(task_id=task, version=1))
        self.assertIsNone(self.signal(self.b)['meeting'])
        self.signal(self.b, 'show')
        self.signal(self.a, 'invite')
        self.signal(self.b, 'accept')
        self.now += 10 * MINUTE
        status = self.signal(self.a)
        self.assertIsNone(status['meeting'])
        self.assertNotIn('peer_visible_until', status)
        self.assertEqual(self.call(None, 'scan'), 0)
        row = self.read(self.a, 'show', task_id=task)
        self.assertEqual((row['state'], row['version'], row['deadline_at']), ('working', 1, claim['deadline_at']))
        self.assertEqual(self.read(self.b, 'wallet')['escrow_g'], 100)
        self.assertEqual(self.read(self.b, 'credit')['credit']['samples'], 0)
        self.assert_ledger(5000)

    def test_presence_wait_hide_warning_and_expiry(self):
        def poll(previous='none'):
            source = dict(room_id=self.room, after='start', incoming=True, signal=previous)
            return execute(self.path, self.a, 'wait', dict(sources=[source], timeout_seconds=0),
                           clock=lambda: self.now, presence=self.live)['events']

        self.signal(self.b, 'show')
        shown, = poll()
        self.assertNotIn('change_key', shown)
        self.assertEqual(poll(shown['signal']), [])
        self.signal(self.b, 'hide')
        self.assertEqual(poll(), [])
        self.signal(self.b, 'invite')
        invited, = poll()
        self.now += 90_000
        warning, = poll(invited['signal'])
        self.assertTrue(warning['expiring'])
        self.assertEqual(poll(warning['signal']), [])
        self.now += 30_000
        expired, = poll(warning['signal'])
        self.assertEqual(expired['signal'], 'none')
        self.assertNotIn('meeting', expired)

    def test_role_checks_replacement_and_independent_exit(self):
        def events():
            with connect(self.path, readonly=True) as db:
                return db.execute('SELECT count(*) FROM events').fetchone()[0]
        count = events()
        self.signal(self.a, 'invite')
        self.denied('state_changed', self.a, 'accept')
        self.denied('state_changed', self.a, 'decline')
        self.denied('state_changed', self.b, 'leave')
        self.denied('state_changed', self.b, 'invite')
        old = self.signal(self.b)['change_key']
        self.signal(self.a, 'leave')
        self.signal(self.a, 'invite')
        self.denied('state_changed', self.b, 'accept', old)
        self.signal(self.b, 'decline')
        self.assertEqual(self.signal(self.a)['meeting']['state'], 'declined')
        self.denied('state_changed', self.b, 'accept')
        for who in (self.a, self.b):
            self.signal(self.a, 'invite')
            self.signal(self.b, 'accept')
            self.assertNotIn('peer_visible_until', self.signal(self.a))
            self.signal(self.b, 'show')
            self.signal(self.b, 'hide')
            self.assertEqual(self.signal(self.a)['meeting']['state'], 'accepted')
            self.signal(who, 'leave')
            self.assertEqual(self.signal(self.b)['meeting']['state'], 'ended')
            self.signal(self.b, 'end')
        self.assertEqual(events(), count)
        self.assertEqual(len(self.read(self.b, 'unread', room_id=self.room)['items']), 1)

    def test_simultaneous_withdraw_and_accept_commit_only_one_decision(self):
        self.signal(self.a, 'invite')
        inviter = self.signal(self.a)['change_key']
        recipient = self.signal(self.b)['change_key']
        app = GuildServer(self.path)
        self.addCleanup(app.worker.shutdown)
        app.worker.clock = lambda: self.now
        app.presence = self.live

        async def race():
            return await asyncio.gather(
                app.outcome(self.a, 'live', dict(room_id=self.room, operation='leave'), inviter),
                app.outcome(self.b, 'live', dict(room_id=self.room, operation='accept'), recipient))

        withdraw, accept = asyncio.run(race())
        self.assertCountEqual([withdraw[0], accept[0]], [200, 409])
        expected = 'accepted' if accept[0] == 200 else 'ended'
        for who in (self.a, self.b):
            self.assertEqual(self.signal(who)['meeting']['state'], expected)

    def test_rotation_and_social_restriction(self):
        self.call(self.c, 'join', self.invitation())
        self.appoint_appeals()
        self.signal(self.b, 'show')
        self.signal(self.a, 'invite')
        report = self.call(self.c, 'report', dict(member_id=self.b_id, body='test'))
        self.call(self.a, 'restrict', dict(report_id=report['report_id'], scope='social', duration_seconds=60, body='test'))
        for op in ('show', 'accept', 'invite'):
            self.denied('restricted', self.b, op)
        self.signal(self.b, 'hide')
        self.signal(self.b, 'decline')
        self.signal(self.b, 'end')
        self.signal(self.a, 'show')
        self.signal(self.a, 'invite')
        old = self.signal(self.b)['change_key']
        replacement = key_hash()
        self.call(self.a, 'rotate', dict(credential_id=self.read(self.a, 'me')['credential_id'], new_key_hash=replacement))
        self.denied('unauthorized', self.a)
        self.denied('state_changed', self.b, 'accept', old)
        self.assertIsNone(self.signal(replacement)['meeting'])
        self.assertNotIn('peer_visible_until', self.signal(self.b))

    @patch('yonder.presence.MAX_ROOMS', 1)
    @patch('yonder.presence.MAX_RECEIPTS', 1)
    def test_capacity_expiry_and_evicted_retry(self):
        third = self.call(self.c, 'join', self.invitation())['member_id']
        other = self.call(self.a, 'dm', dict(member_id=third, body='other'), 'other')['room_id']
        key = self.signal(self.a)['change_key']
        self.signal(self.a, 'show', key)
        self.denied('busy', self.c, room=other)
        self.signal(self.a, 'end')
        self.denied('state_changed', self.a, 'show', key)
        self.now += 5 * MINUTE
        self.assertIsNone(self.signal(self.c, room=other)['meeting'])
        self.assertEqual(len(self.live.rooms), 1)


class LiveClients(ClientCase):
    def test_skill_cli_and_server_restart(self):
        self.cli('A', 'join', 'A', self.guild / 'root.invite')
        self.cli('A', 'invite', self.root / 'b')
        peer = self.cli('B', 'join', 'B', self.root / 'b')['member_id']
        room = self.cli('A', 'dm', peer, '--key', 'hello', body=b'hello')['room_id']
        code = self.cli('B', '--brief', 'inbox')['items'][0]['room_id']

        def skill(*args):
            return subprocess.check_output([sys.executable, '-I', '-B', SCRIPTS / 'run.py', '--home', self.root / 'B',
                                            *args], cwd=self.root, timeout=10).decode()

        key = self.cli('A', 'presence', room)['change_key']
        self.cli('A', 'live', room, 'invite', '--key', key)
        text = skill('presence', code)
        self.assertIn('对方的邀请 · 待回应', text)
        change = re.search(r'--key (\w+)', text)[1]
        self.assertIn('presence ' + code, skill('live', code, 'accept', '--key', change))
        self.assertEqual(self.cli('A', 'presence', room)['meeting']['state'], 'accepted')
        first = skill('live', code, 'show', '--for', '15m')
        self.assertIn('原截止 无', first)
        self.assertIn('受会话截止限制', first)
        self.assertIn('请求 900 秒', first)
        self.stop()
        self.start(self.guild)
        self.cli('A', 'live', room, 'invite', '--key', key, error='state_changed')
        self.assertIsNone(self.cli('B', 'presence', room)['meeting'])
        self.assertEqual(self.cli('B', 'unread', room)['items'][0]['body'], 'hello')
