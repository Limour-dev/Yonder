"""Reconstruct the physical world from signed inputs, never from today's positions.

Only a prefix of events exists in the scratch world. Authority is checked
at each act; acyclicity is a condition on the resulting world, not its history.
There is no writer, delivery pump, clock, or access to the original bodies.
"""
import sqlite3
from itertools import zip_longest

from . import domains, interiors, objects, physics, schema, spaces
from .audit_checks import require
from .common import encode
from .custody import At, Move
from .kernel import Call
from .transaction import Transaction

PUBLICATIONS = ('set-inlet', 'withdraw-reader', 'article-access', 'write-draft', 'draft-access')
ACTIONS = PUBLICATIONS + ('place-reference', 'take-reference', 'open-interior', 'grant-entry', 'transfer-grant',
                          'create-space', 'enter-space', 'leave-space', 'fix-object', 'unfix-object', 'offer-key',
                          'withdraw-key', 'give-object', 'place-object', 'take-object', 'refuse-object')


class Interiors:
    def __init__(self, ledger, scratch):
        self.ledger = ledger
        scratch.row_factory = sqlite3.Row
        # A partial history has no credentials, receipts or prose. Its foreign
        # keys remain deferred until this scratch transaction is discarded.
        # No live writer guards: the ledger checks payment independently and a
        # loop in the prefix may be undone later. Only the final graph must fit.
        scratch.executescript(schema.sql('schema.sql') + '\n' + schema.sql('uses.sql'))
        self.db = Transaction(scratch, None)
        self.db.execute('PRAGMA defer_foreign_keys=ON')
        world = ledger.db.execute('SELECT * FROM world').fetchone()
        self.db.execute('INSERT INTO world VALUES (?,?,?,?,?,?,?,?,?,?,?,?)', world)
        self.arrivals, self.drafts = {}, {}
        self.live, self.ended = {}, set()

    def remember(self):
        row = self.ledger.db.execute('SELECT * FROM events WHERE id=?', (self.ledger.event,)).fetchone()
        self.db.execute('INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?,?)', row)

    def enroll(self, actor):
        self.remember()
        self.db.execute('INSERT INTO identities(id,admitted) VALUES (?,?)', (actor, self.ledger.event))

    def inside(self, actor, space):
        interiors.inside(self.db, actor, space)

    def send(self, room, sender, recipient, items):
        event = self.ledger.event
        self.remember()
        self.db.execute("INSERT INTO audiences VALUES (?,'fixed',NULL,?,?) ON CONFLICT(id) DO NOTHING",
                        (room, *sorted((sender, recipient))))
        delivery = self.ledger.db.execute('''SELECT message_id,stream,seq,recipient,sender,body_bytes,sent_at
            FROM deliveries WHERE message_id=?''', (event,)).fetchone()
        require(delivery and delivery['recipient'] == recipient, 'mail recipient')
        self.db.execute('''INSERT INTO deliveries(message_id,stream,seq,recipient,sender,body_bytes,sent_at)
            VALUES (?,?,?,?,?,?,?)''', delivery)
        for item in items:
            Move(item, At(holder=sender), At(letter=event)).apply(self.db, event)

    @property
    def entry(self):
        return self.db.execute('SELECT entry_s FROM setting').fetchone()[0]

    def invite(self, actor, invitation, data, request):
        request.update({k: data[k] for k in ('outside', 'space_id', 'ticket') if k in data})
        if not data.get('outside'):
            ref, ticket = data.get('space_id', self.entry), data.get('ticket', False)
            interiors.check_arrival(self.db, ref, actor, data['object_id'], ticket)
            self.arrivals[invitation] = ref, actor, ticket

    def join(self, actor, invitation, data, at):
        destination = self.arrivals.get(invitation)
        result = {}
        if destination:
            call = Call(self.db, actor, 0, False, {}, at, 'join', {}, '')
            result = interiors.enter_invitation(call, self.ledger.event, data['object_id'], *destination)
        require(result == {k: data[k] for k in ('space_id', 'ticket') if k in data}, 'arrival destination')

    def mint(self, call, event):
        # The independent posting replay consumes exactly one creation cost.
        obj = event + 1 if call.action == 'open-interior' else event
        return self.ledger.mint(call.actor, obj)

    def apply(self, action, actor, obj, data, at, fingerprint):
        if action in PUBLICATIONS:
            return self.publish(action, actor, data)
        require(actor in self.ledger.members, 'resident')
        event, roles = self.ledger.event, data.copy()
        if action == 'create-space':
            title, = self.ledger.db.execute('SELECT title FROM spaces WHERE space_id=?', (event,)).fetchone()
            if title:
                roles['title'] = title
        elif action == 'leave-space':
            roles['membership_id'] = spaces.current(self.db, actor, obj)['membership_id']
        request = domains.recover_input(action, roles, fingerprint)
        call = Call(self.db, actor, 0, False, {'entry_s': self.entry}, at, action, request, '')
        if action == 'open-interior':
            outcome = objects.open_interior(call, event, self.mint)
        elif action in ('fix-object', 'unfix-object'):
            outcome = objects.fastening(call, event, self.mint)
        elif action in ('place-reference', 'take-reference'):
            # Historical access to the referenced text cannot be re-asked today.
            outcome = interiors.display(call, event, request['space_id'], check=lambda _: None)
        else:
            outcome = domains.OPERATIONS[action].handler(call, event)
        require(encode(outcome) == encode((obj, data)), 'spatial outcome')
        if action in ('transfer-grant', 'offer-key', 'refuse-object'):
            self.remember()

    def publish(self, action, actor, data):
        # Publication rights survive the originals. Check their signed deltas
        # without copying drafts, audiences or articles into the physical world.
        event = self.ledger.event

        def set_right(subject, resource, role, enabled, *, replace=False):
            key = subject, resource, role
            if key in self.live and (replace or not enabled):
                grant = self.live.pop(key)
                require(grant[0] == actor, 'reader authority')
                self.ended.add((*grant, event))
            if enabled and key not in self.live:
                self.live[key] = actor, resource, subject, role, event, 0

        if action == 'set-inlet':
            for member in data.get('member_ids', ()):
                require((member, event, 'read') not in self.live, 'duplicate reader')
                set_right(member, event, 'read', True)
        elif action == 'withdraw-reader':
            key = data['member_id'], data['room_id'], 'read'
            require(key in self.live, 'missing reader')
            set_right(*key, False)
        elif action == 'article-access':
            set_right(None, data['article_id'], 'guest', data['guest_readable'], replace=True)
        else:
            if action == 'write-draft':
                space, draft = data.get('space_id'), event
                self.drafts[event] = space, actor
                changes = {None: data['guild_access']}
                if space:
                    changes[space] = data['space_access']
            else:
                draft, subject = data['draft_id'], data['subject']
                space, author = self.drafts[draft]
                require(actor == author, 'draft authority')
                if subject == 'space':
                    require(space, 'draft space')
                    subject = space
                elif subject == 'guild':
                    subject = None
                else:
                    require(subject != author and subject in self.ledger.members, 'draft reader')
                changes = {subject: data['permissions']}
            for subject, wanted in changes.items():
                roles = {'read', 'continue', 'cite'}
                require(set(wanted) <= roles, 'draft permissions')
                for role in roles:
                    set_right(subject, draft, role, role in wanted)

    def check(self):
        db = self.ledger.db
        require(physics.acyclic(self.db), 'containment cycle')
        for table in ('custody', 'fastenings', 'key_offers', 'placements', 'spaces', 'stays'):
            sql = f'SELECT * FROM {table} ORDER BY 1,2'
            require(all(a == b for a, b in zip_longest(db.execute(sql), self.db.execute(sql))), table.replace('_', ' '))
        actual = db.execute('SELECT id,destination_s FROM invitations WHERE destination_s IS NOT NULL')
        require(dict(actual) == {i: v[0] for i, v in self.arrivals.items()}, 'destinations')
        grants = 'SELECT issuer_u,resource,subject,permission,granted_event,acquire,revoked_event FROM grants'
        expected = self.ended | {(*grant, None) for grant in self.live.values()} | set(map(tuple, self.db.execute(grants)))
        for row in db.execute(grants):
            require(tuple(row) in expected, 'passages and grant history')
            expected.remove(tuple(row))
        require(not expected, 'missing passages')
