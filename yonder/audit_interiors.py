"""Rebuild entry, containment and grant authority in receipt order, not from current holders."""
from . import store
from .audit_checks import require

ACTIONS = ('place-reference', 'take-reference', 'open-interior', 'grant-entry', 'transfer-grant',
           'enter-space', 'leave-space', 'fix-object', 'unfix-object')


class Interiors:
    def __init__(self, ledger, root):
        self.ledger = ledger
        self.objects = ledger.objects
        self.arrivals = {root: store.HALL}
        self.tickets = set()
        self.places = {store.HALL: (None, store.HALL, '大厅')}
        self.keys = {}
        self.displays = {}
        self.passages = {}
        self.stays = {}
        self.versions = {store.HALL: 1}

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
        ref = data.get('space_id', store.HALL)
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
            self.grant(actor, ref)
            if self.passages.get((data['object_id'], ref)):
                del self.passages[data['object_id'], ref]
        self.arrive(actor, ref, at)

    def apply(self, action, actor, obj, data, at, fingerprint):
        event = self.ledger.event
        require(actor in self.ledger.members, 'resident')
        ref = data.get('space_id', store.HALL)
        request = {k: data[k] for k in ('space_id', 'member_id', 'object_id', 'title', 'seal_id', 'acquire') if k in data}
        if action == 'leave-space':
            if ref not in self.places:
                return  # A discussion group, not a physical interior.
            self.inside(actor, ref)
            request['version'] = self.versions[ref]
            del self.stays[actor, ref]
            self.versions[ref] += 1
        elif action in ('place-reference', 'take-reference'):
            self.inside(actor, ref)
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
            self.ledger.mint(actor, self.ledger.payer(actor, data), key)
            self.places[ref] = obj, key, data.get('title', '')
            self.versions[ref] = 1
            self.grant(actor, ref)
        elif action in ('grant-entry', 'transfer-grant'):
            self.authorize(actor, ref)
            require(obj == ref and len(data.keys() & {'shared', 'member_id', 'object_id'}) == 1, 'grant target')
            if data.get('shared'):
                require(action == 'transfer-grant', 'shared authority')
                request['shared'] = True
                bearer = ref
            elif 'member_id' in data:
                bearer = data['member_id']
                require(bearer in self.ledger.members and 'acquire' not in data, 'personal passage')
            else:
                bearer = data['object_id']
                require(self.objects[bearer] == (actor, None), 'grant custody')
            if action == 'transfer-grant':
                exterior, prior, title = self.places[ref]
                require(prior not in (ref, bearer) and 'acquire' not in data, 'exclusive authority')
                self.places[ref] = exterior, bearer, title
            else:
                self.grant(bearer, ref, data.get('acquire', False))
        elif action == 'enter-space':
            bearer = data.get('object_id', actor)
            if 'object_id' in data:
                require(self.objects[bearer] == (actor, None), 'entry custody')
            acquire = self.passages[bearer, ref]
            require(obj == ref and data['acquired'] == acquire, 'entry')
            if acquire:
                self.grant(actor, ref)
                del self.passages[bearer, ref]
            if data.get('acquire_only'):
                require(acquire and 'version' not in data, 'personal acquisition')
                request['acquire_only'] = True
            else:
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
                self.ledger.mint(actor, self.ledger.payer(actor, data))
                self.keys[obj] = key
            else:
                require(key == self.keys[obj] and data['cost_g'] == 0, 'same key')
                held, attached = (actor, None), (None, ('attached', obj))
                before, after = (attached, held) if action == 'fix-object' else (held, attached)
                require(self.objects[key] == before, 'key custody')
                self.objects[key] = after
            if placing:
                self.objects[obj] = None, ('space', ref)
            if data.get('take'):
                require(action == 'unfix-object', 'atomic release')
                request['take'] = True
                self.objects[obj] = actor, None
        require(store.request_digest(request) == fingerprint, 'interior request')

    def check(self):
        db = self.ledger.db
        require(self.keys == dict(db.execute('SELECT object_id,key_id FROM fastenings')), 'fastenings')
        displays = db.execute('SELECT space_id,reference,seq FROM displays')
        require(self.displays == {(s, r): seq for s, r, seq in displays}, 'displays')
        require(self.arrivals == dict(db.execute('SELECT invitation,space_id FROM arrivals')), 'destinations')
        places = db.execute('''SELECT space_id,object_id,authority_id,title,version,maintainer_id
                               FROM interiors JOIN spaces USING(space_id)''')
        require({s: (o, k, t, v, m) for s, o, k, t, v, m in places} ==
                {s: (*place, self.versions[s], None) for s, place in self.places.items()}, 'interiors')
        grants = db.execute('SELECT bearer,space_id,acquire FROM passages')
        require(self.passages == {(b, s): a for b, s, a in grants}, 'passages')
        stays = db.execute('''SELECT member_id,space_id,membership_id,joined_at,joined_version
                              FROM space_members JOIN interiors USING(space_id)''')
        require(self.stays == {(m, s): (i, t, v) for m, s, i, t, v in stays}, 'stays')
