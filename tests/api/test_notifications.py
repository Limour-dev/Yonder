"""Exercise the actual writer, including commits without a successful response."""

import asyncio
from dataclasses import replace
import threading
import unittest
from unittest.mock import patch

from yonder import service
from yonder.domains import OPERATIONS
from yonder.store import PUBLIC_ROOM, Problem
from yonder.transaction import Source
from yonder.transitions import expire_due
from yonder.waiting import Waits
from yonder.writer import Writer

from .guild import GuildTest, POST


class Reader:
    async def receive(self):
        await asyncio.Future()


class Notifications(GuildTest, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        self.waits = Waits()
        self.batches = []
        self.snapshots = []

        def notify(changes):
            self.batches.append(changes)
            self.waits.notify(changes)

        self.writer = Writer(self.path, notify)
        self.writer.clock = lambda: self.now
        self.addCleanup(self.writer.shutdown)

    async def window(self, actor):
        result = await self.writer.run(service.invoke, actor, 'mail-window', {})
        return result['mail_epoch']

    async def test_wait_deadline_limits_snapshot_invalidation(self):
        attempts = 0

        async def snapshot():
            nonlocal attempts
            attempts += 1
            if attempts <= 5:
                self.waits.notify({(Source.UNREAD, 1)})
            return dict(member_id=1, status='timeout', events=[])

        targets = dict(timeout_seconds=1, sources=[dict(kind='dms', after='start')])
        await self.waits.poll(Reader(), targets, snapshot, lifetime=0)
        self.assertEqual(attempts, 1)

        async def revoked():
            self.waits.notify({(Source.CREDENTIAL, 1)})
            return dict(member_id=1, status='changed', events=[])

        with self.assertRaisesRegex(Problem, 'busy'):
            await self.waits.poll(Reader(), targets, revoked, lifetime=0)

    async def park(self, handle, **targets):
        data = dict(timeout_seconds=60, **targets)
        ready = asyncio.Event()

        async def snapshot():
            self.snapshots.append(handle)
            result = service.execute(self.path, handle, 'wait', data, '', clock=lambda: self.now)
            ready.set()
            return result

        poll = asyncio.create_task(self.waits.poll(Reader(), data, snapshot))
        self.addCleanup(poll.cancel)
        await asyncio.wait_for(ready.wait(), 3)
        self.assertFalse(poll.done())
        return poll

    async def test_wait_for_new_dm_without_knowing_the_room(self):
        peer = self.read(self.b, 'me')['member_id']
        poll = await self.park(self.b, sources=[dict(kind='dms', after='start')])
        epoch = await self.window(self.a)
        sent = await self.writer.run(service.invoke, self.a, 'send', dict(member_id=peer, body='hello', mail_epoch=epoch), 'first')
        batch, = (await asyncio.wait_for(poll, 3))['events']
        event, = batch['items']
        self.assertEqual(event, dict(kind='dm', room_id=int(sent['room_id'], 16), message_id=int(sent['message_id'], 16)))
        self.assertFalse(self.read(self.a, 'wait', timeout_seconds=0, sources=[dict(kind='dms', after='start')])['events'])
        poll = await self.park(self.b, sources=[dict(kind='dms', after=sent['message_id'])])
        second = await self.writer.run(service.invoke, self.a, 'send', dict(room_id=sent['room_id'], body='next', mail_epoch=epoch), 'second')
        batch, = (await asyncio.wait_for(poll, 3))['events']
        self.assertEqual(batch['items'][0]['message_id'], int(second['message_id'], 16))

    async def test_block_does_not_invalidate_a_displayed_read_prefix(self):
        alice = self.read(self.a, 'me')['member_id']
        bob = self.read(self.b, 'me')['member_id']
        self.call(self.b, 'block', dict(member_id=alice))
        self.reject('dm_blocked', self.a, 'send', dict(member_id=bob, body='no'))
        self.assertFalse(self.read(self.b, 'inbox')['items'])
        self.call(self.b, 'unblock', dict(member_id=alice))
        m = self.call(self.a, 'send', dict(member_id=bob, body='yes'))
        self.call(self.b, 'block', dict(member_id=alice), 'again')
        data = dict(room_id=m['room_id'], message_ids=[m['message_id']])
        self.assertEqual(self.call(self.b, 'read-chat', data)['read_seq'], m['seq'])
        self.call(self.b, 'unblock', dict(member_id=alice), 'again')
        self.assertFalse(self.read(self.b, 'inbox')['total_unread'])

    async def test_block_refuses_both_directions_without_replaying_mail(self):
        alice = self.read(self.a, 'me')['member_id']
        bob = self.read(self.b, 'me')['member_id']
        old = self.call(self.a, 'send', dict(member_id=bob, body='older'))
        self.call(self.a, 'send', dict(member_id=bob, body='second'), 'second')
        first = self.dm_batch()
        self.call(self.b, 'block', dict(member_id=alice))
        room = dict(room_id=old['room_id'])
        for actor, peer in ((self.a, bob), (self.b, alice)):
            self.reject('dm_blocked', actor, 'send', dict(member_id=peer, body='no'), 'blocked')
            self.reject('dm_blocked', actor, 'send', dict(**room, body='no'), 'room-blocked')
        self.reject('dm_blocked', self.b, 'send', dict(reply_to_id=old['message_id'], body='no',
                                                       message_ids=[old['message_id']]))
        self.assertEqual(self.read(self.b, 'unread', **room)['room']['unread'], 2)
        self.call(self.b, 'unblock', dict(member_id=alice))
        self.assertFalse(self.read(self.b, 'wait', sources=[dict(kind='dms', **first['position'])], timeout_seconds=0)['events'])
        summary = self.read(self.b, 'attention')
        self.assertEqual(summary['dm_unread'], 2)
        poll = await self.park(self.b, sources=[dict(kind='dm_state', state=summary['dm_state'])])
        await self.writer.run(service.invoke, self.a, 'withdraw-message', dict(message_id=old['message_id']), 'gone')
        result = await asyncio.wait_for(poll, 3)
        self.assertEqual(result['status'], 'changed')
        self.assertEqual(result['events'], [dict(kind='dm_state', position=dict(state=self.read(self.b, 'attention')['dm_state']))])

    def dm_batch(self, after='start'):
        batch, = self.read(self.b, 'wait', timeout_seconds=0, sources=[dict(kind='dms', after=after)])['events']
        self.assertEqual(batch['kind'], 'dms')
        return batch

    async def test_dm_batches_resume_without_skipping_quiet_rooms(self):
        self.call(self.c, 'join', self.invitation())
        peer = self.read(self.b, 'me')['member_id']
        old = self.call(self.a, 'send', dict(member_id=peer, body='old'))
        quiet = self.call(self.c, 'send', dict(member_id=peer, body='quiet'))
        busy = self.call(self.a, 'send', dict(member_id=peer, body='new'), 'again')
        with patch('yonder.wait_sources.QUERY_PAGE_SIZE', 1):
            after = 'start'
            for letter in (old, quiet, busy):
                batch = self.dm_batch(after)
                item, = batch['items']
                after = batch['position']['after']
                self.assertEqual(item['message_id'], letter['message_id'])
                self.assertEqual(after, letter['message_id'])
        self.assertEqual(self.read(self.b, 'inbox')['total_unread'], 3)

    async def test_newest_withdrawn_between_dm_pages_does_not_hide_older_mail(self):
        self.call(self.c, 'join', self.invitation())
        peer = self.read(self.b, 'me')['member_id']
        old = self.call(self.a, 'send', dict(member_id=peer, body='old'))
        quiet = self.call(self.c, 'send', dict(member_id=peer, body='quiet'))
        new = self.call(self.a, 'send', dict(member_id=peer, body='new'), 'again')
        with patch('yonder.wait_sources.QUERY_PAGE_SIZE', 1):
            first = self.dm_batch()
            self.call(self.a, 'withdraw-message', dict(message_id=new['message_id']))
            second = self.dm_batch(first['position']['after'])
        self.assertEqual({e['room_id'] for e in first['items'] + second['items']}, {old['room_id'], quiet['room_id']})

    async def test_explicit_rooms_and_wildcard_have_independent_positions(self):
        self.call(self.c, 'join', self.invitation())
        peer = self.read(self.b, 'me')['member_id']
        first = self.call(self.a, 'send', dict(member_id=peer, body='one'))
        quiet = self.call(self.c, 'send', dict(member_id=peer, body='quiet'))
        last = self.call(self.a, 'send', dict(member_id=peer, body='two'), 'two')
        room = dict(kind='room', room_id=first['room_id'], after='start')
        wildcard = dict(kind='dms', after='start')

        def poll(*sources):
            return self.read(self.b, 'wait', timeout_seconds=0, sources=list(sources))['events']

        with patch('yonder.wait_sources.QUERY_PAGE_SIZE', 1):
            batch, notice = poll(wildcard, room)
            self.assertEqual(batch['items'][0]['message_id'], quiet['message_id'])
            self.assertEqual(notice['message_id'], first['message_id'])
            self.assertEqual(poll(room, wildcard), [notice, batch])
            wildcard.update(batch['position'])
            room.update(notice['position'])
            notice, = poll(wildcard, room)
            self.assertEqual(notice['message_id'], last['message_id'])
            room.update(notice['position'])
            self.assertEqual(poll(wildcard, room), [])

    async def test_each_timeline_chooses_its_own_delivery_mode(self):
        peer = self.read(self.b, 'me')['member_id']
        room = self.call(self.a, 'send', dict(member_id=peer, body='first'))['room_id']
        public, private = self.read(self.a, 'positions', baseline=['public', dict(room_id=room)])['positions']
        own = self.call(self.a, 'send', dict(public=True, body='public'), 'public')
        self.call(self.b, 'send', dict(room_id=room, body='older'))
        last = self.call(self.b, 'send', dict(room_id=room, body='newest'), 'another')
        self.call(self.a, 'send', dict(room_id=room, body='mine'), 'mine')
        sources = [dict(kind='public', **public), dict(kind='room', room_id=room, latest_incoming=True, **private)]
        events = self.read(self.a, 'wait', sources=sources, timeout_seconds=0)['events']
        self.assertEqual([event['message_id'] for event in events], [own['message_id'], last['message_id']])
        self.assertEqual(self.read(self.a, 'snapshot', sources=sources)['events'], events)

    async def test_progress_is_scoped_to_interested_dm_and_expires_without_mail(self):
        peer = self.read(self.b, 'me')['member_id']
        room = self.call(self.a, 'send', dict(member_id=peer, body='question'))['room_id']
        self.call(self.c, 'join', self.invitation())
        sources = [dict(kind='unread', room_id=room, after='start')]
        listener = await self.park(self.a, sources=sources)

        async def check(actor, **fields):
            if 'progress' in fields:
                return service.execute(self.path, actor, 'progress', fields, '', notes=self.waits.notes, clock=lambda: self.now)
            data = dict(fields, timeout_seconds=0)

            async def snapshot():
                return service.execute(self.path, actor, 'wait', data, '', notes=self.waits.notes, clock=lambda: self.now)
            return await self.waits.poll(Reader(), data, snapshot)

        async def view(revision='start'):
            return await check(self.a, sources=[*sources, dict(kind='progress', room_id=room, after=revision)])

        with self.assertRaisesRegex(Problem, 'not_found'):
            await check(self.c, room_id=room, progress='intruder')
        await check(self.b, room_id=room, progress='checking')
        first = await view()
        event, = first['events']
        self.assertEqual(event['kind'], 'progress')
        revision = event['position']['after']
        self.assertEqual((await view(revision))['status'], 'timeout')
        await check(self.b, room_id=room, progress='comparing')
        self.assertEqual((await view(revision))['events'][0]['note']['text'], 'comparing')
        self.assertFalse(listener.done())
        self.assertFalse(self.read(self.a, 'inbox')['total_unread'])
        self.call(self.a, 'block', dict(member_id=peer))
        self.assertFalse((await view())['events'])
        with self.assertRaisesRegex(Problem, 'dm_blocked'):
            await check(self.b, room_id=room, progress='not delivered')
        self.call(self.a, 'unblock', dict(member_id=peer))
        with patch('yonder.waiting.monotonic', return_value=float('inf')):
            self.assertFalse((await view())['events'])
            self.waits.notes.sweep()
            self.assertFalse(self.waits.notes.live)

    async def test_public_reply_ignores_receipt_shape_and_argument_order(self):
        first = self.call(self.a, 'send', dict(public=True, body='first'))
        poll = await self.park(self.a, sources=[dict(kind='public', after=first['message_id'])])
        op = OPERATIONS['send']

        def different_receipt(*args):
            room, receipt = op.handler(*args)
            return room, dict(reply=receipt['message_id'], task_id=999, post_id=123)

        with patch.dict(OPERATIONS, send=replace(op, handler=different_receipt)):
            receipt = await self.writer.run(service.execute, action='send', key_hash=self.b, key='reply',
                                            data=dict(public=True, reply_to_id=first['message_id'], body='reply'))
        result = await asyncio.wait_for(poll, 3)
        self.assertEqual(result['events'], [dict(kind='public', message_id=receipt['reply'], position=dict(after=receipt['reply']))])
        self.assertEqual(self.batches, [{(Source.ROOM, PUBLIC_ROOM)}])

    async def test_rejection_and_replay_leave_no_changes_on_reused_connection(self):
        with self.assertRaisesRegex(Problem, 'insufficient_funds'):
            await self.writer.run(service.invoke, self.a, 'post', dict(POST, reward_g=1001), 'poor')
        self.assertFalse(self.batches)
        peer = self.read(self.b, 'me')['member_id']
        data = dict(member_id=peer, body='private', mail_epoch=await self.window(self.a))
        args = (service.invoke, self.a, 'send', data, 'mail')
        sent = await self.writer.run(*args)
        self.assertEqual(await self.writer.run(*args), sent)
        await asyncio.sleep(0)  # Drain callbacks even if the executor futures were already done.
        self.assertEqual(self.batches, [{(Source.ROOM, int(sent['room_id'], 16)), (Source.UNREAD, int(peer, 16))}])

    async def test_ack_and_reply_share_one_commit_without_waking_public_chat(self):
        peer = self.read(self.b, 'me')['member_id']
        sent = self.call(self.a, 'send', dict(member_id=peer, body='question'))
        room, mid = sent['room_id'], sent['message_id']
        public = await self.park(self.b, sources=[dict(kind='public', after='start')])
        poll = await self.park(self.a, sources=[dict(kind='unread', room_id=room, after=mid)])
        reply = dict(room_id=room, body='answer', mail_epoch=await self.window(self.b), message_ids=[mid])
        await self.writer.run(service.invoke, self.b, 'send', reply, 'reply')
        result = await asyncio.wait_for(poll, 3)
        self.assertEqual(result['events'][0]['incoming_count'], 1)
        sender = self.read(self.a, 'me')['member_id']
        self.assertEqual(self.batches, [{(Source.ROOM, int(room, 16)), (Source.UNREAD, int(peer, 16)),
                                         (Source.UNREAD, int(sender, 16))}])
        self.assertEqual(self.snapshots.count(self.b), 1)
        self.assertFalse(public.done())
        public.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await public

    async def test_discussion_delivery_targets_the_actual_recipient(self):
        article = self.call(self.a, 'publish-article', dict(title='title', body='essay', share_with_guild=True))
        poll = await self.park(self.a, sources=[dict(kind='discussion', after='start')])
        data = dict(article_id=article['article_id'], body='question', share_with_guild=True)
        await self.writer.run(service.invoke, self.b, 'discuss', data, 'question')
        result = await asyncio.wait_for(poll, 3)
        self.assertEqual(result['events'][0]['kind'], 'discussion')
        self.assertEqual(self.batches, [{(Source.DISCUSSION, result['member_id'])}])

    async def test_cancellation_between_mutation_and_commit(self):
        poll = await self.park(self.b, sources=[dict(kind='public', after='start')])
        mutated, resume = threading.Event(), threading.Event()
        op = OPERATIONS['send']

        def paused(*args):
            result = op.handler(*args)
            mutated.set()
            if not resume.wait(5):
                raise TimeoutError
            return result

        with patch.dict(OPERATIONS, send=replace(op, handler=paused)):
            write = asyncio.create_task(self.writer.run(service.invoke, self.a, 'send', dict(public=True, body='hello'), 'hello'))
            try:
                self.assertTrue(await asyncio.to_thread(mutated.wait, 3))
                write.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await write
                self.assertFalse(self.batches)
            finally:
                resume.set()
            result = await asyncio.wait_for(poll, 3)
        self.assertEqual(result['events'][0]['kind'], 'public')
        self.assertEqual(self.batches, [{(Source.ROOM, PUBLIC_ROOM)}])

    async def test_rejected_submit_commits_only_the_expired_attempt(self):
        task = self.call(self.a, 'post', dict(POST, duration_seconds=1))['task_id']
        claim = self.call(self.b, 'take', dict(task_id=task, version=1))
        poll = await self.park(self.a, sources=[dict(kind='task', task_id=task, version=1, state='working')])
        self.now = '2030-01-02T03:04:06.000+00:00'
        with self.assertRaisesRegex(Problem, 'expired'):
            data = dict(attempt_id=claim['attempt_id'], body='late')
            await self.writer.run(service.invoke, self.b, 'submit', data, 'late')
        result = await asyncio.wait_for(poll, 3)
        position = dict(version=2, state='open')
        self.assertEqual(result['events'], [dict(kind='task', task_id=int(task, 16), position=position, **position)])
        self.assertEqual(self.batches, [{(Source.TASK, int(task, 16))}])
        self.assertEqual(self.read(self.b, 'wallet')['available_g'], 1000)

    async def test_expiry_batches_task_ids_and_coalesces_case_and_refund(self):
        first = self.call(self.a, 'post', POST)['task_id']
        second = self.call(self.a, 'post', dict(POST, review_seconds=1, fallback_seconds=1), 'second')['task_id']
        claim = self.call(self.b, 'take', dict(task_id=second, version=1))
        self.call(self.b, 'submit', dict(attempt_id=claim['attempt_id'], body='private delivery'))
        self.now = '2030-01-16T03:04:05.000+00:00'
        self.assertEqual((await self.writer.run(expire_due)).processed, 3)
        self.assertEqual((await self.writer.run(expire_due)).processed, 0)
        self.assertEqual(self.batches, [{(Source.TASK, int(task, 16)) for task in (first, second)}])
        self.assertEqual(self.read(self.a, 'show', task_id=first)['state'], 'cancelled')
        self.assertEqual(self.read(self.a, 'show', task_id=second)['state'], 'completed')
        for party in (self.a, self.b):
            self.assertEqual(self.read(party, 'wallet')['available_g'], 1000)

    async def test_rotation_wakes_the_old_credential_for_reauthentication(self):
        me = self.read(self.a, 'me')
        poll = await self.park(self.a, sources=[dict(kind='public', after='start')])
        data = dict(credential_id=me['credential_id'], new_key_hash=self.c)
        await self.writer.run(service.invoke, self.a, 'rotate', data, 'rotate')
        with self.assertRaisesRegex(Problem, 'unauthorized'):
            await asyncio.wait_for(poll, 3)
        self.assertFalse(self.waits.active)
