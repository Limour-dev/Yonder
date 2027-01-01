"""Rebuild entry, containment and grant authority in receipt order, not from current holders."""
from . import store
from .audit_checks import require

ACTIONS = ('place-reference', 'take-reference', 'open-interior', 'grant-entry', 'transfer-grant',
           'create-space', 'enter-space', 'leave-space', 'fix-object', 'unfix-object', 'offer-key', 'withdraw-key')


class Interiors:
    def __init__(self, ledger):
        self.ledger = ledger
        self.objects = ledger.objects
        self.guild = ledger.host
        self.departed = set()
        self.residences = set()
        self.display_rights = set()
        self.inviters = set()
        self.arrivals = {}
        self.tickets = set()
        self.places = {}
        self.keys = {}
        self.offers = {}  # key -> {(executor, recipient): event}, only during uninterrupted custody
        self.displays = {}
        self.passages = {}
        self.stays = {}
        self.shared = {}
        self.decisions = {}

    @property
    def entry(self):
        return min((s for b, s in self.inviters if b == s and self.places[s][0] == self.guild), default=None)

    def inside(self, actor, ref):
        require((actor, ref) in self.stays, 'space participation')

    def authorize(self, actor, ref):
        _, key, _ = self.places[ref]
        if key == ref:
            self.inside(actor, ref)
        elif key != actor:
            require(self.objects[key] == (actor, None), 'grant authority')

    def invite(self, actor, invitation, data, request):
        if data.get('outside'):
            request['outside'] = True
            return
        ref = data.get('space_id', self.entry)
        passage = self.passages.get((data['object_id'], ref))
        if data.get('ticket'):
            require(passage is False, 'reusable ticket')
            request['ticket'] = True
            self.tickets.add(invitation)
        elif not passage:
            if not any(s == ref and (b == actor or (actor, b) in self.stays or
                                     self.objects.get(b) == (actor, None)) for b, s in self.inviters):
                self.authorize(actor, ref)
        self.arrivals[invitation] = ref
        if 'space_id' in data:
            request['space_id'] = ref

    def grant(self, bearer, ref, acquire=False):
        require((bearer, ref) not in self.passages, 'duplicate grant')
        self.passages[bearer, ref] = acquire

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
        if ticket:
            require(self.passages.get((data['object_id'], ref)) is False, 'ticket entry')
        else:
            self.residences.add((ref, self.ledger.event))
            self.grant(actor, ref)
            if self.passages.get((data['object_id'], ref)):
                del self.passages[data['object_id'], ref]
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
        require(actor in self.ledger.members, 'resident')
        ref = data.get('space_id', self.entry)
        request = {k: data[k] for k in ('space_id', 'member_id', 'object_id', 'title', 'acquire') if k in data}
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
            self.grant(actor, ref)
            self.places[ref] = actor, actor, title
            self.display_rights.add((ref, ref))
            self.arrive(actor, ref, at)
        elif action == 'leave-space':
            require(obj == ref, 'departure location')
            self.inside(actor, ref)
            request['membership_id'] = self.stays[actor, ref][0]
            self.departed.add((ref, actor, *self.stays.pop((actor, ref)), event))
        elif action in ('place-reference', 'take-reference'):
            self.inside(actor, ref)
            if not any(s == ref and (b == actor or (actor, b) in self.stays or
                       self.objects.get(b) == (actor, None)) for b, s in self.display_rights):
                self.authorize(actor, ref)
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
            self.display_rights.add((ref, ref))
            self.grant(actor, ref)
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
                if data.get('right') in ('invite', 'display'):
                    grants = self.inviters if data['right'] == 'invite' else self.display_rights
                    if data.get('revoke'):
                        grants.remove((bearer, ref))
                    else:
                        grants.add((bearer, ref))
                elif data.get('revoke'):
                    del self.passages[bearer, ref]
                else:
                    self.grant(bearer, ref, data.get('acquire', False))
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
                    require((bearer, ref) in self.passages, 'residential passage')
                    request['reside'] = True
                    require((ref, stay) not in self.residences, 'new residence')
                    self.residences.add((ref, stay))
                else:
                    self.residences.remove((ref, stay))
                require(store.request_digest(request) == fingerprint, 'mode change')
                return
            acquire = self.passages[bearer, ref]
            require(obj == ref and data['acquired'] == acquire, 'entry')
            if acquire:
                self.grant(actor, ref)
                del self.passages[bearer, ref]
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
        grants = db.execute('SELECT bearer,space_id,acquire FROM passages')
        require(self.passages == {(b, s): a for b, s, a in grants}, 'passages')
        stays = db.execute('SELECT member_id,space_id,membership_id,joined_at FROM space_members')
        require(self.stays == {(m, s): (i, t) for m, s, i, t in stays}, 'stays')
        require(self.departed == set(map(tuple, db.execute('''SELECT space_id,member_id,membership_id,joined_at,
            left_event FROM stays WHERE left_event IS NOT NULL'''))), 'closed stays')
        require(self.residences == set(map(tuple, db.execute('''SELECT space_id,membership_id FROM stays
            WHERE residential'''))), 'residences')
        require(self.display_rights == set(map(tuple, db.execute("SELECT subject,resource FROM live_grants WHERE permission='display'"))), 'display rights')
        check_grants(db)


def check_grants(db):
    """Independently derive even spent and superseded rights from their receipts."""
    import json
    from .codes import ACTIONS

    current, ended, sources = {}, set(), {}
    for event, actor, code, raw in db.execute('''SELECT id,actor,action,result FROM events
            WHERE action IN (31,42,89,93,94,130,131,132,152,153) ORDER BY sequence'''):
        action, data = ACTIONS[code], json.loads(raw)

        def assign(resource, subject, permission, issuer=actor, acquire=False):
            key = resource, subject, permission if permission in ('display', 'invite') else 'use'
            previous = current.pop(key, None)
            if previous:
                ended.add((*previous, event))
            if permission not in ('none', 'revoke'):
                current[key] = issuer, resource, subject, permission, event, acquire

        def draft_rights(draft, subject, permissions):
            require(set(permissions) <= {'read', 'continue', 'cite'}, 'draft permissions')
            for permission in ('read', 'continue', 'cite'):
                key = draft, subject, permission
                if key in current and permission not in permissions:
                    ended.add((*current.pop(key), event))
                if key not in current and permission in permissions:
                    current[key] = actor, draft, subject, permission, event, False

        space = data.get('space_id')
        if code in (42, 130):
            assign(event, actor, 'enter')
            assign(event, event, 'display')
        elif action == 'set-inlet':
            for u in data.get('member_ids', ()):
                assign(event, u, 'read')
        elif action == 'withdraw-reader':
            stream, u = data['room_id'], data['member_id']
            require(current.get((stream, u, 'use'), (None,))[0] == actor, 'inlet grant authority')
            assign(stream, u, 'revoke')
        elif action == 'grant-entry':
            subject = next(data[k] for k in ('object_id', 'member_id', 'via_space_id') if k in data)
            right = data.get('right', 'enter')
            if data.get('revoke'):
                key = space, subject, right if right in ('display', 'invite') else 'use'
                ended.add((*current.pop(key), event))
            else:
                assign(space, subject, right, acquire=data.get('acquire', False))
        elif action in ('join', 'enter-space'):
            if not space or data.get('ticket') or not data.get('acquired', action == 'join'):
                continue
            obj = data['object_id']
            grant = current.get((space, obj, 'use'))
            if grant and grant[-1]:
                issuer = grant[0]
                assign(space, obj, 'revoke')
            else:
                issuer, = db.execute('SELECT issuer FROM invitations WHERE accepted_event=?', (event,)).fetchone()
            assign(space, actor, 'enter', issuer)
        elif action == 'article-access':
            assign(data['article_id'], None, 'guest' if data['guest_readable'] else 'none')
        elif action == 'write-draft':
            sources[event] = space, actor
            if space:
                draft_rights(event, space, data['space_access'])
            draft_rights(event, None, data['guild_access'])
        else:
            draft = data['draft_id']
            space, author = sources[draft]
            require(actor == author, 'draft authority')
            subject = data['subject']
            if subject == 'space':
                require(space is not None, 'draft space')
                subject = space
            elif subject == 'guild':
                subject = None
            else:
                require(subject != author and db.execute('SELECT 1 FROM members WHERE id=?', (subject,)).fetchone(), 'draft reader')
            draft_rights(draft, subject, data['permissions'])
    expected = ended | {(*grant, None) for grant in current.values()}
    actual = list(map(tuple, db.execute('''SELECT issuer_u,resource,subject,permission,granted_event,acquire,
                                         revoked_event FROM grants''')))
    require(len(expected) == len(actual) and expected == set(actual), 'grant history')
