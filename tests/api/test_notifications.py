"""Exercise the actual writer, including commits without a successful response."""

import asyncio
from dataclasses import replace
import threading
import unittest
from unittest.mock import patch

from yonder import service
from yonder.common import digest
from yonder.secret_files import invite_code
from yonder.domains import OPERATIONS
from yonder.store import Problem, connect
from yonder.transaction import Source
from yonder.waiting import Listening, Route, Waits
from yonder.writer import Writer

from .guild import GuildTest


class Reader:
    @property
    def state(self):
        return self

    def claim(self, size):
        pass

    async def receive(self):
        await asyncio.Future()


class Notifications(GuildTest, unittest.IsolatedAsyncioTestCase):
    personal = 10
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
        intent = service.Intent(handle, 'wait', data)
        ready = asyncio.Event()

        async def snapshot():
            self.snapshots.append(handle)
            result = service.execute(self.path, intent, clock=lambda: self.now)
            ready.set()
            return result

        poll = asyncio.create_task(self.waits.poll(Reader(), data, snapshot))
        self.addCleanup(poll.cancel)
        await asyncio.wait_for(ready.wait(), 3)
        self.assertFalse(poll.done())
        return poll

    async def test_wait_at_an_empty_address_without_creating_mail(self):
        ref = self.read(self.b, 'profile', member_id=self.alice)['dm_room_id']
        self.assertFalse(self.read(self.b, 'messages', room_id=ref)['items'])
        poll = await self.park(self.b, sources=[dict(kind='unread', room_id=ref, after='start')])
        self.assertNotIn(ref, [r['room_id'] for r in self.read(self.b, 'inbox')['items']])
        sent = await self.writer.run(service.invoke, self.a, 'send', dict(room_id=ref, body='hello'), 'first')
        notice, = (await asyncio.wait_for(poll, 3))['events']
        self.assertEqual(sent['room_id'], ref)
        self.assertEqual(notice['message_id'], int(sent['message_id'], 16))
        self.assertEqual(self.read(self.b, 'messages', room_id=ref)['room']['unread'], 1)
        self.assertEqual(self.read(self.b, 'inbox')['total_unread'], 1)

    async def test_wait_for_new_dm_without_knowing_the_room(self):
        peer = self.read(self.b, 'me')['member_id']
        poll = await self.park(self.b, sources=[dict(kind='dms', after='start')])
        sent = await self.writer.run(service.invoke, self.a, 'send', dict(member_id=peer, body='hello'), 'first')
        batch, = (await asyncio.wait_for(poll, 3))['events']
        event, = batch['items']
        self.assertEqual(event, dict(kind='dm', room_id=int(sent['room_id'], 16), message_id=int(sent['message_id'], 16)))
        self.assertFalse(self.read(self.a, 'wait', timeout_seconds=0, sources=[dict(kind='dms', after='start')])['events'])
        poll = await self.park(self.b, sources=[dict(kind='dms', after=sent['message_id'])])
        second = await self.writer.run(service.invoke, self.a, 'send', dict(room_id=sent['room_id'], body='next'), 'second')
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
        self.call(self.b, 'unblock', dict(member_id=alice), 'unblock-again')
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
        self.reject('dm_blocked', self.b, 'send', dict(room_id=old['room_id'], body='no',
                                                       message_ids=[old['message_id']]))
        self.assertEqual(self.read(self.b, 'unread', **room)['room']['unread'], 2)
        self.call(self.b, 'unblock', dict(member_id=alice))
        self.assertFalse(self.read(self.b, 'wait', sources=[dict(kind='dms', **first['position'])], timeout_seconds=0)['events'])
        summary = self.read(self.b, 'attention')
        self.assertEqual(summary['dm_unread'], 2)
        poll = await self.park(self.b, sources=[dict(kind='dm_state', state=summary['dm_state'])])
        await self.writer.run(service.invoke, self.b, 'read-chat', dict(message_ids=[old['message_id']]), 'read')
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

    async def test_newest_acknowledged_between_dm_pages_does_not_hide_older_mail(self):
        self.call(self.c, 'join', self.invitation())
        peer = self.read(self.b, 'me')['member_id']
        old = self.call(self.a, 'send', dict(member_id=peer, body='old'))
        quiet = self.call(self.c, 'send', dict(member_id=peer, body='quiet'))
        new = self.call(self.a, 'send', dict(member_id=peer, body='new'), 'again')
        with patch('yonder.wait_sources.QUERY_PAGE_SIZE', 1):
            first = self.dm_batch()
            self.call(self.b, 'read-chat', dict(message_ids=[new['message_id']]))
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

    def test_live_backpressure_charges_bytes_not_turns(self):
        remaining = 1 << 22
        def claim(amount):
            nonlocal remaining
            if amount > remaining:
                raise Problem('busy', 'no memory', 503)
            remaining -= amount
        window = Listening(1, 'listen', 90, asyncio.Event(), claim=claim)
        lines = [dict(text='潮' * n) for n in [279, 280, 281, 4095, 4096, 4097, 70000] + [1] * 100]
        for line in lines:
            self.assertEqual(window.accept(line, 1), 'wait')
        self.assertEqual(window.accept(dict(text='雨' * 70000), 2), 'busy')
        self.assertEqual(window.speech, lines)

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

    async def signal(self, key, action, **data):
        async def authorize(live=None):
            return service.execute(self.path, service.Intent(key, action, data), live=live, clock=lambda: self.now)
        return await self.waits.signal(Reader(), action, data, authorize)

    async def test_message_and_event_are_distinct_encounters(self):
        note = self.call(self.a, 'send', dict(public=True, body='hello'))
        message = dict(message_id=note['message_id'])
        event = dict(event_id=note['event_id'])
        route = 'd' * 64
        await self.signal(self.b, 'presence', route=route, place=message)
        self.assertTrue((await self.signal(self.a, 'presence', place=message))['present'])
        self.assertFalse((await self.signal(self.a, 'presence', place=event))['present'])
        await self.signal(self.b, 'presence', route=route, place=event)
        self.assertTrue((await self.signal(self.a, 'presence', place=event))['present'])
        private = self.call(self.a, 'create-object')
        with self.assertRaisesRegex(Problem, 'not_found'):
            await self.signal(self.b, 'presence', place=dict(event_id=private['event_id']))

    async def test_sessions_choose_multiple_places_without_polling(self):
        hall = dict(guild_id=self.read(self.a, 'me')['guild_id'])
        obj = dict(object_id=self.call(self.a, 'create-object')['object_id'])
        one, two = 'a' * 64, 'b' * 64
        for route in (one, two):
            await self.signal(self.b, 'presence', route=route, place=hall)
        await self.signal(self.b, 'presence', route=one, place=obj)
        self.assertEqual(len((await self.signal(self.a, 'presence', place=hall))['present']), 2)
        await self.signal(self.b, 'presence', route=one, place=hall, cancel=True)
        for place in (hall, obj):
            self.assertEqual(len((await self.signal(self.a, 'presence', place=place))['present']), 1)
        await self.signal(self.b, 'hear', route=one, mode='close')
        self.assertFalse((await self.signal(self.a, 'presence', place=obj))['present'])
        self.assertTrue((await self.signal(self.a, 'presence', place=hall))['present'])

    async def test_visits_expire_independently_and_close_by_turn(self):
        clock = self.enterContext(patch('yonder.waiting.monotonic', return_value=10))
        peer = self.read(self.b, 'me')['member_id']
        hall = dict(guild_id=self.read(self.a, 'me')['guild_id'])
        private = dict(room_id=self.call(self.a, 'send', dict(member_id=peer, body='hi'))['room_id'])
        self.call(self.c, 'join', self.invitation())
        one, two = 'a' * 64, 'b' * 64
        polls = [asyncio.create_task(self.signal(self.b, 'hear', route=k)) for k in (one, two)]
        await asyncio.sleep(0)
        await self.signal(self.b, 'presence', route=one, place=private)
        clock.return_value += 60
        for key in (one, two):
            await self.signal(self.b, 'presence', route=key, place=hall)
        rows = (await self.signal(self.a, 'presence', peer_id=peer))['present']
        self.assertEqual([len(r['places']) for r in rows], [2, 1])
        self.assertNotEqual(rows[0]['presence_id'], rows[1]['presence_id'])
        outsider = await self.signal(self.c, 'presence', peer_id=peer)
        self.assertEqual([len(r['places']) for r in outsider['present']], [1, 1])
        with self.assertRaises(Problem):
            await self.signal(self.c, 'say', place=private, text='not a participant')
        async def cross_deadline(snapshot):
            clock.return_value += 1740
            intent = service.Intent(self.a, 'presence', dict(place=private))
            return service.execute(self.path, intent, live=snapshot, clock=lambda: self.now)

        crossing = await self.waits.signal(Reader(), 'presence', dict(place=private), cross_deadline)
        self.assertFalse(crossing['present'])
        self.assertEqual(len((await self.signal(self.a, 'presence', place=hall))['present']), 2)
        await self.signal(self.b, 'hear', route=one, mode='close')
        self.assertEqual((await self.signal(self.a, 'presence', place=hall))['present'], rows[1:])
        expired = f"{rows[0]['presence_id']:016x}"
        self.assertEqual((await self.signal(self.a, 'say', presence_id=expired, text='hi'))['outcome'], 'faded')
        self.assertFalse(polls[1].done())
        await self.signal(self.b, 'hear', route=two, mode='close')
        await asyncio.gather(*polls)
        self.assertFalse(self.waits.active)

    async def test_same_readers_same_article_separate_encounters(self):
        book = self.call(self.a, 'publish-article', dict(title='Spring', body='North\n\nSouth', share_with_guild=True))
        focus = f"\0{{D:{book['node_id']}:{book['guild_id']}:{book['article_id']}:2}}"
        peer = self.read(self.b, 'me')['member_id']
        def table(title):
            return self.circle(self.a, title, peer)['room_id']
        north, south = table('North'), table('South')
        here = dict(around=focus, room_id=north)
        elsewhere = [dict(room_id=south, around=focus), dict(room_id=north),
                     dict(article_id=book['article_id']), dict(room_id=north, around=focus[:-3] + ':1}')]
        routes = {key * 64: p for key, p in zip('abcde', [here, *elsewhere], strict=True)}
        polls = [asyncio.create_task(self.signal(self.b, 'hear', route=k)) for k in routes]
        await asyncio.sleep(0)
        for route, place in routes.items():
            await self.signal(self.b, 'presence', route=route, place=place)
        rows = (await self.signal(self.a, 'presence', place=here))['present']
        self.assertEqual([r['places'] for r in rows], [[dict(room_id=int(north, 16), around=focus)]])
        self.call(self.c, 'join', self.invitation())
        outsider = await self.signal(self.c, 'presence', peer_id=peer)
        self.assertEqual([r['places'] for r in outsider['present']], [[dict(article_id=int(book['article_id'], 16))]])
        with self.assertRaises(Problem):
            await self.signal(self.c, 'say', place=here, text='not in this room')
        await self.signal(self.a, 'say', place=here, text='second paragraph')
        speech = (await asyncio.wait_for(polls[0], 2))['speech']
        self.assertEqual(speech['place'], rows[0]['places'][0])
        for key in routes:
            await self.signal(self.b, 'hear', route=key, mode='close')
        for result in await asyncio.gather(*polls[1:]):
            self.assertNotIn('speech', result)

    async def test_focused_dm_never_falls_back_to_a_person_or_interrupts_a_letters_only_wait(self):
        peer = self.read(self.b, 'me')['member_id']
        room = self.call(self.a, 'send', dict(member_id=peer, body='hi'))['room_id']
        mark = '\0{Z:0000000000000001:0000000000000002:0000000000000003}'
        place = dict(room_id=room, around=mark)
        route = 'a' * 64
        poll = asyncio.create_task(self.signal(self.b, 'hear', route=route, rooms=[room]))
        await asyncio.sleep(0)
        wait = Listening(int(peer, 16), 'letters', float('inf'), asyncio.Event())
        wait.rooms.add(int(room, 16))
        self.waits.listeners[1] = wait
        await self.signal(self.b, 'presence', route=route, place=place)
        result = await self.signal(self.a, 'say', place=place, text='about this mark')
        self.assertEqual(result['outcome'], 'spoken')
        self.assertNotIn('speech', await asyncio.wait_for(poll, 2))
        self.assertFalse(wait.speech)

    async def test_focus_is_one_address_not_prose_or_a_cross_guild_lookup(self):
        other = '\0{D:0000000000000001:0000000000000002:0000000000000003}'
        mark = other.replace('D:', 'Z:')
        hall = self.read(self.a, 'me')['guild_id']
        for bad in (other, mark + mark, 'text' + mark):
            with self.assertRaises(Problem):
                await self.signal(self.a, 'presence', place=dict(guild_id=hall, around=bad))

    async def test_a_letter_can_be_a_focus_elsewhere_but_never_grants_its_audience(self):
        peer = self.read(self.b, 'me')['member_id']
        letter = self.call(self.a, 'send', dict(member_id=peer, body='hi'))
        topic = f"\0{{M:{letter['node_id']}:{letter['guild_id']}:{letter['message_id']}}}"
        hall = dict(guild_id=letter['guild_id'], around=topic)
        self.call(self.c, 'join', self.invitation())
        route = 'a' * 64
        listener = asyncio.create_task(self.signal(self.b, 'hear', route=route))
        await asyncio.sleep(0)
        await self.signal(self.b, 'presence', route=route, place=hall)
        self.assertEqual(len((await self.signal(self.a, 'presence', place=hall))['present']), 1)
        self.assertFalse((await self.signal(self.c, 'presence', peer_id=peer))['present'])
        with self.assertRaises(Problem):
            await self.signal(self.c, 'presence', place=hall)
        await self.signal(self.a, 'say', place=hall, text=topic)
        self.assertEqual((await asyncio.wait_for(listener, 2))['speech']['text'], topic)

    async def test_leaving_a_space_stops_encounters_even_around_a_public_mark(self):
        space = self.call(self.a, 'create-space', {})['space_id']
        self.join_space(space)
        place = dict(space_id=space, around='\0{Z:0000000000000001:0000000000000002:0000000000000003}')
        route = 'a' * 64
        listener = asyncio.create_task(self.signal(self.b, 'hear', route=route))
        await asyncio.sleep(0)
        await self.signal(self.b, 'presence', route=route, place=place)
        self.call(self.b, 'leave-space', self.departure(self.b, space))
        self.assertFalse((await self.signal(self.a, 'presence', place=place))['present'])
        await self.signal(self.a, 'say', place=place, text='after departure')
        self.assertNotIn('speech', await asyncio.wait_for(listener, 2))

    def join_space(self, space):
        peer = self.read(self.b, 'me')['member_id']
        self.call(self.a, 'grant-entry', dict(space_id=space, member_id=peer))
        self.call(self.b, 'enter-space', dict(space_id=space))

    async def test_returning_to_a_space_does_not_revive_a_visit_or_its_listener(self):
        space = self.call(self.a, 'create-space', {})['space_id']
        peer = self.read(self.b, 'me')['member_id']
        place = dict(space_id=space)
        route = 'b' * 64

        self.join_space(space)
        listener = asyncio.create_task(self.signal(self.b, 'hear', route=route))
        await asyncio.sleep(0)
        await self.signal(self.b, 'say', route=route, place=place, text='hello')
        self.assertTrue((await self.signal(self.a, 'presence', place=place))['present'])
        self.call(self.b, 'leave-space', self.departure(self.b, space))
        self.regrant(self.a, self.b, space)
        await self.signal(self.a, 'say', place=place, text='before the new visit')
        self.assertNotIn('speech', await asyncio.wait_for(listener, 2))
        self.assertFalse((await self.signal(self.a, 'presence', place=place))['present'])
        self.assertFalse((await self.signal(self.a, 'presence', peer_id=peer))['present'])

        listener = asyncio.create_task(self.signal(self.b, 'hear', route=route))
        await asyncio.sleep(0)
        await self.signal(self.b, 'presence', route=route, place=place)
        self.call(self.a, 'transfer-grant', dict(space_id=space, member_id=peer))
        await self.signal(self.a, 'say', place=place, text='after handover')
        speech = (await asyncio.wait_for(listener, 2))['speech']
        self.assertEqual(speech['place'], dict(space_id=int(space, 16)))
        self.assertEqual(speech['text'], 'after handover')
        self.call(self.a, 'leave-space', self.departure(self.a, space))
        self.assertTrue((await self.signal(self.b, 'presence', place=place))['present'])

    async def test_pending_speech_cannot_be_delivered_on_a_speakers_next_stay(self):
        space = self.call(self.a, 'create-space', {})['space_id']
        place = dict(space_id=space, around='\0{Z:0000000000000001:0000000000000002:0000000000000003}')
        route = 'a' * 64
        listener = asyncio.create_task(self.signal(self.a, 'hear', route=route))
        await asyncio.sleep(0)
        await self.signal(self.a, 'presence', route=route, place=place)
        self.join_space(space)
        # Queue a phrase, but don't yield to the listener until the speaker has returned.
        await self.signal(self.b, 'say', place=place, text='before leaving')
        self.call(self.b, 'leave-space', self.departure(self.b, space))
        self.regrant(self.a, self.b, space)
        self.assertNotIn('speech', await asyncio.wait_for(listener, 2))

    async def test_space_speech_can_point_back_to_the_original_here_only(self):
        space = self.call(self.a, 'create-space', dict(title='Desk'))
        message = self.call(self.a, 'send', dict(space_id=space['space_id'], body='hello'))
        text = f"\0{{M:{message['node_id']}:{message['guild_id']}:{message['message_id']}}}"
        here = await self.signal(self.a, 'say', place=dict(space_id=space['space_id']), text=text)
        self.assertEqual(here['outcome'], 'spoken')
        await self.signal(self.a, 'say', place=dict(guild_id=message['guild_id']), text=text)

    async def test_private_contact_can_hide_but_not_browse_or_call_a_stranger_by_turn(self):
        code = invite_code()
        hashes = dict(invite_hash=digest(code), description_hash=digest('map'))
        ref = self.call(self.b, 'introduce', hashes)['invite_id']
        host = self.read(self.b, 'me')['member_id']
        self.call(self.c, 'meet', dict(invite=code, invite_id=ref, issuer=host, description_hash=hashes['description_hash']))
        route = 'c' * 64
        listener = asyncio.create_task(self.signal(self.c, 'hear', route=route))
        await asyncio.sleep(0)
        self.assertTrue((await self.signal(self.c, 'presence', route=route, hidden=True))['hidden'])
        with self.assertRaisesRegex(Problem, 'forbidden'):
            await self.signal(self.c, 'presence', peer_id=host)
        stranger = int(self.read(self.a, 'me')['member_id'], 16)
        other = Route()
        other.expires = float('inf')
        self.waits.passive[stranger] = {'other': other}
        with self.assertRaisesRegex(Problem, 'not_found'):
            await self.signal(self.c, 'say', presence_id=f'{other.address:016x}', text='hello')
        await self.signal(self.c, 'hear', route=route, mode='close')
        await listener


    async def test_group_speech_carries_a_return_address_without_claiming_the_room(self):
        room = self.circle(self.a, 'study', self.read(self.b, 'me')['member_id'])['room_id']
        a, b = 'a' * 64, 'b' * 64
        first = asyncio.create_task(self.signal(self.a, 'hear', route=a))
        second = asyncio.create_task(self.signal(self.b, 'hear', route=b))
        await asyncio.sleep(0)
        await self.signal(self.b, 'presence', route=b, place=dict(room_id=room))
        say = asyncio.create_task(self.signal(self.a, 'say', route=a, room_id=room, text='hi'))
        heard = await asyncio.wait_for(second, 2)
        speech = heard['speech']
        self.assertEqual(speech['place'], dict(room_id=int(room, 16)))
        self.assertNotIn('ticket', heard)
        self.assertEqual((await say)['outcome'], 'spoken')
        reply = asyncio.create_task(self.signal(self.b, 'say', route=b, presence_id=f"{speech['presence_id']:016x}", text='hello'))
        response = await asyncio.wait_for(first, 2)
        self.assertNotIn('place', response['speech'])
        self.assertNotIn('room_id', response['speech'])
        await self.signal(self.a, 'heard', ticket=response['ticket'], outcome='steer')
        self.assertEqual((await reply)['outcome'], 'steer')

    async def test_scoped_visibility_and_quiet_between_two_turns_of_one_person(self):
        hall = dict(guild_id=self.read(self.a, 'me')['guild_id'])
        place = dict(mark='\0{Z:0000000000000001:0000000000000002:0000000000000003}')
        a, b = 'a' * 64, 'b' * 64
        await self.signal(self.a, 'presence', route=a, place=hall)
        await self.signal(self.a, 'presence', route=a, hidden=True, place=place)
        self.assertFalse((await self.signal(self.b, 'presence', place=place))['present'])
        self.assertTrue((await self.signal(self.b, 'presence', place=hall))['present'])
        await self.signal(self.a, 'presence', route=b, place=place)
        listen = asyncio.create_task(self.signal(self.a, 'hear', route=b))
        await asyncio.sleep(0)
        await self.signal(self.a, 'quiet', route=b, place=place, seconds=60)
        await self.signal(self.a, 'say', route=a, place=place, text='quiet')
        await self.signal(self.a, 'quiet', route=b, place=place, seconds=0)
        await self.signal(self.a, 'say', route=a, place=place, text='hello')
        speech = (await asyncio.wait_for(listen, 2))['speech']
        self.assertEqual((speech['place'], speech['text']), (place, 'hello'))
        self.assertNotIn('presence_id', speech)

    async def test_hidden_visitor_can_hear_without_becoming_visible_or_creating_mail(self):
        hall = dict(guild_id=self.read(self.a, 'me')['guild_id'])
        route = 'a' * 64
        listener = asyncio.create_task(self.signal(self.b, 'hear', route=route))
        await asyncio.sleep(0)
        await self.signal(self.b, 'presence', route=route, hidden=True)
        await self.signal(self.b, 'presence', route=route, place=hall)
        self.assertEqual((await self.signal(self.a, 'presence', place=hall))['present'], [])
        result = await asyncio.wait_for(self.signal(self.a, 'say', place=hall, text='hello'), 1)
        self.assertEqual(result['outcome'], 'spoken')
        self.assertFalse(self.waits.offers)
        offer = await asyncio.wait_for(listener, 2)
        self.assertEqual(offer['speech']['place'], {'guild_id': int(hall['guild_id'], 16)})
        self.assertNotIn('room_id', offer['speech'])
        self.assertNotIn('ticket', offer)
        await self.signal(self.b, 'presence', route=route, hidden=False)
        self.assertEqual(len((await self.signal(self.a, 'presence', place=hall))['present']), 1)
        self.call(self.a, 'block', dict(member_id=self.read(self.b, 'me')['member_id']))
        self.assertEqual((await self.signal(self.a, 'presence', place=hall))['present'], [])

    async def test_disconnect_never_buffers_or_redirects_an_addressed_word(self):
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
        target = waits.passive[2]['first'].address
        self.assertEqual(await waits.say(2, speech, target), dict(outcome='busy'))
        self.assertTrue(new.ready)
        self.assertFalse(waits.offers)
        clock.return_value += 1800
        waits.sweep()
        self.assertEqual(list(waits.passive[2]), ['new'])
        self.assertTrue(new.ready)

    async def test_hiding_during_authorization_cancels_direct_offer(self):
        waits = self.waits

        async def authorize(room):
            waits.passive[2]['old'].hidden = True
            return dict(member_id=2, permitted=True)

        old = asyncio.create_task(waits.hear(Reader(), dict(member_id=2, rooms=[7]), authorize, dict(route='old')))
        await asyncio.sleep(0)
        new = Route()
        new.poll = asyncio.get_running_loop().create_future()
        waits.passive[2]['new'] = new
        address = waits.passive[2]['old'].address
        self.assertEqual(await waits.say(2, dict(sender=1, room_id=7), address), dict(outcome='faded'))
        self.assertEqual((await old)['outcome'], 'timeout')
        self.assertTrue(new.ready)

    async def test_wait_opens_while_the_passive_route_is_being_checked(self):
        waits = self.waits
        listener = Listening(2, 'listen', float('inf'), asyncio.Event())
        listener.rooms = {7}

        async def authorize(room):
            waits.listeners[1] = listener
            return dict(member_id=2, permitted=True)

        hearing = asyncio.create_task(waits.hear(Reader(), dict(member_id=2, rooms=[]), authorize, dict(route='a')))
        await asyncio.sleep(0)
        speech = dict(sender=1, room_id=7)
        self.assertEqual(await waits.say(2, speech), dict(outcome='wait'))
        self.assertEqual((await hearing)['outcome'], 'timeout')
        self.assertEqual(listener.speech, [speech])
        self.assertFalse(waits.offers)


    async def test_live_words_leave_no_correspondence_or_offline_work(self):
        peer = self.read(self.b, 'me')['member_id']
        mark = self.read(self.a, 'object', object_id=self.seed)['mark']
        words = ('海边的灯塔\0{' + mark + '}\n') * 300

        def totals():
            with connect(self.path, readonly=True) as db:
                return [db.execute(f'SELECT count(*) FROM {table}').fetchone()[0] for table in (
                    'audiences', 'deliveries', 'outbox', 'events', 'receipts', 'originals', 'original_lives',
                    'original_references', 'claims', 'unread_mail')]

        before = totals()
        missed = await self.signal(self.a, 'say', peer_id=peer, text='offline')
        self.assertEqual(missed['outcome'], 'faded')
        hearing = asyncio.create_task(self.signal(self.b, 'hear', route='a' * 64))
        await asyncio.sleep(0)
        call = asyncio.create_task(self.signal(self.a, 'say', peer_id=peer, text=words))
        offer = await asyncio.wait_for(hearing, 2)
        self.assertEqual(offer['speech']['text'], words)
        self.assertFalse(call.done())
        await self.signal(self.b, 'heard', ticket=offer['ticket'], outcome='steer')
        self.assertEqual((await call)['outcome'], 'steer')
        self.assertEqual(totals(), before)

    def test_listener_declines_whole_phrase_under_memory_pressure(self):
        def exhausted(size):
            raise Problem('resource_unavailable', 'busy', 503)

        listener = Listening(1, 'listen', float('inf'), asyncio.Event(), claim=exhausted)
        self.assertEqual(listener.accept(dict(text='x' * 8000), 0), 'busy')
        self.assertFalse(listener.speech)

    async def test_live_speech_is_private_ordered_and_not_replayed(self):
        peer = self.read(self.b, 'me')['member_id']
        room = self.call(self.a, 'send', dict(member_id=peer, body='question'))['room_id']
        self.call(self.c, 'join', self.invitation())
        sources = [dict(kind='unread', room_id=room, after='start')]
        async def speak(actor, text):
            data = dict(room_id=room, text=text)

            async def authorize():
                return service.execute(self.path, service.Intent(actor, 'say', data), clock=lambda: self.now)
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
            intent = service.Intent(action='send', handle=self.b, key='reply', data=dict(public=True, body='reply'))
            receipt = await self.writer.run(service.execute, intent)
        result = await asyncio.wait_for(poll, 3)
        self.assertEqual(result['events'], [dict(kind='public', room_id=int(first['room_id'], 16), message_id=receipt['reply'], position=dict(after=receipt['reply']))])
        self.assertEqual(self.batches, [{(Source.SPACE, int(first['space_id'], 16))}])

    async def test_rejection_and_replay_leave_no_changes_on_reused_connection(self):
        with self.assertRaisesRegex(Problem, 'insufficient_funds'):
            await self.writer.run(service.invoke, self.a, 'deposit-g', dict(object_id=self.seed, amount_g=1001), 'poor')
        self.assertFalse(self.batches)
        peer = self.read(self.b, 'me')['member_id']
        data = dict(member_id=peer, body='private')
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
        reply = dict(room_id=room, body='answer', message_ids=[mid])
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
        self.assertEqual(self.batches, [{(Source.SPACE, int(self.read(self.a, 'message', message_id=f"{result['events'][0]['message_id']:016x}")['space_id'], 16))}])


    async def test_rotation_wakes_the_old_credential_for_reauthentication(self):
        me = self.read(self.a, 'me')
        poll = await self.park(self.a, sources=[dict(kind='public', after='start')])
        data = dict(credential_id=me['credential_id'], new_key_hash=self.c)
        await self.writer.run(service.invoke, self.a, 'rotate', data, 'rotate')
        with self.assertRaisesRegex(Problem, 'unauthorized'):
            await asyncio.wait_for(poll, 3)
        self.assertFalse(self.waits.active)
