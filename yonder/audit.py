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
    'create-subject', 'issue-entry', 'seed-fund', 'found-interior', 'join', 'claim-ubi', 'invite', 'revoke-invite', 'introduce', 'meet',
    'decline-invite', 'create-object', 'create-fund', 'give-object', 'take-object', 'place-object', 'together',
    'make-eternal',
)


def joint_step(action, data):
    """Recover the signed sequence from the individual receipts, not from a second copy."""
    if action == 'create-object':
        return dict(action=action)
    if action in ('create-fund', 'place-object'):
        key = 'amount_g' if action == 'create-fund' else 'space_id'
        return dict(action=action, object_step=data['object_step'], **{key: data[key]})
    if action == 'confirm-delivery':
        require(data['promise_ids'] == data['paid_ids'], 'joint settlement')
        fields = ('delivery_id', 'promise_ids')
    elif action == 'unfix-object':
        fields = ('object_id', 'recipient_id', *(k for k in ('space_id', 'release_id') if k in data))
    elif action == 'grant-entry':
        fields = ('space_id', 'member_id')
    else:
        require(action == 'give-object', 'unexpected joint act')
        fields = ('object_id', 'member_id')
    return dict(action=action, **{k: data[k] for k in fields})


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
        self.rows = db.execute('''SELECT seq,event_id,kind,reference,source,destination,amount_g
                                  FROM transfers ORDER BY seq''')
        self.seq = 0
        self.accounts = {store.ISSUANCE: ('issuance', None), store.CONSUMED: ('consumed', None)}
        self.host, = db.execute('SELECT host_u FROM world').fetchone()
        self.objects, self.issuers, self.deposits = {}, {}, {}
        self.interiors = audit_interiors.Interiors(self)
        self.contacts = {}
        self.members = set()
        self.balances = Counter()
        self.issued = 0
        validate(db)
        self.created_at, self.seed_due = db.execute('SELECT created_at,public_fund_g FROM world').fetchone()
        self.as_of = self.created_at
        self.income_policy = tuple(db.execute('SELECT daily_g,unclaimed_cap_g FROM world').fetchone())
        self.entitlements = {}
        self.promises = PromiseReplay(self)
        self.rounds = {}
        self.last_contribution = 0
        self.eternal = set()

    def relocate(self, obj, holder, location):
        # An offer is a decision of the current bearer, never a property of the key.
        self.interiors.offers.pop(obj, None)
        self.objects[obj] = holder, location

    def payer(self, actor, data):
        require(actor in self.members, 'spending membership')
        if 'seal_id' not in data:
            return actor
        seal = data['seal_id']
        require(self.accounts.get(seal) == ('public_fund', None) and self.objects[seal] == (actor, None),
                'seal authority')
        return seal

    def open(self, account, kind, owner=None):
        require(account not in self.accounts, 'duplicate account')
        self.accounts[account] = kind, owner

    def move(self, kind, ref, src, dst, amount):
        limit = store.transfer_limit(kind)
        require(type(amount) is int and 0 < amount <= limit, 'invalid receipt amount')
        row = next(self.rows, None)
        require(row is not None, 'missing transfer', self.seq + 1)
        seq, event, actual_kind, reference, source, destination, value = row
        require(seq > self.seq and type(value) is int and 0 < value <= limit, 'invalid transfer', seq)
        require(source in self.accounts and destination in self.accounts and source != destination,
                'invalid endpoint', seq)
        require(source == store.ISSUANCE or self.balances[source] >= value, 'overdraft', seq)
        require((event, codes.TRANSFER.get(actual_kind), reference, source, destination, value) == (self.event, kind, ref, src, dst, amount),
                'receipt mismatch', seq)
        self.seq = seq
        self.balances[source] -= value
        self.balances[destination] += value
        if src == store.ISSUANCE:
            self.issued += amount

    def receipts(self):
        # In this schema successful writes append events under one writer lock.
        # Custody changes need append order even for clock ties and zero postings.
        sql = f'''SELECT e.id,e.action,e.actor,e.object_id,e.created_at,e.result,r.request_hash,r.action
                  FROM events e LEFT JOIN receipts r ON r.id=e.receipt_id
                  WHERE e.action IN ({','.join('?' for _ in ACTIONS)}) OR
                      (e.action={codes.ACTION['send']} AND e.id IN (SELECT message_id FROM letter_details))
                  ORDER BY e.sequence'''
        params = tuple(codes.ACTION[name] for name in ACTIONS)
        for event, code, actor, obj, at, receipt, fingerprint, operation in self.db.execute(sql, params):
            action = codes.ACTIONS[code]
            data = json.loads(receipt)
            if operation == codes.ACTION['together']:
                step = joint_step(action, data)
                step.pop('action')
                if 'object_step' in step:
                    del step['object_step']
                    step['object_id'] = data['object_id']
                fingerprint = store.request_digest(step)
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
        require(not self.seed_due, 'missing seed fund')
        self.promises.finish()
        extra = next(self.rows, None)
        if extra is not None:
            raise AuditError(f'unexpected transfer {extra[0]}')
        actual = {key: (codes.ACCOUNT[kind], owner) for key, kind, owner in self.db.execute('SELECT id,kind,owner FROM accounts')}
        require(actual == self.accounts, 'account kind or owner')
        require(self.balances[store.ISSUANCE] == -self.issued and
                sum(n for key, n in self.balances.items() if key != store.ISSUANCE) == self.issued, 'net issuance')
        self.check_escrows()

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
            self.move(action, ref, actor, store.CONSUMED, part)
            amount -= part
            self.last_contribution = ref
            ref += 1

    def enroll(self, actor, at):
        require(self.db.execute('SELECT 1 FROM participation WHERE subject=? AND grant_event=?',
                                (actor, self.event)).fetchone(), 'participation')
        self.open(actor, 'wallet', actor)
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
        elif action == 'issue-entry':
            row = self.db.execute('SELECT issuer,digest,object_o,destination_s FROM invitations WHERE issued_event=?', (event,)).fetchone()
            require(row and row[0] == actor == self.host and row[2] == event == data['object_id'] and
                    obj == data['invite_id'] and row[3] == store.HALL and at == self.created_at and not self.issuers,
                    'opening invitation')
            require(fingerprint == store.request_digest(dict(invite_hash=row[1].hex(), object_id=event, space_id=row[3])),
                    'opening request')
            self.issuers[obj] = actor
            self.objects[event] = None, obj
            self.deposits[obj] = event
            self.interiors.arrivals[obj] = row[3]
        elif action == 'found-interior':
            require(at == self.created_at and self.members == {self.host} and actor is None, 'founding time')
            self.interiors.found(event, obj, data)
        elif action == 'seed-fund':
            require(obj == store.PUBLIC_FUND and self.seq == 0 and at == self.created_at and
                    data['amount_g'] == self.seed_due > 0, 'seed fund commitment')
            self.open(obj, 'public_fund')
            self.objects[obj] = None, ('space', store.HALL)
            self.move('seed_fund', obj, store.ISSUANCE, obj, data['amount_g'])
            self.seed_due = 0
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
            self.move('ubi', event, store.ISSUANCE, actor, data['amount_g'])
            self.entitlements[actor].claim(at, data['amount_g'])
        elif action == 'make-eternal':
            # A later withdrawal may have closed the door the payer used. Check
            # immutable identity and the posting, not today's audience.
            use = data['use_id']
            born = self.db.execute('SELECT born FROM original_lives WHERE root_id=?', (obj,)).fetchone()
            require(actor in self.members and obj <= use < event and obj not in self.eternal
                    and originals.root(self.db, use) == obj and born and born[0] <= at < originals.expiry(born[0])
                    and originals.complete(self.db, obj, data['compact_bytes']), 'eternal original')
            self.eternal.add(obj)
            require(data['eternal'] is True and data['cost_g'] == 1 and
                    fingerprint == store.request_digest(dict(use_id=use, cost_g=1)), 'eternity request')
            self.move('eternity', use, actor, store.CONSUMED, 1)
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
                    request['seal_id'] = source
                if letter == event:
                    self.mint(actor, source)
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
                self.move('invite', event, source, store.CONSUMED, fee)
            require(fingerprint == store.request_digest(request), 'invitation request')
        elif action == 'send':
            row = self.db.execute('''SELECT dm_low_id,dm_high_id,m.body_bytes,d.header,l.state,l.parcel_proof
                FROM main.letters m JOIN rooms r ON r.id=m.room_id JOIN letter_details d USING(message_id)
                JOIN original_lives l ON l.root_id=m.message_id
                WHERE m.message_id=? AND m.sender=? AND m.room_id=? AND r.kind=1''', (event, actor, obj)).fetchone()
            require(row and actor in row[:2] and set(row[:2]) <= self.members and data['retention'] == 'persistent'
                    and obj == data['room_id'] and event == data['message_id'] and data['object_ids'], 'mail audience')
            request = json.loads(row['header'])['parcel']
            recipient = row[1] if actor == row[0] else row[0]
            require(row['parcel_proof'] == originals.parcel_proof(event, fingerprint, request, row['body_bytes']),
                    'mail request')
            require(request.get('member_id', recipient) == recipient and request.get('room_id', obj) == obj
                    and request['object_ids'] == data['object_ids'], 'mail request')
            if row['state'] not in ('clearing', 'gone'):
                require(fingerprint == originals.stored_digest(
                    self.db, event, request | dict(body=row['body_bytes']), 'body'), 'mail request')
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
            if action in ('create-object', 'create-fund'):
                source = self.payer(actor, data)
                request = {} if source == actor else dict(seal_id=source)
                if obj == event:
                    require(data['cost_g'] == store.CREATE_G, 'creation')
                    self.mint(actor, source)
                else:
                    require(action == 'create-fund' and data['cost_g'] == 0 and self.objects[obj] == (actor, None),
                            'existing seal custody')
                    request['object_id'] = obj
                if action == 'create-fund':
                    self.open(obj, 'public_fund')
                    request['amount_g'] = data['amount_g']
                    self.move('allocate', obj, source, obj, data['amount_g'])
            else:
                request = dict(object_id=obj)
                expected = None if action == 'take-object' else actor
                deposit = None
                if action in ('place-object', 'take-object') and 'message_id' not in data:
                    ref = data.get('space_id', store.HALL)
                    if 'space_id' in data:
                        request['space_id'] = ref
                    self.interiors.inside(actor, ref)
                    if action == 'take-object':
                        deposit = ('space', ref)
                        key = self.interiors.keys.get(obj)
                        require(not key or self.objects[key] == (None, ('attached', obj)), 'fixed object')
                if action == 'take-object' and 'message_id' in data:
                    mid = request['message_id'] = data['message_id']
                    deposit = ('mail', mid)
                    require(self.db.execute('''SELECT 1 FROM main.messages m JOIN rooms r ON r.id=m.room_id
                        WHERE m.message_id=? AND m.sender<>? AND ? IN (r.dm_low_id,r.dm_high_id)''',
                        (mid, actor, actor)).fetchone(), 'mail recipient')
                require(self.objects[obj] == (expected, deposit), 'object custody')
                recipient = actor if action == 'take-object' else None
                if action == 'give-object':
                    recipient = request['member_id'] = data['member_id']
                    require(actor != recipient in self.members, 'recipient')
                self.relocate(obj, recipient, None if recipient else ('space', ref))
            require(fingerprint == store.request_digest(request), 'object request')

    def mint(self, actor, source, obj=None):
        obj = obj or self.event
        require(obj not in self.objects, 'duplicate object')
        self.objects[obj] = actor, None
        self.move('create', self.event, source, store.CONSUMED, store.CREATE_G)

    def check_escrows(self):
        self.owned, self.associated, self.reserved = Counter(), Counter(), Counter()
        require(self.members == {m for m, in self.db.execute('SELECT id FROM members')}, 'member wallets')
        self.interiors.check()
        actual = {}
        for row in self.db.execute('SELECT id,holder,deposit,message_id,space_id,attached_to FROM objects'):
            location = row['deposit']
            for column, kind in (('message_id', 'mail'), ('space_id', 'space'), ('attached_to', 'attached')):
                if row[column] is not None:
                    location = kind, row[column]
            actual[row['id']] = row['holder'], location
        require(self.objects == actual, 'custody')
        require(self.issuers == dict(self.db.execute('SELECT id,issuer FROM invitations')), 'invitations')
        contacts = self.db.execute('''SELECT i.id,c.actor,r.action=123 FROM invitations i
            LEFT JOIN events c ON c.id=i.contact_event LEFT JOIN events r ON r.id=i.revoked_event
            WHERE i.description_hash IS NOT NULL''')
        require(self.contacts == {ref: (who, bool(declined)) for ref, who, declined in contacts}, 'introductions')
        live = self.db.execute("SELECT invite_id FROM invite_status WHERE state='unused' AND admission")
        require(set(self.deposits) == {ref for ref, in live}, 'unclaimed invitations')
        for account, (kind, owner) in self.accounts.items():
            if owner is not None:
                self.owned[owner] += self.balances[account]
            if kind == 'promise':
                self.associated[owner] += self.balances[account]
                self.reserved[owner] += self.balances[account]


def check_credentials(db):
    """Reconstruct key purpose and revocations, including consumed recovery keys."""
    node, guild = db.execute('SELECT node_id,guild_id FROM world').fetchone()
    keys = {key: (owner, codes.CREDENTIAL[purpose], revoked, handle) for key, owner, purpose, revoked, handle in db.execute(
        'SELECT id,member_id,purpose,revoked_at,key_hash FROM credentials')}
    expected = {}
    current = {}
    for actor, signer, code, obj, at, fingerprint, receipt in db.execute('''
            SELECT e.actor,e.credential_id,e.action,e.object_id,e.created_at,r.request_hash,e.result
            FROM events e LEFT JOIN receipts r ON r.id=e.receipt_id ORDER BY e.sequence'''):
        require(code in codes.ACTIONS, 'unknown event action')
        action = codes.ACTIONS[code]
        system = action in ('seed-fund', 'expire-promise', 'found-hall', 'found-interior', 'create-subject', 'create-room')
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
            require((seq, step, who, signer, when) == (rows[0][0] + i, i, actor, rows[0][4], at), 'joint order')
            steps.append(joint_step(codes.ACTIONS[code], json.loads(fact)))
            if 'object_step' in steps[-1]:
                source = steps[-1]['object_step']
                require(1 <= source <= i and steps[source - 1]['action'] in ('create-object', 'create-fund') and
                        json.loads(rows[source - 1]['result'])['object_id'] == json.loads(fact)['object_id'], 'joint product')
        require(fingerprint == store.request_digest(dict(steps=steps)), 'joint request')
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
    require(not db.execute('''SELECT 1 FROM world WHERE high_water < max(
        (SELECT max(id) FROM entities), coalesce((SELECT max(id) FROM receipts),0))''').fetchone(), 'allocation fence')
    require(not db.execute('''SELECT 1 FROM credentials c JOIN entities x USING(id) JOIN events e ON e.id=x.birth_event
        WHERE c.created_at<>e.created_at OR (e.action=148 AND c.member_id<>e.id) OR
        (e.action<>148 AND (e.action NOT IN (47,65,70) OR e.object_id<>c.id)) LIMIT 1''').fetchone(), 'credential birth')
    for kind, table, key in [('U','identities','id'), ('K','credentials','id'), ('O','objects','id'),
                             ('R','rooms','id'), ('S','spaces','space_id'), ('I','invitations','id'),
                             ('V','promises','promise_id'), ('D','articles','article_id'), ('F','drafts','draft_id'),
                             ('M','(SELECT message_id FROM messages UNION ALL SELECT message_id FROM space_messages)','message_id')]:
        require(not db.execute(f'''SELECT 1 FROM {table} t LEFT JOIN entities x ON x.id=t.{key}
            WHERE x.kind IS NOT ? LIMIT 1''', (kind,)).fetchone(), 'missing ' + kind)
        require(not db.execute(f'''SELECT 1 FROM entities x WHERE x.kind=? AND NOT EXISTS
            (SELECT 1 FROM {table} t WHERE t.{key}=x.id) LIMIT 1''', (kind,)).fetchone(), 'unbacked ' + kind)
    require(not db.execute('''SELECT 1 FROM events e LEFT JOIN entities x USING(id)
        WHERE e.id IS NOT x.birth_event LIMIT 1''').fetchone(), 'primary birth')
    require(not db.execute('''SELECT 1 FROM entities x JOIN events e ON e.id=x.birth_event
        WHERE (x.kind='I' AND e.id IS NOT (SELECT issued_event FROM invitations WHERE id=x.id)) OR
        (x.id<>e.id AND x.kind NOT IN ('K','I','A') AND NOT (x.kind='O' AND
         ((e.action=130 AND x.id IS (e.result->>'authority_id')) OR
          (e.action=145 AND (x.id IS e.object_id OR x.id IS (e.result->>'key_id')))))) LIMIT 1''').fetchone(), 'secondary birth')


def verify(db):
    """Caller holds one read snapshot (sqlite3.Row). Return only net issuance."""
    require(db.in_transaction, 'audit needs a snapshot')
    replay = Replay(db)
    try:
        replay.run()
        check_credentials(db)
        check_history(db)
        check_births(db)
    except AuditError:
        raise
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError, store.Problem):
        raise AuditError(f'invalid financial record after transfer {replay.seq}') from None

    # Production projections are observations only. Never feed them into replay.
    for account in replay.accounts:
        require(store.balance(db, account) == replay.balances[account], 'account projection')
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
