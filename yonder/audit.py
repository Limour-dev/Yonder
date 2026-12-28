"""Read-only reconciliation of the current trial ledger, not a repair tool."""

from collections import Counter
from dataclasses import dataclass
import json

from . import income, store
from .audit_promises import PromiseReplay
from .audit_checks import AuditError, require
from .audit_restrictions import DECISIONS, TRADES, Restrictions
from . import codes
from .common import DAY_MS
from .moderation import DUTIES
from .outages import validate


# Financial events, including those that can have zero postings. Don't load
# unrelated receipts (e.g. messages or memory writes) into the auditor.
PROMISES = ('back-promise', 'confirm-delivery', 'expire-promise', 'make-promise', 'withdraw-promise', 'fulfil-promise')
ACTIONS = DECISIONS + PROMISES + ('seed-fund', 'join', 'claim-ubi', 'gift', 'open-budget', 'close-budget',
                                 'set-duty', 'invite', 'revoke-invite')


@dataclass
class Entitlement:
    """Replay asset changes at UTC event times, independent of the ledger projection."""
    owned: int
    last: int
    daily: int
    cap: int
    limit: int
    threshold: int
    units: int = 0
    reserved: int = 0

    def advance(self, at):
        elapsed = max(0, at - self.last)
        ceiling = DAY_MS * min(self.cap, self.limit - self.owned)
        # Receiving a payment may pause accrual but never erases an earned fraction.
        if self.units < ceiling:
            self.units = min(ceiling, self.units + elapsed * self.daily)
        self.last += elapsed

    def change(self, at, value):
        self.advance(at)
        self.owned += value
        require(self.owned >= 0, 'negative ownership')

    def claim(self, at, amount):
        self.change(at, amount)
        self.units -= DAY_MS * amount
        require(self.units >= 0, 'unearned basic income')

    def surplus(self):
        return max(0, self.owned + self.units // DAY_MS - self.threshold - self.reserved)

    def give(self, at, amount, *, reserve=False):
        self.advance(at)
        require(amount <= self.surplus(), 'insufficient surplus')
        if reserve:
            self.reserved += amount
        else:
            self.owned -= amount

    def check(self, at, available, status):
        self.advance(at)
        whole, fraction = divmod(self.units, DAY_MS)
        require(status['pending_g'] == whole and status['pending_remainder'] == fraction
                and status['total_whole_g'] == self.owned + whole
                and status['giftable_g'] == min(available, self.surplus())
                and status['owned_g'] == self.owned and status['reserved_sponsorship_g'] == self.reserved,
                'basic income projection')


class Replay:
    """Consume raw postings in seq order, in lockstep with independent receipt expectations."""

    def __init__(self, db):
        self.db = db
        self.rows = db.execute('''SELECT seq,event_id,kind,reference,source,destination,amount_g
                                  FROM transfers ORDER BY seq''')
        self.seq = 0
        self.accounts = {store.ISSUANCE: ('issuance', None), store.PUBLIC_FUND: ('public_fund', None)}
        self.members = set()
        founder = db.execute('SELECT m.id FROM members m JOIN invites i ON i.id=m.invite_id WHERE i.issuer IS NULL').fetchone()
        self.duties = dict.fromkeys(('admin', 'invite', 'budget', 'moderate'), founder[0] if founder else None)
        self.duties['appeals'] = None
        self.restrictions = Restrictions(db, self.members, self.duties)
        self.balances = Counter()
        self.issued = 0
        self.public_in = 0
        validate(db)
        self.grant, self.created_at, self.guild, self.seed_due = db.execute(
            'SELECT grant_g,created_at,guild_id,public_fund_g FROM genesis').fetchone()
        self.as_of = self.created_at
        self.income_policy = tuple(db.execute('''SELECT daily_g,unclaimed_cap_g,asset_limit_g,gift_threshold_g
                                                FROM genesis''').fetchone())
        self.entitlements = {}
        self.promises = PromiseReplay(self)
        self.budgets = {}
        self.closed_budgets = set()

    def open(self, account, kind, owner=None):
        require(account not in self.accounts, 'duplicate account')
        self.accounts[account] = kind, owner

    def move(self, kind, ref, src, dst, amount):
        require(type(amount) is int and 0 < amount <= store.MAX_G, 'invalid receipt amount')
        row = next(self.rows, None)
        require(row is not None, 'missing transfer', self.seq + 1)
        seq, event, actual_kind, reference, source, destination, value = row
        require(seq > self.seq and type(value) is int and 0 < value <= store.MAX_G, 'invalid transfer', seq)
        require(source in self.accounts and destination in self.accounts and source != destination,
                'invalid endpoint', seq)
        require(source == store.ISSUANCE or self.balances[source] >= value, 'overdraft', seq)
        require((event, codes.TRANSFER.get(actual_kind), reference, source, destination, value) == (self.event, kind, ref, src, dst, amount),
                'receipt mismatch', seq)
        self.seq = seq
        self.balances[source] -= value
        self.balances[destination] += value
        if kind == 'seed_fund':
            self.public_in += amount
        if src == store.ISSUANCE:
            self.issued += amount
            require(self.issued <= store.MAX_G, 'issuance limit', seq)

    def receipts(self):
        # In this schema successful writes append events under one writer lock.
        # Use append order even for zero-release budget closures and clock ties;
        # transfer order itself is always checked against the explicit seq.
        sql = f'''SELECT e.id,e.action,e.actor,e.object_id,e.created_at,e.result,c.member_id,e.request_hash
                  FROM events e LEFT JOIN credentials c ON c.id=e.credential_id
                  WHERE e.action IN ({','.join('?' for _ in ACTIONS)}) ORDER BY e.rowid'''
        params = tuple(codes.ACTION[name] for name in ACTIONS)
        for event, code, actor, obj, at, receipt, signer, fingerprint in self.db.execute(sql, params):
            action = codes.ACTIONS[code]
            data = json.loads(receipt)
            if actor is not None:
                require(signer == actor and data['event_id'] == event and data['at'] == at, 'receipt identity')
            require(0 < at < 253402300800000, 'event timestamp')
            if action in ('claim-ubi', 'gift', 'open-budget', 'close-budget'):
                fields = {'claim-ubi': ('amount_g',), 'gift': ('member_id', 'amount_g'),
                          'open-budget': ('title', 'reviewer_id', 'amount_g'), 'close-budget': ('budget_id',)}
                require(fingerprint == store.request_digest({k: data[k] for k in fields[action]}), 'funds request')
            if action == 'set-duty':
                require(obj == DUTIES.get(data['duty']), 'duty reference')
                obj = data['duty']
                request = dict(duty=obj, member_id=data['member_id'])
                require(actor == self.duties['admin'] and obj in self.duties and data['duty'] == obj and
                        data['member_id'] in self.members and data['previous_member_id'] == self.duties[obj] and
                        data['member_id'] != self.duties[obj] and fingerprint == store.request_digest(request),
                        'duty transfer')
                self.duties[obj] = data['member_id']
            elif action in ('invite', 'revoke-invite'):
                contact = action == 'revoke-invite' and self.db.execute('''SELECT 1 FROM letters_of_introduction l
                    JOIN invites i ON i.id=l.invitation WHERE l.admission=0 AND i.id=? AND i.issuer=?''',
                    (obj, actor)).fetchone()
                require((actor == self.duties['invite'] or contact) and obj == data['invite_id'], 'invitation authority')
            elif action in DECISIONS:
                self.restrictions.review(event, action, actor, obj, at, data, fingerprint)
            elif action in PROMISES:
                self.event = event
                self.as_of = max(self.as_of, at)
                self.promises.apply(event, action, actor, obj, at, data, fingerprint)
            else:
                yield event, action, actor, obj, at, data, False

    def run(self):
        for event, action, actor, obj, at, data, immediate in self.receipts():
            self.event = event
            self.as_of = max(self.as_of, at)
            if action in TRADES:
                self.restrictions.check_trade(actor, at)
            self.other(action, actor, obj, data, at)
        require(not self.seed_due, 'missing seed fund')
        self.restrictions.check_exhausted()
        self.promises.finish()
        extra = next(self.rows, None)
        if extra is not None:
            raise AuditError(f'unexpected transfer {extra[0]}')
        actual = {key: (codes.ACCOUNT[kind], owner) for key, kind, owner in self.db.execute('SELECT id,kind,owner FROM accounts')}
        require(actual == self.accounts, 'account kind or owner')
        require(self.balances[store.ISSUANCE] == -self.issued and
                sum(n for key, n in self.balances.items() if key != store.ISSUANCE) == self.issued, 'net issuance')
        self.check_escrows()

    def other(self, action, actor, obj, data, at):
        event = self.event
        if action == 'seed-fund':
            require(obj == store.PUBLIC_FUND and self.seq == 0 and at == self.created_at and
                    data['amount_g'] == self.seed_due > 0, 'seed fund commitment')
            self.move('seed_fund', obj, store.ISSUANCE, obj, data['amount_g'])
            self.seed_due = 0
        elif action == 'join':
            require(actor == obj == data['member_id'] and self.grant == data['grant_g'], 'member grant')
            self.open(actor, 'wallet', actor)
            self.members.add(actor)
            self.move('grant', actor, store.ISSUANCE, actor, self.grant)
            self.entitlements[actor] = Entitlement(self.grant, at, *self.income_policy)
        elif action == 'claim-ubi':
            require(actor == obj, 'claim recipient')
            self.move('ubi', event, store.ISSUANCE, actor, data['amount_g'])
            self.entitlements[actor].claim(at, data['amount_g'])
        elif action == 'gift':
            require(obj == data['member_id'], 'gift recipient')
            self.move('gift', event, actor, obj, data['amount_g'])
            self.entitlements[actor].give(at, data['amount_g'])
            self.entitlements[obj].change(at, data['amount_g'])
        elif action == 'open-budget':
            require(event == obj == data['budget_id'], 'budget reference')
            require(actor == self.duties['budget'] and actor != data['reviewer_id'] and
                    data['reviewer_id'] in self.members, 'budget authorizer')
            self.budgets[obj] = dict(budget_id=obj, authorizer_id=actor, reviewer_id=data['reviewer_id'],
                                     title=data['title'])
            self.open(obj, 'budget')
            self.move('allocate', obj, store.PUBLIC_FUND, obj, data['amount_g'])
        elif action == 'close-budget':
            account = obj
            require(obj in self.budgets and actor == self.duties['budget'], 'budget authorizer')
            require(obj == data['budget_id'] and
                    self.balances[account] == data['released_g'], 'budget release')
            self.closed_budgets.add(account)
            if data['released_g']:
                self.move('release_budget', obj, account, store.PUBLIC_FUND, data['released_g'])

    def check_escrows(self):
        self.owned, self.associated, self.reserved = Counter(), Counter(), Counter()
        require(self.members == {m for m, in self.db.execute('SELECT id FROM members')}, 'member wallets')
        budgets = self.db.execute('SELECT budget_id,reviewer_id,title FROM budgets')
        require({k: (v['reviewer_id'], v['title']) for k, v in self.budgets.items()} ==
                {k: (reviewer, title) for k, reviewer, title in budgets}, 'budget mandate')
        require(all(not self.balances[b] for b in self.closed_budgets), 'closed budget')
        require(self.public_in == self.balances[store.PUBLIC_FUND] + sum(self.balances[b] for b in self.budgets), 'public funds')
        for account, (kind, owner) in self.accounts.items():
            if owner is not None:
                self.owned[owner] += self.balances[account]
            if kind == 'promise':
                self.associated[owner] += self.balances[account]
                self.reserved[owner] += self.balances[account]


def check_credentials(db):
    """Reconstruct key purpose and revocations, including consumed recovery keys."""
    node, guild = db.execute('SELECT node_id,guild_id FROM genesis').fetchone()
    keys = {key: (owner, codes.CREDENTIAL[purpose], revoked, handle) for key, owner, purpose, revoked, handle in db.execute(
        'SELECT id,member_id,purpose,revoked_at,key_hash FROM credentials')}
    expected = {}
    current = {}
    for actor, signer, action, obj, at, fingerprint, receipt in db.execute('''
            SELECT actor,credential_id,action,object_id,created_at,request_hash,result FROM events
            WHERE actor IS NOT NULL ORDER BY rowid'''):
        action = codes.ACTIONS[action]
        login, offline = (actor, 'login'), (actor, 'recovery')
        if action == 'join':
            require(login not in current, 'duplicate login')
            current[login] = signer
            expected[signer] = (*login, None)
            continue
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


def verify(db):
    """Caller holds one read snapshot (sqlite3.Row). Return only net issuance."""
    require(db.in_transaction, 'audit needs a snapshot')
    replay = Replay(db)
    try:
        replay.run()
        check_credentials(db)
    except AuditError:
        raise
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError, store.Problem):
        raise AuditError(f'invalid financial record after transfer {replay.seq}') from None

    # Production projections are observations only. Never feed them into replay.
    for account in replay.accounts:
        require(store.balance(db, account) == replay.balances[account], 'account projection')
    budgeted = sum(replay.balances[key] for key in replay.budgets)
    require(store.budget_balance(db) == budgeted, 'budget projection')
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
        replay.entitlements[member].check(replay.as_of, available, status)
    return replay.issued
