"""Rebuild entry, containment and grant authority in receipt order, not from current holders."""
from . import store
from .audit_checks import require

ACTIONS = ('place-reference', 'take-reference', 'open-interior', 'grant-entry', 'transfer-grant',
           'create-space', 'enter-space', 'leave-space', 'fix-object', 'unfix-object', 'offer-key', 'withdraw-key')


class Interiors:
    def __init__(self, ledger):
        self.ledger = ledger
        self.objects = ledger.objects
        self.entry, self.home, self.guild = ledger.db.execute('SELECT entry_s,home_s,host_u FROM world').fetchone()
        self.departed = set()
        self.residences = set()
        self.display_rights = set()
        self.arrivals = {}
        self.tickets = set()
        self.places = {}
        self.keys = {}
        self.offers = {}  # key -> {(executor, recipient): event}, only during uninterrupted custody
        self.displays = {}
        self.passages = {}
        self.stays = {}
        self.versions = {}
        if self.entry:
            self.places[self.entry] = self.guild, self.entry, '大厅'
            self.versions[self.entry] = 1

    def found(self, ref, obj, data):
        key, origin = data['key_id'], data['via_space_id']
        require(obj == data['object_id'] == ref + 1 and key == obj + 1 and origin == self.entry
                and ref not in self.places and obj not in self.objects and key not in self.objects, 'initial interior')
        self.objects[obj] = self.objects[key] = None, ('space', origin)
        self.ledger.changes[obj] = self.ledger.changes[key] = ref
        self.display_rights.add((ref, ref))
        self.keys[obj] = key
        self.places[ref] = obj, obj, data['title']
        self.versions[ref] = 1
        self.grant(origin, ref)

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
            self.authorize(actor, ref)
        self.arrivals[invitation] = ref
        if 'space_id' in data:
            request['space_id'] = ref

    def grant(self, bearer, ref, acquire=False):
        require((bearer, ref) not in self.passages, 'duplicate grant')
        self.passages[bearer, ref] = acquire

    def arrive(self, actor, ref, at):
        require((actor, ref) not in self.stays, 'duplicate stay')
        self.versions[ref] += 1
        self.stays[actor, ref] = self.ledger.event, at, self.versions[ref]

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
            require(ref == obj == event and data['version'] == 1, 'place creation')
            # The title was signed but is not repeated in a creation receipt.
            title, = self.ledger.db.execute('SELECT title FROM spaces WHERE space_id=?', (ref,)).fetchone()
            request = dict(title=title) if title else {}
            require(data['authority_id'] == actor, 'initial grant authority')
            self.grant(actor, ref)
            self.places[ref] = actor, actor, title
            self.display_rights.add((ref, ref))
            self.versions[ref] = 1
            self.stays[actor, ref] = event, at, 1
        elif action == 'leave-space':
            require(obj == ref, 'departure location')
            self.inside(actor, ref)
            request['version'] = self.versions[ref]
            self.departed.add((ref, actor, *self.stays.pop((actor, ref)), event))
            self.versions[ref] += 1
        elif action in ('place-reference', 'take-reference'):
            self.inside(actor, ref)
            if not any(s == ref and (b == actor or b == self.home or (actor, b) in self.stays or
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
            self.versions[ref] = 1
            self.grant(actor, ref)
        elif action in ('grant-entry', 'transfer-grant'):
            self.authorize(actor, ref)
            require(obj == ref and len(data.keys() & {'shared', 'via_space_id', 'member_id', 'object_id'}) == 1, 'grant target')
            if data.get('shared'):
                require(action == 'transfer-grant', 'shared authority')
                request['shared'] = True
                bearer = ref
            elif 'via_space_id' in data:
                bearer = request['via_space_id'] = data['via_space_id']
                require(action == 'grant-entry' and 'acquire' not in data, 'space passage')
                if not data.get('revoke') and bearer != self.home:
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
            else:
                request.update({k: data[k] for k in ('right', 'revoke') if k in data})
                if data.get('right') == 'display':
                    if data.get('revoke'):
                        self.display_rights.remove((bearer, ref))
                    else:
                        self.display_rights.add((bearer, ref))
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
                if bearer != self.home:
                    self.inside(actor, bearer)
            acquire = self.passages[bearer, ref]
            require(obj == ref and data['acquired'] == acquire, 'entry')
            if acquire:
                self.grant(actor, ref)
                del self.passages[bearer, ref]
            if data.get('acquire_only'):
                require(acquire and 'version' not in data, 'personal acquisition')
                request['acquire_only'] = True
            else:
                if data.get('reside'):
                    self.residences.add((ref, event))
                    request['reside'] = True
                self.arrive(actor, ref, at)
                require(data['version'] == self.versions[ref], 'stay version')
        else:
            self.inside(actor, ref)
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

    def check(self):
        db = self.ledger.db
        require(self.keys == dict(db.execute('SELECT object_id,key_id FROM fastenings')), 'fastenings')
        offers = {(event, key, *pair) for key, choices in self.offers.items() for pair, event in choices.items()}
        require(offers == set(map(tuple, db.execute('SELECT * FROM key_offers'))), 'key offers')
        displays = db.execute('SELECT space_id,reference,seq FROM placements')
        require(self.displays == {(s, r): seq for s, r, seq in displays}, 'displays')
        require(self.arrivals == dict(db.execute('SELECT id,destination_s FROM invitations WHERE destination_s IS NOT NULL')), 'destinations')
        self.places[self.home] = self.guild, self.guild, ''
        self.versions[self.home] = len(self.ledger.members)
        places = db.execute('SELECT space_id,interior_of,authority_id,title,version FROM spaces')
        require({s: (o, k, t, v) for s, o, k, t, v in places} ==
                {s: (*place, self.versions[s]) for s, place in self.places.items()}, 'interiors')
        grants = db.execute('SELECT bearer,space_id,acquire FROM passages')
        require(self.passages == {(b, s): a for b, s, a in grants}, 'passages')
        stays = db.execute('''SELECT member_id,space_id,membership_id,joined_at,joined_version
                              FROM space_members''')
        require(self.stays == {(m, s): (i, t, v) for m, s, i, t, v in stays}, 'stays')
        require(self.departed == set(map(tuple, db.execute('''SELECT space_id,member_id,membership_id,joined_at,
            joined_version,left_event FROM stays WHERE left_event IS NOT NULL'''))), 'closed stays')
        require(self.residences == set(map(tuple, db.execute('''SELECT space_id,membership_id FROM stays
            WHERE residential AND space_id<>?''', (self.home,)))), 'residences')
        require(self.display_rights == set(map(tuple, db.execute("SELECT subject,resource FROM live_grants WHERE permission='display'"))), 'display rights')
        check_grants(db, self.home)


def check_grants(db, home):
    """Independently derive even spent and superseded rights from their receipts."""
    import json
    from .codes import ACTIONS

    current, ended, sources = {}, set(), {}
    for event, actor, code, raw in db.execute('''SELECT id,actor,action,result FROM events
            WHERE action IN (31,42,89,93,94,130,131,132,145,152,153) ORDER BY sequence'''):
        action, data = ACTIONS[code], json.loads(raw)

        def assign(resource, subject, permission, issuer=actor, acquire=False):
            key = resource, subject, 'display' if permission == 'display' else 'use'
            previous = current.pop(key, None)
            if previous:
                ended.add((*previous, event))
            if permission not in ('none', 'revoke'):
                current[key] = issuer, resource, subject, permission, event, acquire

        space = data.get('space_id')
        if code in (42, 130, 145):
            assign(event, data.get('via_space_id', actor), 'enter')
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
                key = space, subject, 'display' if right == 'display' else 'use'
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
            assign(event, space, data['space_access'])
            if data['guild_readable']:
                assign(event, home, 'continue')
        else:
            draft = data['draft_id']
            space, author = sources[draft]
            require(actor == author, 'draft authority')
            if 'space_access' in data:
                assign(draft, space, data['space_access'])
            elif 'member_id' in data:
                assign(draft, data['member_id'], data['permission'])
            elif data['guild_readable']:
                assign(draft, home, 'continue')
            else:
                for resource, subject, _ in list(current):
                    if resource == draft and subject != space:
                        assign(draft, subject, 'revoke')
    expected = ended | {(*grant, None) for grant in current.values()}
    actual = list(map(tuple, db.execute('''SELECT issuer_u,resource,subject,permission,granted_event,acquire,
                                         revoked_event FROM grants''')))
    require(len(expected) == len(actual) and expected == set(actual), 'grant history')
