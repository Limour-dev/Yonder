"""Live-only host pipe. One authenticated long poll per registered guild, never per DM."""
from contextlib import suppress
from http.client import HTTPException
import json
from pathlib import Path
from queue import Empty, Queue
from secrets import token_hex
import sqlite3
from threading import Event, Thread
from time import monotonic

from .client import turns
from .client.addresses import address_scope, origin_of
from .client.brief import References
from .client.client_rpc import connection, send
from .client.common import encode, valid_id
from .client.guilds import Roll
from .entry import binding


ERRORS = (OSError, ValueError, KeyError, TypeError, sqlite3.Error, HTTPException, EOFError)


class Ear:
    def __init__(self, roll, pair, turn, wake):
        self.roll, self.pair = roll, pair
        self.paths, member, self.owner = roll.load(pair)
        code, resolved = connection(self.paths, member.connection)
        if code != 200:
            raise ValueError('check connection')
        self.link = *resolved[:3], member
        self.route = turns.route(turn, self.paths.home.name)
        self.answers = Queue()
        self.stop = Event()
        self.initial = {}
        node, guild = pair
        if wake.get('node') == f'{node:016x}' and wake.get('owner') == f'{guild:016x}:{self.owner}':
            self.initial['rooms'] = wake['rooms']

    def call(self, action, **data):
        status, reply = send(*self.link, action, data, '')
        if status != 200 or origin_of(reply) != self.pair or reply['member_id'] != self.owner:
            raise ValueError('changed listener identity')
        return reply

    def envelope(self, reply):
        speech = reply['speech']
        if not valid_id(speech['sender']) or any(not valid_id(speech[k]) for k in ('room_id', 'presence_id') if k in speech):
            raise ValueError('unexpected speech')
        paths, owner = self.roll.registration(self.pair)
        if paths.key != self.paths.key or owner != self.owner:
            raise ValueError('changed registration')
        with address_scope(self.roll.root):
            envelope = References(self.pair).shorten(dict(speech, guild_id=reply['guild_id']))
        if 'warning' in envelope:
            raise ValueError('unavailable address book')
        return envelope

    def run(self, output):
        while not self.stop.is_set():
            try:
                reply = self.call('hear', route=self.route, **self.initial)
                self.initial.clear()
                if reply['outcome'] != 'offer' or self.stop.is_set():
                    continue
                # A place has no remote receipt. Still match the local backend's answer to this offer.
                ticket = reply.get('ticket') or token_hex(32)
                deadline = monotonic() + 8
                outcome = 'faded'
                try:
                    speech = self.envelope(reply)
                    offer = dict(route=self.route, ticket=ticket, speech=speech, deadline=deadline)
                    output.write(encode(offer) + b'\n')
                    output.flush()
                    while True:
                        answer = self.answers.get(timeout=max(0, deadline - monotonic()))
                        if answer['ticket'] == ticket:
                            outcome = answer['outcome']
                            break
                except Empty:
                    continue  # Never guess after handing an offer to the host.
                except ERRORS:
                    pass
                if 'ticket' in reply:
                    self.call('heard', ticket=ticket, outcome=outcome)
            except ERRORS:
                self.stop.wait(2)

    def close(self):
        self.stop.set()
        with suppress(*ERRORS):
            self.call('hear', route=self.route, mode='close')


def listen(request, incoming, output):
    root = binding(Path(request['resident_home']) / 'bin/yonder', resident=True)['resident']
    roll = Roll(root)
    with roll.database() as db:
        pairs = db.execute('SELECT node,guild FROM stays WHERE member IS NOT NULL').fetchall()
    ears = {}
    for pair in pairs:
        with suppress(*ERRORS):
            ear = Ear(roll, pair, request['turn'], request.get('wake', {}))
            ears[ear.route] = ear
            Thread(target=ear.run, args=(output,), daemon=True).start()
    if not ears:
        return
    for line in incoming:
        answer = json.loads(line)
        ears[answer['route']].answers.put(answer)
    # The turn is over. Bound best-effort remote cleanup.
    deadline = monotonic() + 1
    closers = [Thread(target=ear.close, daemon=True) for ear in ears.values()]
    for worker in closers:
        worker.start()
    for worker in closers:
        worker.join(max(0, deadline - monotonic()))
