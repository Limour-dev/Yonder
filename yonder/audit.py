"""Read-only reconciliation of the current trial ledger, not a repair tool."""

from collections import Counter
from dataclasses import dataclass
import json

from . import audit_interiors, income, originals, store
from .audit_promises import PromiseReplay
from .audit_checks import AuditError, require
from . import codes
from .common import DAY_MS, encode
from .outages import validate


# Financial events, including those that can have zero postings. Don't load
# unrelated receipts (e.g. messages or memory writes) into the auditor.
PROMISES = ('back-promise', 'confirm-delivery', 'expire-promise', 'make-promise', 'withdraw-promise', 'fulfil-promise')
ACCUSATIONS = ('accuse', 'support', 'clear-accusations')
ACTIONS = audit_interiors.ACTIONS + PROMISES + ACCUSATIONS + (
    'create-subject', 'join', 'claim-ubi', 'invite', 'revoke-invite', 'introduce', 'meet',
    'decline-invite', 'create-object', 'deposit-g', 'give-object', 'take-object', 'refuse-object', 'place-object', 'together',
    'make-eternal',
)


@dataclass
class Entitlement:
    last: int
    daily: int
    cap: int
    units: int = 0

    def advance(self, at):
        require(at >= self.last, 'income clock')
        self.units = min(DAY_MS * self.cap, self.units + (at - self.last) * self.daily)
        self.last = at

    def claim(self, at, amount):
        self.advance(at)
        self.units -= DAY_MS * amount
        require(self.units >= 0, 'unearned basic income')

    def check(self, at, owned, status):
        self.advance(at)
        whole, fraction = divmod(self.units, DAY_MS)
        require(status['pending_g'] == whole and status['pending_remainder'] == fraction
                and status['total_whole_g'] == owned + whole and status['owned_g'] == owned,
                'basic income projection')


class AccusationRound:
    def __init__(self, first):
        self.first = self.last = first
        self.net = 0
        self.positive = {}
        self.negative = {}

    def position(self, actor):
        return self.positive.get(actor, 0) + self.negative.get(actor, 0)

    def apply(self, actor, delta):
        self.net += delta
        position = self.positive.pop(actor, 0) + self.negative.pop(actor, 0) + delta
        if position:
            side = self.positive if position > 0 else self.negative
            side[actor] = position
        if self.net <= 0:
            return 'net_g'
        if len(self.negative) > len(self.positive):
            return 'people'

    def cost(self):
        match len(self.positive) - len(self.negative):
            case 0 | 1:
                return self.net // 2 + self.net % 2
            case 2:
                return self.net
            case _:
                return self.net * 2


class Replay:
    """Consume raw postings in seq order, in lockstep with independent receipt expectations."""

    def __init__(self, db):
        self.db = db
        self.rows = db.execute('SELECT * FROM transfers ORDER BY seq')
        self.seq = 0
        self.host, = db.execute('SELECT host_u FROM world').fetchone()
        self.objects, self.issuers, self.deposits = {}, {}, {}
        self.changes = {}
        self.interiors = audit_interiors.Interiors(self)
        self.contacts = {}
        self.members = set()
        self.balances = Counter()
        self.issued = 0
        validate(db)
        self.created_at, self.opened_at = db.execute('SELECT created_at,opened_at FROM world').fetchone()
        self.as_of = self.created_at
        self.income_policy = tuple(db.execute('SELECT daily_g,unclaimed_cap_g FROM world').fetchone())
        self.entitlements = {}
        self.claims = {}
        self.promises = PromiseReplay(self)
        self.rounds = {}
        self.last_contribution = 0
        self.eternal = set()

    def relocate(self, obj, holder, location):
        # An offer is a decision of the current bearer, never a property of the key.
        self.interiors.offers.pop(obj, None)
        self.objects[obj] = holder, location
        self.changes[obj] = self.event

    def payer(self, actor, data):
        require(actor in self.members, 'spending membership')
        if 'source_id' not in data:
            return actor
        source = data['source_id']
        require(self.objects[source] == (actor, None), 'source custody')
        return source

    def endpoint(self, ref):
        if ref in (store.TIME, store.USED):
            return ref, None
        if ref in self.members:
            return 'U', ref
        if ref in self.objects:
            return 'O', ref
        require(ref in self.promises.sources, 'unknown endpoint')
        return 'V', ref

    def move(self, kind, ref, src, dst, amount):
        limit = store.transfer_limit(kind)
        require(type(amount) is int and 0 < amount <= limit, 'invalid receipt amount')
        row = next(self.rows, None)
        require(row is not None, 'missing transfer', self.seq + 1)
        seq = row['seq']
        require(seq == self.seq + 1 and self.actor == row['actor_u'], 'posting identity', seq)
        require((row['source_kind'], row['source']) == self.endpoint(src) and
                (row['destination_kind'], row['destination']) == self.endpoint(dst), 'invalid endpoint', seq)
        require(src == store.TIME or self.balances[src] >= amount, 'overdraft', seq)
        require((row['event_id'], codes.TRANSFER[row['kind']], row['reference'], row['amount_g']) ==
                (self.event, kind, ref, amount), 'receipt mismatch', seq)
        self.seq = seq
        self.balances[src] -= amount
        self.balances[dst] += amount
        if src == store.TIME:
            self.issued += amount

    def receipts(self):
        # In this schema successful writes append events under one writer lock.
        # Custody changes need append order even for clock ties and zero postings.
        sql = f'''SELECT e.id,e.action,e.actor,e.object_id,e.created_at,e.result,r.request_hash,r.action
                  FROM events e LEFT JOIN receipts r ON r.id=e.receipt_id
                  WHERE e.action IN ({','.join('?' for _ in ACTIONS)}) OR
                      (e.action={codes.ACTION['send']} AND e.id IN (SELECT message_id FROM deliveries WHERE header IS NOT NULL))
                  ORDER BY e.sequence'''
        params = tuple(codes.ACTION[name] for name in ACTIONS)
        for event, code, actor, obj, at, receipt, fingerprint, operation in self.db.execute(sql, params):
            action = codes.ACTIONS[code]
            self.actor = actor
            data = json.loads(receipt)
            if at < self.opened_at:
                require((action == 'create-subject' and obj == self.host) or
                        (action == 'claim-ubi' and actor == self.host), 'prehistory authority')
            if operation == codes.ACTION['together']:
                fingerprint, = self.db.execute('SELECT fingerprint FROM joint_inputs WHERE event_id=?', (event,)).fetchone()
            if action == 'claim-ubi':
                require(fingerprint == store.request_digest(dict(amount_g=data['amount_g'])), 'income request')
            if action in PROMISES:
                self.event = event
                self.as_of = max(self.as_of, at)
                self.promises.apply(event, action, actor, obj, at, data, fingerprint)
            else:
                yield event, action, actor, obj, at, data, fingerprint

    def run(self):
        for event, action, actor, obj, at, data, fingerprint in self.receipts():
            self.event = event
            self.as_of = max(self.as_of, at)
            self.other(action, actor, obj, data, at, fingerprint)
        self.promises.finish()
        extra = next(self.rows, None)
        if extra is not None:
            raise AuditError(f'unexpected transfer {extra[0]}')
        require(self.balances[store.TIME] == -self.issued and sum(self.balances.values()) == 0, 'net issuance')
        self.check_escrows()

    def check_projections(self):
        actual = dict(self.db.execute('SELECT id,available FROM balances'))
        require(actual == {k: str(n) for k, n in self.balances.items() if isinstance(k, int)}, 'balance projection')
        require(self.claims == {u: (at, units) for u, at, units in self.db.execute('SELECT * FROM accrual')},
                'accrual projection')

    def accusation(self, action, actor, target, data, fingerprint):
        # Reconstruct from signed amounts alone, never from a previous tally.
        event, amount = self.event, data['amount_g']
        require(event > self.last_contribution and target in self.members and actor in self.members
                and target == data['member_id'] and type(amount) is int and amount > 0, 'accusation identity')
        current = self.rounds.get(target)
        if current is None:
            require(action == 'accuse', 'no active accusation')
            self.rounds[target] = current = AccusationRound(event)
        round_id = current.first
        if action == 'clear-accusations':
            require(actor == target and amount == current.cost(), 'unauthorized clearance')
            request = dict(amount_g=amount, revision_id=current.last)
            end = 'paid'
        else:
            require(actor != target and 2 <= amount <= self.income_policy[0], 'invalid contribution')
            request = dict(member_id=target, amount_g=amount)
            end = current.apply(actor, amount if action == 'accuse' else -amount)
        require(fingerprint == store.request_digest(request), 'accusation request')
        current.last = event
        if end:
            del self.rounds[target]
            current = AccusationRound(event)
        a, b = len(current.positive), len(current.negative)
        after = dict(net_g=current.net, accusers=a, supporters=b, net_people=a - b, cost_g=current.cost())
        expected = dict(member_id=target, round_id=round_id,
                        ended_by=end, my_net_g=current.position(actor), after=after)
        require(encode({k: data[k] for k in expected}) == encode(expected), 'accusation outcome')
        ref = event
        while amount:
            part = min(amount, store.MAX_G)
            self.move(action, ref, actor, store.USED, part)
            amount -= part
            self.last_contribution = ref
            ref += 1

    def enroll(self, actor, at):
        require(self.db.execute('SELECT 1 FROM identities WHERE id=? AND admitted=?',
                                (actor, self.event)).fetchone(), 'participation')
        self.members.add(actor)
        self.entitlements[actor] = Entitlement(at, *self.income_policy)

    def other(self, action, actor, obj, data, at, fingerprint):
        event = self.event
        if action in ACCUSATIONS:
            return self.accusation(action, actor, obj, data, fingerprint)
        if action == 'create-subject':
            if obj == self.host:
                require(at == self.created_at and obj == event, 'initial subject')
                self.enroll(obj, at)
        elif action == 'join':
            row = self.db.execute('SELECT id,object_o FROM invitations WHERE accepted_event=?', (event,)).fetchone()
            letter = data['object_id']
            require(actor == obj == data['member_id'] and row and row[1] == letter and
                    self.deposits.pop(row[0]) == letter and self.objects[letter] == (None, row[0]) and
                    self.contacts.get(row[0], (None, False))[0] in (None, actor), 'admission')
            self.relocate(letter, actor, None)
            if actor not in self.members:
                self.enroll(actor, at)
            self.interiors.join(actor, row[0], data, at)
        elif action in audit_interiors.ACTIONS:
            self.interiors.apply(action, actor, obj, data, at, fingerprint)
        elif action == 'claim-ubi':
            require(actor == obj, 'claim recipient')
            self.move('ubi', event, store.TIME, actor, data['amount_g'])
            self.entitlements[actor].claim(at, data['amount_g'])
            self.claims[actor] = at, str(self.entitlements[actor].units)
        elif action == 'make-eternal':
            # A later withdrawal may have closed the door the payer used. Check
            # immutable identity and the posting, not today's audience.
            use = data['use_id']
            born = self.db.execute('SELECT born FROM original_lives WHERE root_id=?', (obj,)).fetchone()
            require(actor in self.members and obj <= use < event and obj not in self.eternal
                    and originals.root(self.db, use) == obj and born and born[0] <= at < originals.expires(self.db, obj, born[0])
                    and originals.complete(self.db, obj, data['compact_bytes']), 'eternal original')
            self.eternal.add(obj)
            source = self.payer(actor, data)
            request = dict(use_id=use, cost_g=1)
            if source != actor:
                request['source_id'] = source
            require(data['eternal'] is True and data['cost_g'] == 1 and
                    fingerprint == store.request_digest(request), 'eternity request')
            self.move('eternity', use, source, store.USED, 1)
        elif action in ('invite', 'introduce'):
            row = self.db.execute('''SELECT issuer,digest,description_hash,object_o IS NOT NULL,object_o
                                     FROM invitations WHERE id=? AND issued_event=?''', (obj, event)).fetchone()
            require(row and row[0] == actor in self.members and row[3] == (action == 'invite')
                    and obj == data['invite_id'] not in self.issuers, 'invitation authority')
            self.issuers[obj] = actor
            request = dict(invite_hash=row[1].hex())
            if row[2] is not None:
                request['description_hash'] = row[2].hex()
                self.contacts[obj] = None, False
            if action == 'invite':
                letter = data['object_id']
                require(letter == row[4], 'invitation object')
                self.interiors.invite(actor, obj, data, request)
                source = self.payer(actor, data)
                if source != actor:
                    request['source_id'] = source
                if letter == event:
                    self.mint(actor)
                else:
                    request['object_id'] = letter
                require(self.objects[letter] == (actor, None), 'invitation custody')
                self.relocate(letter, None, obj)
                self.deposits[obj] = letter
                days = data.get('invite_days')
                require(type(days) is int and days == store.INVITE_DAYS, 'invite rate')
                fee = self.income_policy[0] * store.INVITE_DAYS
                cost = fee + (store.CREATE_G if letter == event else 0)
                require(type(data['cost_g']) is int and data['cost_g'] == cost, 'invite cost')
                self.move('invite', event, source, store.USED, fee)
            require(fingerprint == store.request_digest(request), 'invitation request')
        elif action == 'send':
            row = self.db.execute('''SELECT dm_low_id,dm_high_id,m.body_bytes,d.header,d.parcel_proof,x.source_id
                FROM letters m JOIN streams r ON r.id=m.room_id JOIN deliveries d USING(message_id)
                JOIN expressions x ON x.event_id=m.message_id JOIN original_lives l USING(root_id)
                WHERE m.message_id=? AND m.sender=? AND m.room_id=? AND r.kind=1''', (event, actor, obj)).fetchone()
            require(row and actor in row[:2] and set(row[:2]) <= self.members
                    and obj == data['room_id'] and event == data['message_id'] and data['object_ids'], 'mail audience')
            request = json.loads(row['header'])['parcel']
            recipient = row[1] if actor == row[0] else row[0]
            require(row['parcel_proof'] == originals.parcel_proof(event, fingerprint, request, row['body_bytes']),
                    'mail request')
            require(request.get('member_id', recipient) == recipient and request.get('room_id', obj) == obj
                    and request['object_ids'] == data['object_ids'], 'mail request')
            require(request.get('original_id') == row['source_id'], 'mail original')
            for item in data['object_ids']:
                require(self.objects[item] == (actor, None), 'mail custody')
                self.relocate(item, None, ('mail', event))
        elif action == 'meet':
            require(self.contacts[obj] == (None, False) and actor != self.issuers[obj] and
                    data['member_id'] == actor, 'introduction')
            self.contacts[obj] = actor, False
        elif action in ('revoke-invite', 'decline-invite'):
            issuer = self.issuers[obj]
            require(obj == data['invite_id'] and issuer, 'return')
            if action == 'revoke-invite':
                require(actor == issuer and fingerprint == store.request_digest(dict(invite_id=obj)), 'revocation')
            else:
                recipient, declined = self.contacts[obj]
                require(not declined and recipient in (None, actor), 'declined letter')
                self.contacts[obj] = recipient, True
            if obj in self.deposits:
                letter = self.deposits.pop(obj)
                require(letter == data['object_id'] and self.objects[letter] == (None, obj), 'deposit')
                self.relocate(letter, issuer, None)
            else:
                require(obj in self.contacts and 'object_id' not in data, 'missing deposit')
        else:
            require(actor in self.members and obj == data['object_id'], 'object identity')
            if action == 'create-object':
                request = {}
                require(obj == event and data['cost_g'] == store.CREATE_G, 'creation')
                self.mint(actor)
            elif action == 'deposit-g':
                source = self.payer(actor, data)
                require(source != obj and self.objects[obj] == (actor, None), 'deposit custody')
                request = dict(object_id=obj, amount_g=data['amount_g'])
                if source != actor:
                    request['source_id'] = source
                self.move('deposit', event, source, obj, data['amount_g'])
            else:
                request = dict(object_id=obj)
                expected = None if action in ('take-object', 'refuse-object') else actor
                deposit = None
                if action in ('place-object', 'take-object') and 'message_id' not in data:
                    ref = data.get('space_id', self.interiors.entry)
                    if 'space_id' in data:
                        request['space_id'] = ref
                    self.interiors.inside(actor, ref)
                    if action == 'take-object':
                        deposit = ('space', ref)
                        key = self.interiors.keys.get(obj)
                        require(not key or self.objects[key] == (None, ('attached', obj)), 'fixed object')
                recipient = actor if action == 'take-object' else None
                if 'message_id' in data:
                    mid = request['message_id'] = data['message_id']
                    sender, = self.db.execute('''SELECT m.sender FROM letters m JOIN streams r ON r.id=m.room_id
                        WHERE m.message_id=? AND r.kind=1 AND ? IN (r.dm_low_id,r.dm_high_id)''', (mid, actor)).fetchone()
                    deposit = ('mail' if actor != sender else 'return', mid)
                    if action == 'refuse-object':
                        require(actor != sender == data['recipient_id'], 'mail recipient')
                        recipient = sender
                        require(self.interiors.contains(obj, sender) == data.get('pending_return', False),
                                'return containment')
                        if data.get('pending_return'):
                            require(self.objects[obj] == (None, deposit), 'return custody')
                            self.relocate(obj, None, ('return', mid))
                            require(fingerprint == store.request_digest(request), 'refusal request')
                            return
                require(self.objects[obj] == (expected, deposit), 'object custody')
                if action == 'give-object':
                    recipient = request['member_id'] = data['member_id']
                    require(actor != recipient in self.members, 'recipient')
                self.relocate(obj, recipient, None if recipient else ('space', ref))
            require(fingerprint == store.request_digest(request), 'object request')

    def mint(self, actor, obj=None):
        obj = obj or self.event
        require(obj not in self.objects, 'duplicate object')
        self.objects[obj] = actor, None
        self.changes[obj] = self.event
        self.move('create', obj, actor, store.USED, store.CREATE_G)

    def check_escrows(self):
        self.owned, self.associated, self.reserved = Counter(), Counter(), Counter()
        require(self.members == {m for m, in self.db.execute('SELECT id FROM members')}, 'member wallets')
        self.interiors.check()
        actual = {}
        for row in self.db.execute('SELECT id,holder,deposit,message_id,space_id,attached_to FROM custody'):
            location = row['deposit']
            for column, kind in (('message_id', 'mail'), ('space_id', 'space'), ('attached_to', 'attached')):
                if row[column] is not None:
                    if kind == 'mail' and self.db.execute('SELECT action FROM events WHERE id=?', (self.changes[row['id']],)).fetchone()[0] == codes.ACTION['refuse-object']:
                        kind = 'return'
                    location = kind, row[column]
            actual[row['id']] = row['holder'], location
        require(self.objects == actual, 'custody')
        require(self.changes == dict(self.db.execute('SELECT id,changed_event FROM custody')), 'custody history')
        require(self.issuers == dict(self.db.execute('SELECT id,issuer FROM invitations')), 'invitations')
        contacts = self.db.execute('''SELECT i.id,c.actor,r.action=123 FROM invitations i
            LEFT JOIN events c ON c.id=i.contact_event LEFT JOIN events r ON r.id=i.revoked_event
            WHERE i.description_hash IS NOT NULL''')
        require(self.contacts == {ref: (who, bool(declined)) for ref, who, declined in contacts}, 'introductions')
        live = self.db.execute("SELECT invite_id FROM invite_status WHERE state='unused' AND admission")
        require(set(self.deposits) == {ref for ref, in live}, 'unclaimed invitations')
        for member in self.members:
            self.owned[member] = self.balances[member]
        for v, origin in self.promises.sources.items():
            if origin in self.members:
                self.owned[origin] += self.balances[v]
                self.associated[origin] += self.balances[v]
                self.reserved[origin] += self.balances[v]


def check_credentials(db):
    """Reconstruct key purpose and revocations, including consumed recovery keys."""
    node, guild = db.execute('SELECT node_id,guild_id FROM world').fetchone()
    keys = {key: (owner, codes.CREDENTIAL[purpose], revoked, handle) for key, owner, purpose, revoked, handle in db.execute(
        'SELECT id,member_id,purpose,revoked_at,key_hash FROM credentials')}
    expected = {}
    current = {}
    for actor, signer, code, obj, at, fingerprint, receipt in db.execute('''
            SELECT e.actor,e.credential_id,e.action,e.object_id,e.created_at,coalesce(j.fingerprint,r.request_hash),e.result
            FROM events e LEFT JOIN receipts r ON r.id=e.receipt_id LEFT JOIN joint_inputs j ON j.event_id=e.id
            ORDER BY e.sequence'''):
        require(code in codes.ACTIONS, 'unknown event action')
        action = codes.ACTIONS[code]
        system = action in ('expire-promise', 'create-subject', 'open-stream')
        require((actor is None) == system and (signer is None) == system, 'event authority')
        if action == 'create-subject':
            row = db.execute("SELECT id FROM entities WHERE birth_event=? AND kind='K'", (obj,)).fetchone()
            require(row and (obj, 'login') not in current, 'initial credential')
            current[obj, 'login'] = row[0]
            expected[row[0]] = (obj, 'login', None)
        if actor is None:
            continue
        login, offline = (actor, 'login'), (actor, 'recovery')
        require(current.get(offline if action == 'recover' else login) == signer, 'credential authority')
        if action not in ('rotate', 'recover', 'enroll-recovery', 'revoke-recovery'):
            continue
        data = json.loads(receipt)
        if action == 'revoke-recovery':
            require(obj == data['recovery_id'] == current.pop(offline), 'recovery revocation')
            expected[obj] = (*offline, at)
            request = dict(recovery_id=obj)
        else:
            require(obj not in expected and actor == data['member_id'], 'new credential')
            request = dict(new_key_hash=keys[obj][3].hex())
            if action == 'rotate':
                request['credential_id'] = signer
            else:
                request.update(node_id=node, guild_id=guild, member_id=actor)
            if action == 'enroll-recovery':
                require(offline not in current and data['recovery_id'] == obj, 'recovery registration')
                current[offline] = obj
                expected[obj] = (*offline, None)
            else:
                if action == 'recover':
                    expected[current.pop(offline)] = (*offline, at)
                require(data['revoked_credential_id'] == current[login] and data['credential_id'] == obj, 'login replacement')
                expected[current[login]] = (*login, at)
                current[login] = obj
                expected[obj] = (*login, None)
        require(fingerprint == store.request_digest(request), 'credential request')
    require(expected == {key: value[:3] for key, value in keys.items()}, 'credential state')


def check_history(db):
    """Reconcile receipt boundaries independently of timestamps and allocated IDs."""
    require(not db.execute('''SELECT 1 FROM receipts r WHERE NOT EXISTS
        (SELECT 1 FROM events e WHERE e.receipt_id=r.id) LIMIT 1''').fetchone(), 'empty receipt')
    joint = codes.ACTION['together']
    for ref, actor, at, fingerprint, result in db.execute(
            'SELECT id,actor,created_at,request_hash,result FROM receipts WHERE action=?', (joint,)):
        rows = list(db.execute('''SELECT sequence,step,id,actor,credential_id,created_at,action,result FROM events
                                  WHERE receipt_id=? ORDER BY step''', (ref,)))
        data = json.loads(result)
        require(len(rows) >= 2 and data['event_ids'] == [row['id'] for row in rows] and
                (data['event_id'], data['at']) == (ref, at), 'joint events')
        steps = []
        for i, (seq, step, event, who, signer, when, code, fact) in enumerate(rows):
            # A first letter can open its stream between two signed steps. No
            # unrelated event, even at the same clock tick, may intervene.
            expected = rows[i - 1][0] + 1 if i else seq
            if seq == expected + 1 and code == codes.ACTION['send']:
                require(db.execute('''SELECT 1 FROM events e JOIN letters d ON d.room_id=e.id
                    WHERE e.sequence=? AND e.action=? AND e.created_at=? AND d.message_id=?''',
                    (expected, codes.ACTION['open-stream'], at, event)).fetchone(), 'joint stream')
                expected += 1
            require((seq, step, who, signer, when) == (expected, i, actor, rows[0][4], at), 'joint order')
            fields, links, proof = db.execute('SELECT fingerprint,bindings,proof FROM joint_inputs WHERE event_id=?',
                                              (event,)).fetchone()
            bindings = json.loads(links)
            action = codes.ACTIONS[code]
            receipt = {k: data[k] for k in ('node_id', 'guild_id', 'policy', 'currency')}
            receipt.update(json.loads(fact), event_id=event, at=at)
            require(proof == store.request_digest([fingerprint.hex(), i, event, action, fields.hex(), bindings, receipt]),
                    'joint request')
            if bindings.pop('require_paid', False):
                require(action == 'confirm-delivery' and receipt['promise_ids'] == receipt['paid_ids'], 'joint settlement')
            for target, (source, key, value) in bindings.items():
                require(1 <= source <= i and key.endswith('_id') and steps[source - 1][key] == value,
                        'joint product')
                name, _, pos = target.partition(':')
                if name in receipt:
                    actual = receipt[name][int(pos)] if pos else receipt[name]
                    require(actual == value, 'joint binding')
            steps.append(receipt)
    require(not db.execute('''SELECT 1 FROM joint_inputs j JOIN events e ON e.id=j.event_id
        WHERE e.receipt_id IS NULL OR e.receipt_id=e.id LIMIT 1''').fetchone(), 'orphan step')
    require(not db.execute('''SELECT 1 FROM events e LEFT JOIN receipts r ON r.id=e.receipt_id
        WHERE e.created_at NOT BETWEEN 1 AND 253402300799999 OR e.action=140 OR
        (e.actor IS NOT NULL AND (e.actor IS NOT r.actor OR e.created_at IS NOT r.created_at OR
          (r.action<>140 AND (e.id<>r.id OR e.step<>0 OR e.action<>r.action OR
           e.id IS NOT (r.result->>'event_id') OR e.created_at IS NOT (r.result->>'at') OR
           json(e.result)<>json_remove(r.result,'$.event_id','$.at','$.node_id','$.guild_id','$.policy','$.currency')))))
        LIMIT 1''').fetchone(),
            'receipt identity')
    require(not db.execute('''SELECT 1 FROM invitations i LEFT JOIN events c ON c.id=i.contact_event
        LEFT JOIN events a ON a.id=i.accepted_event LEFT JOIN events r ON r.id=i.revoked_event
        WHERE (c.id IS NOT NULL AND (c.action<>122 OR c.object_id<>i.id)) OR
              (i.object_o IS NULL AND i.accepted_event IS NOT i.contact_event) OR
              (i.object_o IS NOT NULL AND a.id IS NOT NULL AND a.action<>31) OR
              (r.id IS NOT NULL AND (r.action NOT IN (20,123) OR r.object_id<>i.id)) LIMIT 1''').fetchone(),
            'invitation outcome')


def check_births(db):
    require(not db.execute('''SELECT 1 FROM expressions x JOIN events e ON e.id=x.event_id
        LEFT JOIN original_lives l USING(root_id) LEFT JOIN expressions s ON s.event_id=x.source_id
        WHERE l.root_id IS NULL OR x.author IS NOT e.actor OR (x.source_id IS NOT NULL AND
            (s.root_id IS NOT x.root_id OR s.author IS NOT x.author OR e.created_at<l.born))
        OR CASE x.audience WHEN 'public' THEN e.action<>62 WHEN 'grant' THEN e.action<>93 OR e.object_id<>x.destination
            WHEN 'selected' THEN e.action<>72 OR NOT EXISTS (SELECT 1 FROM selections c
                WHERE c.expression=x.event_id AND c.subject_id=x.destination)
            WHEN 'method' THEN e.action<>120 WHEN 'terms' THEN x.proof IS NULL
            WHEN 'response' THEN e.action<>147 ELSE e.action<>72 END LIMIT 1''').fetchone(), 'expression origin')
    require(not db.execute('''SELECT 1 FROM original_lives l JOIN events e ON e.id=l.root_id
        LEFT JOIN expressions x ON x.event_id=e.id WHERE x.root_id IS NOT l.root_id OR l.born<>e.created_at
        OR (l.state IN ('waiting','held') AND l.size_bytes IS NOT
            (SELECT length(content) FROM originals WHERE event_id=l.root_id)) LIMIT 1''').fetchone(), 'original birth')
    require(not db.execute('''SELECT 1 FROM deliveries d JOIN events e ON e.id=d.message_id
        LEFT JOIN expressions x ON x.event_id=d.message_id LEFT JOIN original_lives l USING(root_id)
        LEFT JOIN inlets i ON i.audience_id=d.stream LEFT JOIN audiences c ON c.id=d.stream
        WHERE x.audience IS NOT 'channel' OR x.destination IS NOT d.stream OR x.author<>d.sender
           OR d.sent_at<>e.created_at OR d.body_bytes<>l.size_bytes OR (d.header IS NULL)<>(d.parcel_proof IS NULL)
           OR CASE WHEN c.id IS NULL THEN d.seq<>d.message_id OR d.recipient<>d.sender OR NOT EXISTS (
               SELECT 1 FROM stays WHERE space_id=d.stream AND member_id=d.sender AND membership_id<d.message_id
               AND (left_event IS NULL OR left_event>d.message_id))
              WHEN c.first_u IS NOT NULL THEN d.sender NOT IN (c.first_u,c.second_u) OR d.recipient IS NOT iif(d.sender=c.first_u,c.second_u,c.first_u)
              ELSE i.owner_u IS NOT d.recipient END LIMIT 1''').fetchone(), 'delivery evidence')
    require(not db.execute('''SELECT 1 FROM inlets i JOIN events e ON e.id=i.created_event
        WHERE i.created_event<>i.audience_id OR i.owner_u IS NOT e.actor OR e.action<>152
        OR (i.version=1 AND i.id<>i.audience_id) OR (i.version>1 AND NOT EXISTS (
            SELECT 1 FROM inlets p WHERE p.id=i.id AND p.version=i.version-1 AND p.owner_u=i.owner_u)) LIMIT 1''').fetchone(),
            'inlet authority')
    require(not db.execute('''SELECT 1 FROM outbox o LEFT JOIN receipts r
        ON o.actor=r.actor AND o.request_key=r.request_key JOIN credentials c ON c.id=o.credential
        WHERE r.id IS NOT NULL OR EXISTS(SELECT 1 FROM events WHERE id=o.id) OR o.result->>'event_id' IS NOT o.id OR (o.payload IS NULL)<>(o.body IS NULL)
        OR CASE WHEN payload IS NULL THEN o.result->>'undelivered' IS NULL OR due IS NOT NULL
            OR sender IS NOT NULL OR article IS NOT NULL OR cancel IS NOT NULL
        ELSE c.revoked_at IS NOT NULL OR o.result->>'queued' IS NOT 1 OR NOT json_valid(payload)
            OR (due IS NULL AND sender IS NULL AND article IS NULL) OR json_type(payload,'$.body') IS NOT NULL
            OR (length(body)=0)<>(json_type(payload,'$.original_id') IS NOT NULL) END LIMIT 1''').fetchone(), 'pending delivery')
    require(not db.execute('''SELECT 1 FROM grants g LEFT JOIN expressions x ON x.event_id=g.resource
        WHERE g.permission IN ('guest','read','continue','cite') AND NOT EXISTS (
            SELECT 1 FROM inlets i JOIN audience_members m USING(audience_id) JOIN audiences a ON a.id=i.audience_id
            WHERE i.owner_u=g.issuer_u AND i.audience_id=g.resource AND m.u=g.subject AND a.history_policy='granted'
            AND g.permission='read' AND i.created_event=g.granted_event) AND (g.issuer_u IS NOT x.author OR
            x.audience IS NOT CASE g.permission WHEN 'guest' THEN 'public' ELSE 'grant' END) LIMIT 1''').fetchone(), 'expression grant')
    require(not db.execute('''SELECT 1 FROM world WHERE high_water < max(
        (SELECT max(id) FROM entities), coalesce((SELECT max(id) FROM receipts),0),
        coalesce((SELECT max(id) FROM outbox),0))''').fetchone(), 'allocation fence')
    require(not db.execute('''SELECT 1 FROM credentials c JOIN entities x USING(id) JOIN events e ON e.id=x.birth_event
        WHERE c.created_at<>e.created_at OR (e.action=148 AND c.member_id<>e.id) OR
        (e.action<>148 AND (e.action NOT IN (47,65,70) OR e.object_id<>c.id)) LIMIT 1''').fetchone(), 'credential birth')
    for kind, table, key in [('U','identities','id'), ('K','credentials','id'), ('O','custody','id'),
                             ('R','audiences','id'), ('S','spaces','space_id'), ('I','invitations','id'),
                             ('V','promises','promise_id'), ('D','published','article_id'), ('F','restricted','draft_id'),
                             ('M','deliveries','message_id')]:
        require(not db.execute(f'''SELECT 1 FROM {table} t LEFT JOIN entities x ON x.id=t.{key}
            WHERE x.kind IS NOT ? LIMIT 1''', (kind,)).fetchone(), 'missing ' + kind)
        require(not db.execute(f'''SELECT 1 FROM entities x WHERE x.kind=? AND NOT EXISTS
            (SELECT 1 FROM {table} t WHERE t.{key}=x.id) LIMIT 1''', (kind,)).fetchone(), 'unbacked ' + kind)
    require(not db.execute('''SELECT 1 FROM events e LEFT JOIN entities x USING(id)
        WHERE e.id IS NOT x.birth_event LIMIT 1''').fetchone(), 'primary birth')
    require(not db.execute('''SELECT 1 FROM entities x JOIN events e ON e.id=x.birth_event
        WHERE (x.kind='I' AND e.id IS NOT (SELECT issued_event FROM invitations WHERE id=x.id)) OR
        (x.id<>e.id AND x.kind NOT IN ('K','I') AND NOT (x.kind='O' AND
         e.action=130 AND x.id IS (e.result->>'authority_id'))) LIMIT 1''').fetchone(), 'secondary birth')


def rebuild_projections(db):
    """Offline only. Caller holds BEGIN IMMEDIATE on an isolated restore copy.

    No alternate issuance path: reconstruct only the caches from verified facts.
    Never turn an audit failure into an automatic repair at server startup.
    """
    require(db.in_transaction, 'requires a restore transaction')
    replay = Replay(db)
    replay.run()
    db.execute('SAVEPOINT projections')
    try:
        db.execute('DELETE FROM balances')
        db.execute('DELETE FROM accrual')
        db.executemany('INSERT INTO balances VALUES (?,?)',
                       ((k, str(n)) for k, n in replay.balances.items() if isinstance(k, int)))
        db.executemany('INSERT INTO accrual VALUES (?,?,?)', ((k, *v) for k, v in replay.claims.items()))
        verify(db)
    except BaseException:
        db.execute('ROLLBACK TO projections')
        raise
    finally:
        db.execute('RELEASE projections')


def verify(db):
    """Caller holds one read snapshot (sqlite3.Row). Return only net issuance."""
    require(db.in_transaction, 'audit needs a snapshot')
    replay = Replay(db)
    try:
        replay.run()
        replay.check_projections()
        check_credentials(db)
        check_history(db)
        check_births(db)
    except AuditError:
        raise
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError, store.Problem):
        raise AuditError(f'invalid financial record after transfer {replay.seq}') from None

    # Production projections are observations only. Never feed them into replay.
    for member in replay.members:
        available = replay.balances[member]
        require(store.wallet(db, member) == dict(available_g=available, escrow_g=replay.associated[member]),
                'wallet projection')
        try:
            status = income.status(db, member, replay.as_of)
        except (ValueError, TypeError, OverflowError, store.Problem):
            raise AuditError('invalid ownership history') from None
        require(status['owned_g'] == replay.owned[member] and status['available_g'] == available and
                status['reserved_sponsorship_g'] == replay.reserved[member], 'ownership projection')
        replay.entitlements[member].check(replay.as_of, replay.owned[member], status)
    return replay.issued
