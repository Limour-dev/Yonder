"""One event loop owns live listeners. No speech is retained between requests."""
import asyncio
from collections import Counter
from math import ceil
from secrets import randbelow, token_hex
from time import monotonic

from .common import digest
from .presence import Encounter, Location, Visit
from .store import Problem
from .wait_sources import interests
from .transaction import Source


PRESENCE_TTL = 30 * 60


class Wake(asyncio.Event):
    recheck = False

    def clear(self):
        self.recheck = False
        super().clear()


def reserve_voice(claim, speech):
    # Charge the receiving request through serialization, even after the speaker
    # has gone. Allow for Unicode, JSON escapes and the encrypted response.
    claim(1024 + 32 * len(speech['text']))


class Listening:
    def __init__(self, member, mode, deadline, wake, route=None, claim=None):
        self.route = route
        self.claim = claim
        self.member, self.mode, self.deadline, self.wake = member, mode, deadline, wake
        self.limit = deadline
        if mode == 'listen':
            # Leave room for a whole phrase starting just before an idle renewal.
            self.deadline = min(deadline, monotonic() + 60)
        self.rooms = set()
        self.speech = []

    def accept(self, speech, now):
        if self.mode == 'letters':
            return 'letters'
        if self.claim:
            try:
                reserve_voice(self.claim, speech)
            except Problem:
                return 'busy'
        if not self.speech:
            self.limit = min(self.limit, now + 60)
        self.speech.append(speech)
        self.deadline = min(self.limit, now + (15 if self.mode == 'listen' else 0))
        self.wake.set()
        return 'wait' if self.mode == 'listen' else 'view'


class Route:
    """A turn outlives individual polls. Never buffer speech between them."""
    def __init__(self):
        self.poll = None
        self.expires = 0
        self.address = randbelow(2**63 - 1) + 1
        self.places = {}
        self.hidden = False
        self.private = set()
        self.quiet = {}

    def visible(self, place):
        return not self.hidden and place not in self.private

    def leave(self, place):
        self.places.pop(place, None)
        self.private.discard(place)

    def visit(self, visit, now):
        self.places[visit.location] = visit, now + PRESENCE_TTL
        self.expires = max(self.expires, now + PRESENCE_TTL)

    def at(self, location, now):
        if (entry := self.places.get(location)) and entry[1] > now:
            return entry[0]

    def expire(self, now):
        for place, (_, until) in list(self.places.items()):
            if until <= now:
                self.leave(place)
        for place, until in list(self.quiet.items()):
            if until <= now:
                del self.quiet[place]

    @property
    def ready(self):
        return self.poll is not None and not self.poll.done()


class Waits:
    def __init__(self, connections=128):
        self.limit = connections // 2
        self.active = Counter()
        self.pending = {}
        self.listeners = {}
        self.passive = {}
        self.offers = {}
        self.quiet = {}

    def sweep(self):
        now = monotonic()
        for actor in list(self.passive):
            self.routes(actor, now)
        for actor, until in list(self.quiet.items()):
            if until <= now:
                del self.quiet[actor]

    def routes(self, actor, now):
        turns = self.passive.get(actor, {})
        for key, route in list(turns.items()):
            route.expire(now)
            if route.poll is None and route.expires <= now:
                del turns[key]
        if not turns:
            self.passive.pop(actor, None)
        return turns

    def visit(self, actor, key, rooms):
        now = monotonic()
        if key and (route := self.routes(actor, now).get(key)):
            for room in rooms:
                route.visit(Visit.dm(actor, room), now)

    def turns(self):
        now = monotonic()
        for owner in list(self.passive):
            for route in self.routes(owner, now).values():
                yield owner, route

    def muted(self, owner, route, place, now):
        return max(self.quiet.get(owner, 0), self.quiet.get((owner, place), 0),
                   route.quiet.get(None, 0), route.quiet.get(place, 0)) > now

    def snapshot(self, data):
        # Send only immutable candidate addresses to the authenticated database reader.
        peer, turn = (int(data[k], 16) if k in data else None for k in ('peer_id', 'presence_id'))
        place = Location.of(data['place']) if 'place' in data else None
        for owner, route in self.turns():
            if route.hidden or peer and owner != peer or turn and route.address != turn:
                continue
            if place:
                if not route.visible(place) or place not in route.places:
                    continue
                visits = (route.places[place][0],)
            else:
                visits = tuple(visit for visit, _ in route.places.values() if route.visible(visit.location))
            yield route.address, (owner, visits)

    def notify(self, changed):
        scopes = {kind for kind, _ in changed}
        for signal, keys in self.pending.items():
            if not keys.isdisjoint(changed) or not keys.isdisjoint(scopes):
                if scopes.intersection((Source.CREDENTIAL, Source.SPACE, Source.ACCESS, Source.BLOCKS, 'session')):
                    signal.recheck = True
                signal.set()

    def admit(self, member):
        if self.active[member] >= max(1, self.limit // 8) or self.active.total() >= self.limit:
            raise Problem('wait_limit', 'close another wait or retry later', 429)
        self.active[member] += 1

    def release(self, member):
        self.active[member] -= 1
        if not self.active[member]:
            del self.active[member]

    async def signal(self, reader, action, data, authorize):
        if action == 'presence' and 'hidden' not in data and not data.get('cancel'):
            result = await authorize(dict(self.snapshot(data)))
        elif action == 'say' and 'presence_id' in data:
            result = await authorize({r.address: owner for owner, r in self.turns() if not r.hidden})
        else:
            result = await authorize()
        actor = result['member_id']
        if action == 'presence':
            visit = result.pop('visit', None)
            if key := data.get('route'):
                now = monotonic()
                turns = self.routes(actor, now)
                route = turns.get(key)
                if not route:
                    if data.get('cancel') or 'hidden' in data and not visit:
                        raise Problem('expired', 'no active session', 410)
                    if len(turns) >= max(1, self.limit // 8):
                        raise Problem('busy', 'too many sessions', 429)
                    route = turns[key] = Route()
                    self.passive[actor] = turns
                if 'hidden' in data:
                    hidden = data['hidden']
                    if visit:
                        route.visit(visit, now)
                        (route.private.add if hidden else route.private.discard)(visit.location)
                    else:
                        route.hidden = hidden
                    return dict(result, hidden=hidden, outcome='ready')
                if data.get('cancel'):
                    route.leave(Location.of(data['place']))
                else:
                    route.visit(visit, now)
            elif data.get('cancel'):
                raise Problem('invalid_fields', 'identify your session')
            # The database check can straddle a departure or one place's deadline.
            active = {r.address: r for _, r in self.turns() if not r.hidden}
            now = monotonic()
            present = []
            for row in result.pop('present'):
                if current := active.get(row['presence_id']):
                    places = [v.location.fields() for v in row['places'] if current.visible(v.location) and current.at(v.location, now) == v]
                    if places or 'presence_id' in data:
                        present.append(dict(row, places=places))
            return dict(result, present=present, outcome='ready')
        if action == 'quiet':
            seconds = data['seconds']
            now = monotonic()
            place = Location.of(data['place']) if 'place' in data else None
            rules, scope = self.quiet, (actor, place) if place else actor
            if key := data.get('route'):
                route = self.routes(actor, now).get(key)
                if not route:
                    raise Problem('expired', 'no active session', 410)
                rules, scope = route.quiet, place
            if seconds:
                rules[scope] = now + seconds
            else:
                rules.pop(scope, None)
            return dict(result, outcome='quiet' if seconds else 'ready', seconds=seconds)
        if action == 'heard':
            offer = self.offers.get(data['ticket'])
            if not offer or actor != offer[0] or offer[2].done():
                raise Problem('expired', 'offer already closed', 410)
            offer[2].set_result(data['outcome'])
            return dict(result, outcome='ready')
        if action == 'hear':
            return await self.hear(reader, result, authorize, data)
        peer, target = result.pop('peer', None), result.pop('target', None)
        speech = dict(sender=actor, name=result.pop('name', ''), text=data['text'])
        now = monotonic()
        source = self.routes(actor, now).get(data.get('route'))
        place = result['visit'].location if 'visit' in result else Location('room_id', result.get('room_id'))
        if source and source.visible(place):
            speech['presence_id'] = source.address
        if visit := result.pop('visit', None):
            if source:
                source.visit(visit, now)
            speech['place'] = visit.location.fields()
            # No recipient count or receipt: a hidden listener must remain invisible.
            for owner, route in self.turns():
                if route is not source and route.ready and not self.muted(owner, route, visit.location, now):
                    if listener := route.at(visit.location, now):
                        route.poll.set_result((Encounter(visit, listener), speech))
            return dict(result, outcome='spoken')
        if not peer:
            return dict(result, outcome='faded')
        if room := result.get('room_id'):
            speech['room_id'] = room
            if source:
                source.visit(Visit.dm(actor, room), now)
        return result | await self.say(peer, speech, target)

    async def hear(self, reader, result, authorize, data):
        actor, rooms = result['member_id'], result.pop('rooms')
        key = data['route']
        turns = self.routes(actor, monotonic())
        route = turns.get(key)
        if data.get('mode') == 'close':
            if route:
                del turns[key]
                if route.ready:
                    route.poll.set_result(None)
            return dict(result, outcome='ready')
        if route and route.poll:
            raise Problem('busy', 'already listening on this route', 409)
        if not route and len(turns) >= max(1, self.limit // 8):
            raise Problem('wait_limit', 'close another listener', 429)
        self.admit(actor)
        first_poll = route is None
        if first_poll:
            self.passive[actor] = turns
            route = turns[key] = Route()
        disconnected = asyncio.create_task(reader.receive())
        future = route.poll = asyncio.get_running_loop().create_future()
        if first_poll:
            self.visit(actor, key, rooms)
        try:
            await asyncio.wait((future, disconnected), timeout=10, return_when=asyncio.FIRST_COMPLETED)
            if not future.done() or disconnected.done() or future.result() is None:
                return dict(result, outcome='timeout')
            delivery, speech = future.result()
            checked = await authorize(delivery if isinstance(delivery, Encounter) else speech)
            now = monotonic()
            permitted = (turns.get(key) is route and checked['member_id'] == actor and
                         checked['permitted'] and not disconnected.done())
            if isinstance(delivery, Encounter):
                location = delivery.listener.location
                if location.field == 'room_id' and any(
                        s.member == actor and s.mode == 'letters' and location.ref in s.rooms and s.deadline > now
                        for s in self.listeners.values()):
                    return dict(result, outcome='timeout')
                if permitted and route.at(location, now) == delivery.listener and not self.muted(actor, route, location, now):
                    reserve_voice(reader.state.claim, speech)
                    return dict(result, outcome='offer', speech=speech)
                return dict(result, outcome='timeout')
            ticket = delivery
            if ticket not in self.offers:
                return dict(result, outcome='timeout')
            _, target, ack = self.offers[ticket]
            if target:
                permitted &= not route.hidden
            outcome = self.foreground(actor, speech, now, key if target else None) if permitted else 'faded'
            if not outcome and self.muted(actor, route, Location('room_id', speech.get('room_id')), now):
                outcome = 'quiet'
            if outcome:
                if not ack.done():
                    ack.set_result(outcome)
                return dict(result, outcome='timeout')
            try:
                reserve_voice(reader.state.claim, speech)
            except Problem:
                if not ack.done():
                    ack.set_result('busy')
                raise
            return dict(result, outcome='offer', ticket=ticket, speech=speech)
        finally:
            route.poll = None
            # A broken poll is not a departure. Never renew individual places here.
            route.expires = monotonic() + PRESENCE_TTL
            self.release(actor)
            disconnected.cancel()
            await asyncio.gather(disconnected, return_exceptions=True)

    def foreground(self, peer, speech, now, key=None):
        targets = (s for s in reversed(self.listeners.values()) if s.member == peer and
                   (key is None or s.route == key) and speech.get('room_id') in s.rooms and s.deadline > now)
        target = min(targets, key=lambda s: ('listen', 'letters', 'view').index(s.mode), default=None)
        if target:
            return target.accept(speech, now)
        if self.quiet.get(peer, 0) > now:
            return 'quiet'

    async def say(self, peer, speech, target=None):
        now = monotonic()
        turns = self.routes(peer, now)
        key = None
        if target:
            key = next((k for k, r in turns.items() if r.address == target and not r.hidden), None)
            if not key:
                return dict(outcome='faded')
        if outcome := self.foreground(peer, speech, now, key):
            result = dict(outcome=outcome)
            if outcome == 'quiet':
                result['seconds'] = ceil(self.quiet[peer] - now)
            return result
        if not key:
            # A call to a person reaches one available turn, never every workspace.
            ready = [r for r in reversed(turns.values()) if r.ready]
            if not ready:
                return dict(outcome='faded')
            place = Location('room_id', speech.get('room_id'))
            ready = [r for r in ready if not self.muted(peer, r, place, now)]
            if not ready:
                return dict(outcome='quiet')
            route = next((r for r in ready if place in r.places), ready[0])
        else:
            route = turns[key]
            if self.muted(peer, route, Location('room_id', speech.get('room_id')), now):
                return dict(outcome='quiet')
        return dict(outcome=await self.offer(peer, route, speech, target))

    async def offer(self, peer, route, speech, target=None):
        if not route.ready:
            return 'busy'
        ticket = token_hex(32)
        ack = asyncio.get_running_loop().create_future()
        self.offers[ticket] = peer, target, ack
        route.poll.set_result((ticket, speech))
        try:
            return await asyncio.wait_for(ack, 8)
        except TimeoutError:
            return 'unknown'
        finally:
            del self.offers[ticket]

    async def poll(self, reader, data, snapshot, *, token=None, lifetime=None, claim=None):
        timeout = data['timeout_seconds']
        if not timeout:
            result = await snapshot()
            result.pop('_listening', None)
            result.pop('_public_stream', None)
            return result
        deadline = monotonic() + (min(timeout, lifetime) if lifetime is not None else timeout)

        def subscribe(member, stream=None):
            keys = interests(data, member, stream)
            if token:
                keys.add(('session', digest(token)))
            self.pending[signal] = keys

        signal = Wake()
        subscribe(None)
        disconnected = asyncio.create_task(reader.receive())
        member = None
        try:
            while True:
                signal.clear()
                final = monotonic() >= deadline
                result = await snapshot()
                rooms = result.pop('_listening', set())
                stream = result.pop('_public_stream', None)
                if disconnected.done():
                    raise ConnectionError('wait abandoned')
                if member is None:
                    self.admit(result['member_id'])
                    member = result['member_id']
                    subscribe(member, stream)
                    listener = Listening(member, data.get('hearing'), deadline, signal, data.get('route'), claim)
                    self.listeners[signal] = listener
                    self.visit(member, listener.route, rooms)
                listener.rooms = rooms
                if signal.is_set():
                    if not final:
                        continue
                    if signal.recheck:
                        raise Problem('busy', 'access changed during final snapshot; retry from the same positions', 503)
                deadline = listener.deadline
                if result['status'] != 'timeout' or monotonic() >= deadline:
                    if heard := [s for s in listener.speech if s['room_id'] in rooms]:
                        result.update(speech=heard, status='changed')
                    return result
                wake = asyncio.create_task(signal.wait())
                try:
                    # W(Q) samples level-triggered facts, never a full Q per commit.
                    interval = deadline - monotonic()
                    if 'question_id' in data:
                        interval = min(3, interval)
                    await asyncio.wait((wake, disconnected), timeout=max(0, interval),
                                       return_when=asyncio.FIRST_COMPLETED)
                    if disconnected.done():
                        raise ConnectionError('wait abandoned')
                finally:
                    wake.cancel()
        finally:
            del self.pending[signal]
            if member is not None:
                del self.listeners[signal]
                self.release(member)
            disconnected.cancel()
            await asyncio.gather(disconnected, return_exceptions=True)
