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
from yonder.waiting import Listening, Route, Waits
from yonder.writer import Writer

from .guild import GuildTest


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

    def test_wait_collects_until_silence_but_not_past_its_budget(self):
        for budget in (40, 300):
            window = Listening(1, 'listen', budget, asyncio.Event())
            for when in (0, 8, 19, 32, 39):
                self.assertEqual(window.accept(when, when), 'wait')
                self.assertEqual(window.deadline, min(budget, when + 15))
            if budget == 300:
                window.accept(50, 50)
                self.assertEqual(window.deadline, 60)

    def test_idle_renewal_does_not_split_a_phrase(self):
        with patch('yonder.waiting.monotonic', return_value=0):
            window = Listening(1, 'listen', 120, asyncio.Event())
        self.assertEqual(window.deadline, 60)
        window.accept('one', 59)
        window.accept('two', 68)
        self.assertEqual(window.deadline, 83)

    async def test_sticky_dm_renews_without_stealing_and_closes_with_the_turn(self):
        waits = self.waits

        async def authorize(room):
            return dict(member_id=2, rooms=[room])

        async def hear(key, *rooms):
            result = dict(member_id=2, rooms=rooms)
            task = asyncio.create_task(waits.hear(Reader(), result, authorize, dict(route=key)))
            await asyncio.sleep(0)
            return task

        async def speak(task, sender, room):
            say = asyncio.create_task(waits.say(2, dict(sender=sender, room_id=room)))
            offer = await asyncio.wait_for(task, 1)
            self.assertEqual(offer['speech']['room_id'], room)
            waits.offers[offer['ticket']][2].set_result('steer')
            self.assertEqual((await say)['outcome'], 'steer')
            waits.cooldown.clear()

        first = await hear('first', 7)
        second = await hear('second')
        await speak(first, 1, 7)  # wake affinity, not the newer turn
        first = await hear('first', 8)  # repeating the initial hint cannot claim a new DM
        await speak(second, 3, 8)  # renewing first did not make it newer
        second = await hear('second')
        third = await hear('third')
        await speak(second, 3, 8)  # accepted speech bound the room
        self.assertEqual(await waits.say(2, dict(sender=3, room_id=8)), dict(outcome='busy'))
        await waits.hear(None, dict(member_id=2, rooms=[8]), None, dict(route='first', mode='focus'))
        await speak(first, 3, 8)
        await waits.hear(None, dict(member_id=2, rooms=[]), None, dict(route='first', mode='close'))
        await speak(third, 3, 8)
        self.assertFalse(waits.active)

    async def test_disconnect_preserves_focus_but_never_buffers_speech(self):
        waits = self.waits
        clock = self.enterContext(patch('yonder.waiting.monotonic', return_value=10))
        disconnected = asyncio.Event()
        disconnected.set()
        reader = Reader()
        reader.receive = disconnected.wait
        await waits.hear(reader, dict(member_id=2, rooms=[7]), None, dict(route='first'))
        new = Route()
        new.poll = asyncio.get_running_loop().create_future()
        waits.passive[2]['new'] = new
        speech = dict(sender=1, room_id=7)
        self.assertEqual(await waits.say(2, speech), dict(outcome='busy'))
        self.assertTrue(new.ready)
        self.assertFalse(waits.offers)
        clock.return_value += 6
        waits.sweep()
        self.assertEqual(list(waits.passive[2]), ['new'])
        self.assertTrue(new.ready)

    async def test_moving_focus_during_authorization_cancels_the_old_offer(self):
        waits = self.waits

        async def authorize(room):
            waits.focus(2, 'new', [room], next(waits.order))
            return dict(member_id=2, rooms=[room])

        old = asyncio.create_task(waits.hear(Reader(), dict(member_id=2, rooms=[7]), authorize, dict(route='old')))
        await asyncio.sleep(0)
        new = Route()
        new.poll = asyncio.get_running_loop().create_future()
        waits.passive[2]['new'] = new
        self.assertEqual(await waits.say(2, dict(sender=1, room_id=7)), dict(outcome='faded'))
        self.assertEqual((await old)['outcome'], 'timeout')
        self.assertTrue(new.ready)
        self.assertIn(7, new.rooms)

    async def test_wait_opens_while_the_passive_route_is_being_checked(self):
        waits = self.waits
        listener = Listening(2, 'listen', float('inf'), asyncio.Event())
        listener.rooms = {7}
        waits.cooldown[2, 1] = float('inf')

        async def authorize(room):
            waits.listeners[1] = listener
            return dict(member_id=2, rooms=[room])

        hearing = asyncio.create_task(waits.hear(Reader(), dict(member_id=2, rooms=[]), authorize, dict(route='a')))
        await asyncio.sleep(0)
        speech = dict(sender=1, room_id=7)
        self.assertEqual(await waits.say(2, speech), dict(outcome='wait'))
        self.assertEqual((await hearing)['outcome'], 'timeout')
        self.assertEqual(listener.speech, [speech])
        self.assertNotIn((1, 2), waits.cooldown)
        self.assertFalse(waits.offers)

    async def test_late_ack_does_not_turn_a_reply_into_another_invitation(self):
        waits = self.waits
        clock = self.enterContext(patch('yonder.waiting.monotonic', return_value=10))
        route = asyncio.get_running_loop().create_future()
        waits.passive[2] = {'a': Route()}
        waits.passive[2]['a'].poll = route
        first = asyncio.create_task(waits.say(2, dict(sender=1, room_id=7)))
        ticket, _ = await route
        waits.listeners[1] = listener = Listening(1, 'listen', 60, asyncio.Event())
        listener.rooms = {7}
        self.assertEqual(await waits.say(1, dict(sender=2, room_id=7)), dict(outcome='wait'))
        clock.return_value += 1
        waits.offers[ticket][2].set_result('steer')
        await first
        self.assertTrue(waits.permitted(1, 2, 300))
        self.assertFalse(waits.permitted(2, 1, 300))

    async def test_wait_precedes_steer_and_permission_is_directional(self):
        waits = self.waits
        clock = self.enterContext(patch('yonder.waiting.monotonic', return_value=10))

        async def say(sender, outcome='steer'):
            peer = 3 - sender
            route = asyncio.get_running_loop().create_future()
            waits.passive[peer] = {'a': Route()}
            waits.passive[peer]['a'].poll = route
            task = asyncio.create_task(waits.say(peer, dict(sender=sender, room_id=7)))
            await asyncio.wait((task, route), timeout=1, return_when=asyncio.FIRST_COMPLETED)
            if route.done():
                ticket, _ = route.result()
                waits.offers[ticket][2].set_result(outcome)
            else:
                self.assertTrue(task.done())
            del waits.passive[peer]
            return (await task)['outcome']

        self.assertEqual(await say(1), 'steer')
        self.assertEqual(await say(1), 'cooldown')
        self.assertEqual(await say(2), 'steer')
        self.assertEqual(await say(1), 'steer')
        self.assertEqual(await say(1), 'steer')
        clock.return_value += 200
        self.assertEqual(await say(1), 'cooldown')
        waits.listeners[1] = listener = Listening(1, 'letters', 300, asyncio.Event())
        listener.rooms = {7}
        self.assertEqual(await say(2), 'letters')
        listener.mode = 'listen'
        self.assertEqual(await say(2), 'wait')
        waits.listeners.clear()
        clock.return_value += 200
        self.assertEqual(await say(1, 'busy'), 'busy')
        self.assertEqual(await say(1), 'steer')  # delayed first reply, despite cooldown
        self.assertEqual(await say(1), 'cooldown')

    async def test_live_speech_is_private_ordered_and_not_replayed(self):
        peer = self.read(self.b, 'me')['member_id']
        room = self.call(self.a, 'send', dict(member_id=peer, body='question'))['room_id']
        self.call(self.c, 'join', self.invitation())
        sources = [dict(kind='unread', room_id=room, after='start')]
        async def speak(actor, text):
            data = dict(room_id=room, text=text)

            async def authorize():
                return service.execute(self.path, actor, 'say', data, '', clock=lambda: self.now)
            return (await self.waits.signal(Reader(), 'say', data, authorize))['outcome']

        with self.assertRaisesRegex(Problem, 'not_found'):
            await speak(self.c, 'intruder')
        self.assertEqual(await speak(self.b, 'missed'), 'faded')
        listener = await self.park(self.a, sources=sources, hearing='listen')
        self.assertEqual(await speak(self.b, 'one'), 'wait')
        self.assertEqual(await speak(self.b, 'two'), 'wait')
        self.assertFalse(listener.done())
        self.call(self.b, 'send', dict(room_id=room, body='letter'))
        result = await asyncio.wait_for(listener, 2)
        self.assertEqual([v['text'] for v in result['speech']], ['one', 'two'])
        self.assertEqual(result['events'][0]['incoming_count'], 1)
        self.assertEqual(await speak(self.b, 'gone'), 'faded')
        self.call(self.a, 'block', dict(member_id=peer))
        with self.assertRaisesRegex(Problem, 'dm_blocked'):
            await speak(self.b, 'blocked')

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
        with self.assertRaisesRegex(Problem, 'gift_limit'):
            await self.writer.run(service.invoke, self.a, 'gift', dict(member_id=self.read(self.b, 'me')['member_id'], amount_g=1001), 'poor')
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


    async def test_rotation_wakes_the_old_credential_for_reauthentication(self):
        me = self.read(self.a, 'me')
        poll = await self.park(self.a, sources=[dict(kind='public', after='start')])
        data = dict(credential_id=me['credential_id'], new_key_hash=self.c)
        await self.writer.run(service.invoke, self.a, 'rotate', data, 'rotate')
        with self.assertRaisesRegex(Problem, 'unauthorized'):
            await asyncio.wait_for(poll, 3)
        self.assertFalse(self.waits.active)
