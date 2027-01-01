"""Rebuild entry, containment and grant authority in receipt order, not from current holders."""
from . import store
from .audit_checks import require

PUBLICATIONS = ('set-inlet', 'withdraw-reader', 'article-access', 'write-draft', 'draft-access')
ACTIONS = PUBLICATIONS + ('place-reference', 'take-reference', 'open-interior', 'grant-entry', 'transfer-grant',
                          'create-space', 'enter-space', 'leave-space', 'fix-object', 'unfix-object', 'offer-key', 'withdraw-key')


class Interiors:
    def __init__(self, ledger):
        self.ledger = ledger
        self.objects = ledger.objects
        self.guild = ledger.host
        self.departed = set()
        self.residences = set()
        # Index by permission: looking up a door must not scan unrelated draft readers.
        self.live = {p: {} for p in ('enter', 'display', 'invite', 'read', 'continue', 'cite', 'guest')}
        self.ended, self.drafts = set(), {}
        self.arrivals = {}
        self.tickets = set()
        self.places = {}
        self.keys = {}
        self.offers = {}  # key -> {(executor, recipient): event}, only during uninterrupted custody
        self.displays = {}
        self.stays = {}
        self.shared = {}
        self.decisions = {}

    @property
    def entry(self):
        return min((s for b, s in self.live['invite'] if b == s and self.places[s][0] == self.guild), default=None)

    def inside(self, actor, ref):
        require((actor, ref) in self.stays, 'space participation')

    def authorize(self, actor, ref):
        _, key, _ = self.places[ref]
        if key == ref:
            self.inside(actor, ref)
        else:
            require(key == actor or self.objects.get(key) == (actor, None), 'grant authority')

    def bears(self, actor, bearer):
        return bearer == actor or (actor, bearer) in self.stays or self.objects.get(bearer) == (actor, None)

    def require_right(self, actor, ref, permission):
        if not any(s == ref and self.bears(actor, b) for b, s in self.live[permission]):
            self.authorize(actor, ref)

    def issue(self, bearer, ref, permission, acquire=False, issuer=None):
        live = self.live[permission]
        require((bearer, ref) not in live, 'duplicate grant')
        live[bearer, ref] = issuer or self.ledger.actor, ref, bearer, permission, self.ledger.event, acquire

    def consume(self, bearer, ref, permission):
        grant = self.live[permission].pop((bearer, ref))
        self.ended.add((*grant, self.ledger.event))
        return grant[0]

    def publish(self, action, actor, data):
        event = self.ledger.event
        if action == 'set-inlet':
            for member in data.get('member_ids', ()):
                self.issue(member, event, 'read')
        elif action == 'withdraw-reader':
            require(self.consume(data['member_id'], data['room_id'], 'read') == actor, 'inlet grant authority')
        elif action == 'article-access':
            key = None, data['article_id'], 'guest'
            if key[:2] in self.live['guest']:
                self.consume(*key)
            if data['guest_readable']:
                self.issue(*key)
        elif action == 'write-draft':
            space = data.get('space_id')
            self.drafts[event] = space, actor
            if space:
                self.permissions(space, event, data['space_access'])
            self.permissions(None, event, data['guild_access'])
        else:
            draft, subject = data['draft_id'], data['subject']
            space, author = self.drafts[draft]
            require(actor == author, 'draft authority')
            if subject == 'space':
                require(space is not None, 'draft space')
                subject = space
            elif subject == 'guild':
                subject = None
            else:
                require(subject != author and subject in self.ledger.members, 'draft reader')
            self.permissions(subject, draft, data['permissions'])

    def permissions(self, subject, draft, wanted):
        roles = {'read', 'continue', 'cite'}
        require(set(wanted) <= roles, 'draft permissions')
        for role in roles:
            if ((subject, draft) in self.live[role]) != (role in wanted):
                (self.issue if role in wanted else self.consume)(subject, draft, role)

    def arrival(self, issuer, obj, ref, ticket):
        grant = self.live['enter'].get((obj, ref))
        if ticket:
            require(grant and not grant[-1], 'reusable ticket')
        elif not grant or not grant[-1]:
            self.require_right(issuer, ref, 'invite')
        return grant and grant[-1]

    def invite(self, actor, invitation, data, request):
        if data.get('outside'):
            request['outside'] = True
            return
        ref = data.get('space_id') or self.entry
        self.arrival(actor, data['object_id'], ref, data.get('ticket'))
        if data.get('ticket'):
            request['ticket'] = True
            self.tickets.add(invitation)
        self.arrivals[invitation] = ref
        if 'space_id' in data:
            request['space_id'] = ref

    def arrive(self, actor, ref, at):
        require((actor, ref) not in self.stays, 'duplicate stay')
        self.stays[actor, ref] = self.ledger.event, at

    def join(self, actor, invitation, data, at):
        ref = self.arrivals.get(invitation)
        require(data.get('space_id') == ref, 'arrival destination')
        ticket = invitation in self.tickets
        require(data.get('ticket', False) == ticket, 'arrival mode')
        if not ref:
            return
        issuer, obj = self.ledger.issuers[invitation], data['object_id']
        redeem = self.arrival(issuer, obj, ref, ticket)
        if not ticket:
            self.residences.add((ref, self.ledger.event))
            if redeem:
                issuer = self.consume(obj, ref, 'enter')
            self.issue(actor, ref, 'enter', issuer=issuer)
        self.arrive(actor, ref, at)

    def offer(self, action, actor, obj, data):
        key, ref = data['key_id'], data['release_id']
        require(self.keys[obj] == key and self.objects[key] == (actor, None) and data['object_id'] == obj,
                'offered key custody')
        if action == 'withdraw-key':
            choices = self.offers[key]
            pair = next((pair for pair, event in choices.items() if event == ref), None)
            require(pair is not None, 'withdraw live key offer')
            del choices[pair]
            return dict(release_id=ref)
        pair = data['peer_id'], data['recipient_id']
        choices = self.offers.setdefault(key, {})
        require(actor != pair[0] and set(pair) <= self.ledger.members and pair not in choices
                and ref == self.ledger.event, 'key offer')
        choices[pair] = ref
        return dict(key_id=key, object_id=obj, peer_id=pair[0], recipient_id=pair[1])

    def release(self, actor, obj, key, data, request):
        holder = actor
        recipient = data.get('recipient_id')
        if recipient is not None:
            require(recipient in self.ledger.members and 'take' not in data, 'direct delivery')
            request['recipient_id'] = recipient
            if 'release_id' in data:
                holder = data['issuer']
                request['release_id'] = data['release_id']
                require(holder != actor and self.offers.get(key, {}).get((actor, recipient)) == data['release_id'],
                        'exact key offer')
            else:
                require(actor != recipient, 'recipient')
            self.ledger.relocate(obj, recipient, None)
        elif data.get('take'):
            request['take'] = True
            self.ledger.relocate(obj, actor, None)
        if 'release_id' not in request:
            require('issuer' not in data and 'release_id' not in data, 'unexpected key offer')
        require(self.objects[key] == (holder, None), 'key custody')
        self.ledger.relocate(key, None, ('attached', obj))

    def apply(self, action, actor, obj, data, at, fingerprint):
        event = self.ledger.event
        if action in PUBLICATIONS:
            return self.publish(action, actor, data)
        require(actor in self.ledger.members, 'resident')
        request = {k: data[k] for k in ('space_id', 'member_id', 'object_id', 'title', 'acquire') if k in data}
        ref = data.get('space_id')
        if action == 'fix-object' and ref is None:
            ref = self.entry
        if action in ('offer-key', 'withdraw-key'):
            request = self.offer(action, actor, obj, data)
            require(store.request_digest(request) == fingerprint, 'key request')
            return
        if action == 'create-space':
            require(ref == obj == event == data['membership_id'], 'place creation')
            # The title was signed but is not repeated in a creation receipt.
            title, = self.ledger.db.execute('SELECT title FROM spaces WHERE space_id=?', (ref,)).fetchone()
            request = dict(title=title) if title else {}
            require(data['authority_id'] == actor, 'initial grant authority')
            self.issue(actor, ref, 'enter')
            self.places[ref] = actor, actor, title
            self.issue(ref, ref, 'display')
            self.arrive(actor, ref, at)
        elif action == 'leave-space':
            require(obj == ref, 'departure location')
            self.inside(actor, ref)
            request['membership_id'] = self.stays[actor, ref][0]
            self.departed.add((ref, actor, *self.stays.pop((actor, ref)), event))
        elif action in ('place-reference', 'take-reference'):
            self.inside(actor, ref)
            self.require_right(actor, ref, 'display')
            request['reference'] = data['reference']
            key = ref, data['reference']
            require(obj == ref, 'display location')
            if action == 'place-reference':
                require(key not in self.displays, 'duplicate display')
                self.displays[key] = event
            else:
                del self.displays[key]
        elif action == 'open-interior':
            key = data['authority_id']
            require(request.pop('space_id') == event and obj == data['object_id'] and self.objects[obj] == (actor, None)
                    and data['cost_g'] == store.CREATE_G and key == event + 1, 'open interior')
            self.ledger.mint(actor, key)
            self.places[ref] = obj, key, data.get('title', '')
            self.issue(ref, ref, 'display')
            self.issue(actor, ref, 'enter')
        elif action in ('grant-entry', 'transfer-grant'):
            self.authorize(actor, ref)
            if 'shared_since' in data:
                exterior, prior, title = self.places[ref]
                request['shared_since'] = data['shared_since']
                require(action == 'transfer-grant' and prior == obj == ref and self.shared[ref] == data['shared_since'],
                        'current shared mandate')
                nominee = data.get('member_id')
                require(nominee is None or nominee in self.ledger.members, 'nominee')
                self.decisions[ref, self.stays[actor, ref][0]] = event, nominee
                def agrees(stay):
                    signed, choice = self.decisions.get((ref, stay), (0, None))
                    return signed > self.shared[ref] and choice == nominee
                moved = nominee is not None and all(agrees(i) for (_, s), (i, _) in self.stays.items() if s == ref)
                require(data['transferred'] == moved and store.request_digest(request) == fingerprint, 'shared consent')
                if moved:
                    self.places[ref] = exterior, nominee, title
                return
            require(obj == ref and len(data.keys() & {'shared', 'via_space_id', 'member_id', 'object_id'}) == 1, 'grant target')
            if data.get('shared'):
                require(action == 'transfer-grant', 'shared authority')
                request['shared'] = True
                bearer = ref
            elif 'via_space_id' in data:
                bearer = request['via_space_id'] = data['via_space_id']
                require(action == 'grant-entry' and 'acquire' not in data, 'space passage')
                if not data.get('revoke'):
                    self.inside(actor, bearer)
            elif 'member_id' in data:
                bearer = data['member_id']
                require(bearer in self.ledger.members and 'acquire' not in data, 'personal passage')
            else:
                bearer = data['object_id']
                if not data.get('revoke'):
                    require(self.objects[bearer] == (actor, None), 'grant custody')
            if action == 'transfer-grant':
                exterior, prior, title = self.places[ref]
                require(prior not in (ref, bearer) and 'acquire' not in data, 'exclusive authority')
                self.places[ref] = exterior, bearer, title
                if bearer == ref:
                    self.shared[ref] = event
            else:
                request.update({k: data[k] for k in ('right', 'revoke') if k in data})
                key = bearer, ref, data.get('right', 'enter')
                if data.get('revoke'):
                    self.consume(*key)
                else:
                    self.issue(*key, data.get('acquire', False))
        elif action == 'enter-space':
            bearer = data.get('object_id', actor)
            if 'object_id' in data:
                require(self.objects[bearer] == (actor, None), 'entry custody')
            elif 'via_space_id' in data:
                bearer = data['via_space_id']
                self.inside(actor, bearer)
            if not data.get('acquire_only') and (actor, ref) in self.stays:
                stay = self.stays[actor, ref][0]
                require(data['membership_id'] == stay and not data['acquired'] and obj == ref, 'same stay')
                if data.get('reside'):
                    require((bearer, ref) in self.live['enter'], 'residential passage')
                    request['reside'] = True
                    require((ref, stay) not in self.residences, 'new residence')
                    self.residences.add((ref, stay))
                else:
                    self.residences.remove((ref, stay))
                require(store.request_digest(request) == fingerprint, 'mode change')
                return
            acquire = self.live['enter'][bearer, ref][-1]
            require(obj == ref and data['acquired'] == acquire, 'entry')
            if acquire:
                issuer = self.consume(bearer, ref, 'enter')
                self.issue(actor, ref, 'enter', issuer=issuer)
            if data.get('acquire_only'):
                require(acquire and 'membership_id' not in data, 'personal acquisition')
                request['acquire_only'] = True
            else:
                if data.get('reside'):
                    self.residences.add((ref, event))
                    request['reside'] = True
                self.arrive(actor, ref, at)
                require(data['membership_id'] == event, 'arrival')
        else:
            if action == 'fix-object':
                self.inside(actor, ref)
            elif 'space_id' not in data:
                kind, ref = self.objects[obj][1]
                require(kind == 'space', 'remote release location')
            placing = data.get('place', False)
            if placing:
                require(action == 'fix-object', 'atomic fixing')
                request['place'] = True
            location = (actor, None) if placing else (None, ('space', ref))
            require(self.objects[obj] == location and data['object_id'] == obj, 'fixed location')
            key = data['key_id']
            if obj not in self.keys:
                require(action == 'fix-object' and key == event and data['cost_g'] == store.CREATE_G, 'first fixing')
                self.ledger.mint(actor)
                self.keys[obj] = key
            else:
                require(key == self.keys[obj] and data['cost_g'] == 0, 'same key')
                if action == 'unfix-object':
                    self.release(actor, obj, key, data, request)
                else:
                    require(self.objects[key] == (None, ('attached', obj)), 'key custody')
                    self.ledger.relocate(key, actor, None)
            if placing:
                self.ledger.relocate(obj, None, ('space', ref))
        require(store.request_digest(request) == fingerprint, 'interior request')

    def parents(self):
        for (member, space), (stay, _) in self.stays.items():
            if (space, stay) in self.residences:
                yield member, space
        for space, (container, _, _) in self.places.items():
            yield space, container
        for obj, (holder, location) in self.objects.items():
            if holder:
                yield obj, holder
            elif isinstance(location, tuple) and location[0] in ('space', 'attached'):
                yield obj, location[1]

    def contains(self, obj, resident):
        parents = {}
        for child, parent in self.parents():
            parents.setdefault(child, []).append(parent)
        seen, todo = set(), [resident]
        while todo:
            node = todo.pop()
            if node == obj:
                return True
            if node not in seen:
                seen.add(node)
                todo.extend(parents.get(node, ()))
        return False

    def check(self):
        db = self.ledger.db
        from graphlib import CycleError, TopologicalSorter
        graph = TopologicalSorter()
        for child, parent in self.parents():
            graph.add(child, parent)
        try:
            graph.prepare()
        except CycleError:
            require(False, 'containment cycle')
        require(self.keys == dict(db.execute('SELECT object_id,key_id FROM fastenings')), 'fastenings')
        offers = {(event, key, *pair) for key, choices in self.offers.items() for pair, event in choices.items()}
        require(offers == set(map(tuple, db.execute('SELECT * FROM key_offers'))), 'key offers')
        displays = db.execute('SELECT space_id,reference,seq FROM placements')
        require(self.displays == {(s, r): seq for s, r, seq in displays}, 'displays')
        require(self.arrivals == dict(db.execute('SELECT id,destination_s FROM invitations WHERE destination_s IS NOT NULL')), 'destinations')
        places = db.execute('SELECT space_id,interior_of,authority_id,title FROM spaces')
        require({s: (o, k, t) for s, o, k, t in places} == self.places, 'interiors')
        stays = db.execute('SELECT member_id,space_id,membership_id,joined_at FROM space_members')
        require(self.stays == {(m, s): (i, t) for m, s, i, t in stays}, 'stays')
        require(self.departed == set(map(tuple, db.execute('''SELECT space_id,member_id,membership_id,joined_at,
            left_event FROM stays WHERE left_event IS NOT NULL'''))), 'closed stays')
        require(self.residences == set(map(tuple, db.execute('''SELECT space_id,membership_id FROM stays
            WHERE residential'''))), 'residences')
        expected = self.ended | {(*grant, None) for live in self.live.values() for grant in live.values()}
        actual = list(map(tuple, db.execute('''SELECT issuer_u,resource,subject,permission,granted_event,acquire,
                                               revoked_event FROM grants''')))
        require(len(expected) == len(actual) and expected == set(actual), 'passages and grant history')
