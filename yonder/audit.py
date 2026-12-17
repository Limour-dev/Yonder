"""Read-only reconciliation of the current trial ledger, not a repair tool."""

from collections import Counter, defaultdict, deque
from dataclasses import dataclass
import json

from . import fund, income, store
from .audit_checks import AuditError, require
from .audit_disputes import Disputes, check_vote_request
from .audit_eligibility import Eligibility, check_contract_request
from .audit_execution import Execution
from .audit_restrictions import DECISIONS, TRADES, Restrictions
from .common import DISPUTE_ACTIONS, deadline_after, digest, encode
from .outages import tick, validate


# Financial events, including those that can have zero postings. Don't load
# unrelated receipts (e.g. messages or memory writes) into the auditor.
TASK_ACTIONS = ('post', 'sponsor', 'decline-priority', 'cancel', 'expire-task', 'take', 'extend', 'proxy-extend',
                'abandon', 'timeout', 'submit', 'proxy-submit', 'accept', 'review-expired',
                'award-dispute', 'fallback-dispute', 'delegate', 'revoke-delegation', *DISPUTE_ACTIONS)
ACTIONS = TASK_ACTIONS + DECISIONS + (
    'seed-fund', 'join', 'claim-ubi', 'gift', 'open-budget', 'close-budget',
    'set-duty', 'invite', 'revoke-invite',
    'volunteer-jury', 'withdraw-jury',
    'post-bounty', 'enter-bounty', 'reject-entry', 'award-bounty', 'cancel-bounty', 'expire-bounty',
    'rent-memory', 'bid-name', 'award-name', 'renew-name')


@dataclass
class Funding:
    publisher: str
    source: str
    amount: int
    parent: str | None
    official: dict | None
    review_seconds: int
    fallback_seconds: int
    deposit: int
    duration_seconds: int
    extension_seconds: int
    open_until: str
    execution_until: str
    delegable: bool = False
    subcontract: bool = False
    penalty: bool = False
    panel: dict | None = None
    eligibility: Eligibility | None = None
    submitted_at: str | None = None
    review_until: str | None = None
    version: int = 0

    @property
    def fallback(self):
        return self.amount, 0


@dataclass
class Bounty:
    publisher: str
    reward: int
    entry_until: str
    review_until: str
    last_at: str
    pending: deque


def check_bounty_request(db, action, data, fingerprint):
    # Reconstruct the signed input locally, never retain private bodies in the queue.
    bounty = data['bounty_id']
    request = dict(bounty_id=bounty)
    if action == 'post-bounty':
        request = dict(db.execute('SELECT title,criteria,reward_g FROM bounties WHERE bounty_id=?',
                                  (bounty,)).fetchone())
    elif action == 'enter-bounty':
        row = db.execute('SELECT body FROM bounty_entries WHERE entry_id=?', (data['entry_id'],)).fetchone()
        require(row is not None, 'bounty entry')
        request['body'] = row[0]
    elif action in ('reject-entry', 'award-bounty'):
        request['entry_id'] = data['entry_id']
        if action == 'reject-entry':
            request['body'] = data['body']
            require(isinstance(data['body'], str) and data['body'].strip(), 'bounty rejection')
    require(fingerprint == digest(encode(request).decode()), 'bounty request')


class Replay:
    """Consume raw postings in seq order, in lockstep with independent receipt expectations."""

    def __init__(self, db):
        self.db = db
        self.rows = db.execute('''SELECT seq,event_id,kind,reference,source,destination,amount_g
                                  FROM transfers ORDER BY seq''')
        self.seq = 0
        self.accounts = {key: (key, None) for key in ('issuance', 'public_fund', 'name_fees', 'memory_fees')}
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
        self.bids = {}
        self.open_bounties = {}  # bounty -> Bounty reconstructed from receipts
        self.entries = db.execute('SELECT seq,entry_id,bounty_id,author FROM bounty_entries ORDER BY seq')
        self.budgets = {}
        self.closed_budgets = set()
        self.stakes = {}
        self.volunteers = set()
        self.sponsors = defaultdict(list)
        self.extras = defaultdict(list)  # every contribution and penalty in posting order
        self.active = {}  # task -> unclosed attempt
        self.execution = Execution(db)
        self.disputes = Disputes(db)
        self.ends = {}
        self.commitments = defaultdict(Counter)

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
        require(source == 'issuance' or self.balances[source] >= value, 'overdraft', seq)
        require((event, actual_kind, reference, source, destination, value) == (self.event, kind, ref, src, dst, amount),
                'receipt mismatch', seq)
        self.seq = seq
        self.balances[source] -= value
        self.balances[destination] += value
        if kind in ('seed_fund', 'treasury'):
            self.public_in += amount
        if src == 'issuance':
            self.issued += amount
            require(self.issued <= store.MAX_G, 'issuance limit', seq)

    def receipts(self):
        # In this schema successful writes append events under one writer lock.
        # Use append order even for zero-release budget closures and clock ties;
        # transfer order itself is always checked against the explicit seq.
        sql = f'''SELECT e.id,e.action,e.actor,e.object_id,e.created_at,e.result,c.member_id,e.request_hash
                  FROM events e LEFT JOIN credentials c ON c.id=e.credential_id
                  WHERE e.action IN ({','.join('?' for _ in ACTIONS)}) ORDER BY e.rowid'''
        award = None
        for event, action, actor, obj, at, receipt, signer, fingerprint in self.db.execute(sql, ACTIONS):
            data = json.loads(receipt)
            if actor is not None:
                require(signer == actor and data['event_id'] == event and data['at'] == at, 'receipt identity')
            if action == 'take':
                funding = self.stakes[data['task_id']]
                request = dict(task_id=data['task_id'], version=funding.version)
                check_contract_request(action, funding, request, fingerprint)
            elif action in ('cancel', 'sponsor', 'decline-priority'):
                request = dict(task_id=obj, version=self.stakes[obj].version)
                if action == 'sponsor':
                    request['amount_g'] = data['amount_g']
                require(fingerprint == digest(encode(request).decode()), 'open contract request')
            elif action in ('delegate', 'revoke-delegation', 'proxy-extend', 'proxy-submit', 'extend', 'submit', 'abandon'):
                self.execution.check_request(action, data, fingerprint)
            elif action == 'accept':
                require(fingerprint == digest(encode({'attempt_id': obj}).decode()), 'payment request')
            elif action == 'vote':
                check_vote_request(self.db, event, data, fingerprint)
            elif action in ('propose', 'settle'):
                link = 'after_id' if action == 'propose' else 'offer_id'
                request = {'attempt_id': obj, link: data[link], 'publisher_refund_g': data['publisher_refund_g']}
                if data['license_items']:
                    request['license_items'] = data['license_items']
                require(fingerprint == digest(encode(request).decode()), 'negotiation request')
            bounty_action = action.endswith('-bounty') or action == 'reject-entry'
            if bounty_action and action != 'expire-bounty':
                check_bounty_request(self.db, action, data, fingerprint)
            if action in TASK_ACTIONS or action in DECISIONS or action in TRADES or bounty_action:
                require(at.endswith('+00:00') and deadline_after(at, 0) == at, 'event timestamp')
            if action in TASK_ACTIONS and action not in ('accept', 'settle', 'award-dispute'):
                if action != 'vote' or award is None:
                    require('license' not in data, 'unearned license')
            # Immediate release inserts the system award just before the decisive
            # signed vote, within one transaction. Check both before moving money.
            if award is not None:
                _, _, _, attempt, awarded_at, result, _ = award
                require(action == 'vote' and at == awarded_at and obj == attempt and
                        result.items() <= data.items(), 'award vote pair')
                require(result.get('license') == data.get('license'), 'award vote license')
                yield event, action, actor, obj, at, data, True
                yield award
                award = None
            elif action in ('volunteer-jury', 'withdraw-jury'):
                willing = action == 'volunteer-jury'
                require(obj == actor and actor in self.members and (actor in self.volunteers) != willing and
                        data['volunteering'] is willing and fingerprint == digest('{}'), 'jury consent')
                if willing:
                    self.volunteers.add(actor)
                else:
                    self.volunteers.remove(actor)
            elif action == 'set-duty':
                request = dict(duty=obj, member_id=data['member_id'])
                require(actor == self.duties['admin'] and obj in self.duties and data['duty'] == obj and
                        data['member_id'] in self.members and data['previous_member_id'] == self.duties[obj] and
                        data['member_id'] != self.duties[obj] and fingerprint == digest(encode(request).decode()),
                        'duty transfer')
                self.duties[obj] = data['member_id']
            elif action in ('invite', 'revoke-invite'):
                require(actor == self.duties['invite'] and obj == data['invite_id'], 'invitation authority')
            elif action in DECISIONS:
                self.restrictions.review(event, action, actor, obj, at, data, fingerprint)
            elif action == 'award-dispute' and 'release_at' not in data:
                award = event, action, actor, obj, at, data, False
            else:
                yield event, action, actor, obj, at, data, False
        require(award is None, 'missing award vote')

    def run(self):
        for event, action, actor, obj, at, data, immediate in self.receipts():
            self.event = event
            self.as_of = max(self.as_of, at)
            if action in TRADES:
                self.restrictions.check_trade(actor, at)
            if action in TASK_ACTIONS:
                self.task(action, actor, obj, data, at, immediate)
            else:
                self.other(action, actor, obj, data, at)
        require(not self.seed_due, 'missing seed fund')
        self.restrictions.check_exhausted()
        self.disputes.finish(self.db)
        require(next(self.entries, None) is None, 'unexpected bounty entry')
        timers = {row[0]: tuple(row)[1:] for row in self.db.execute(
            'SELECT bounty_id,entry_until,review_until,last_at FROM bounty_timers')}
        require(timers == {key: (b.entry_until, b.review_until, b.last_at)
                           for key, b in self.open_bounties.items()}, 'bounty timers')
        extra = next(self.rows, None)
        if extra is not None:
            raise AuditError(f'unexpected transfer {extra[0]}')
        actual = {key: (kind, owner) for key, kind, owner in self.db.execute('SELECT id,kind,owner FROM accounts')}
        require(actual == self.accounts, 'account kind or owner')
        require(self.balances['issuance'] == -self.issued and
                sum(n for key, n in self.balances.items() if key != 'issuance') == self.issued, 'net issuance')
        self.execution.finish(self.db, self.active, self.stakes)
        self.check_escrows()

    def other(self, action, actor, obj, data, at):
        event = self.event
        if action == 'seed-fund':
            require(obj == 'public_fund' and self.seq == 0 and at == self.created_at and
                    data['amount_g'] == self.seed_due > 0, 'seed fund commitment')
            self.move('seed_fund', obj, 'issuance', obj, data['amount_g'])
            self.seed_due = 0
        elif action == 'join':
            require(actor == obj == data['member_id'] and self.grant == data['grant_g'], 'member grant')
            self.open('wallet:' + actor, 'wallet', actor)
            self.members.add(actor)
            self.move('grant', actor, 'issuance', 'wallet:' + actor, self.grant)
        elif action == 'claim-ubi':
            require(actor == obj, 'claim recipient')
            self.move('ubi', event, 'issuance', 'wallet:' + actor, data['amount_g'])
        elif action == 'gift':
            require(obj == data['member_id'], 'gift recipient')
            self.move('gift', event, 'wallet:' + actor, 'wallet:' + obj, data['amount_g'])
        elif action == 'open-budget':
            require(event == obj == data['budget_id'], 'budget reference')
            require(actor == self.duties['budget'] and actor != data['reviewer_id'] and
                    data['reviewer_id'] in self.members, 'budget authorizer')
            self.budgets[obj] = dict(budget_id=obj, authorizer_id=actor, reviewer_id=data['reviewer_id'],
                                     title=data['title'])
            self.open('budget:' + obj, 'budget')
            self.move('allocate', obj, 'public_fund', 'budget:' + obj, data['amount_g'])
        elif action == 'close-budget':
            account = 'budget:' + obj
            require(obj in self.budgets and actor == self.duties['budget'], 'budget authorizer')
            require(obj == data['budget_id'] and
                    self.balances[account] == data['released_g'], 'budget release')
            self.closed_budgets.add(account)
            if data['released_g']:
                self.move('release_budget', obj, account, 'public_fund', data['released_g'])
        elif action == 'rent-memory':
            require(event == obj == data['lease_id'], 'memory lease')
            self.move('memory_rent', event, 'wallet:' + actor, 'memory_fees', data['price_g'])
        elif action == 'bid-name':
            amount = data['amount_g']
            require(obj == data['auction_id'], 'auction reference')
            self.open('bid:' + event, 'bid', actor)
            self.move('name_bid', event, 'wallet:' + actor, 'bid:' + event, amount)
            if obj in self.bids:
                bid, owner, previous, closes = self.bids[obj]
                require(amount > previous, 'bid amount')
                self.move('name_refund', bid, 'bid:' + bid, 'wallet:' + owner, previous)
            else:
                closes = deadline_after(tick(self.db, at), 86400)
            require(tick(self.db, at) < closes == data['closes_at'], 'auction deadline')
            self.bids[obj] = event, actor, amount, closes
        elif action == 'award-name':
            bid, owner, amount, closes = self.bids.pop(obj)
            require(tick(self.db, at) >= closes, 'premature award')
            require((bid, owner, amount) == (data['bid_id'], data['member_id'], data['name_lease']['price_g']),
                    'winning bid')
            self.move('name_rent', event, 'bid:' + bid, 'name_fees', amount)
        elif action == 'renew-name':
            lease = data['name_lease']
            require(lease['lease_id'] == event, 'name lease')
            if lease['price_g']:
                self.move('name_rent', event, 'wallet:' + actor, 'name_fees', lease['price_g'])
        else:
            self.bounty(action, actor, obj, data, at)

    def bounty(self, action, actor, obj, data, at):
        timer = tick(self.db, at)
        bounty = data['bounty_id']
        pool = 'bounty:' + bounty
        if action != 'award-bounty':
            require('license' not in data and 'winner_id' not in data, 'unearned bounty license')
        if action == 'post-bounty':
            publisher, reward = self.db.execute('SELECT publisher,reward_g FROM bounties WHERE bounty_id=?',
                                                (bounty,)).fetchone()
            require(obj == bounty == self.event and actor == publisher and data['state'] == 'open' and
                    reward == data['reward_g'], 'bounty funding')
            self.open(pool, 'reward', actor)
            self.move('bounty_fund', bounty, 'wallet:' + actor, pool, reward)
            cutoff = deadline_after(timer, 14 * 86400)
            end = deadline_after(timer, 17 * 86400)
            require(data.get('terms') == dict(rules='bounty-v1', entry_until=cutoff, review_until=end,
                                              review='fifo_single_award', unawarded='refund_publisher',
                                              rights='nonexclusive_use_of_paid_entry_by_publisher'), 'bounty terms')
            self.open_bounties[bounty] = Bounty(publisher, reward, cutoff, end, at, deque())
            return

        require(bounty in self.open_bounties, 'inactive bounty')
        current = self.open_bounties[bounty]
        publisher, reward, pending = current.publisher, current.reward, current.pending
        if action == 'expire-bounty':
            require(actor is None and obj == bounty and timer >= current.review_until and
                    data == dict(bounty_id=bounty, refund_g=reward, state='expired',
                                 review_until=current.review_until), 'bounty expiry')
            self.move('bounty_refund', bounty, pool, 'wallet:' + publisher, reward)
            del self.open_bounties[bounty]
            return
        require(current.last_at <= at and timer < current.review_until, 'bounty review window')
        current.last_at = at
        if action == 'enter-bounty':
            require(timer < current.entry_until, 'bounty entry window')
            # Match the global sequence to append order, including entries never reviewed.
            row = next(self.entries, None)
            require(obj == bounty and actor != publisher and 'wallet:' + actor in self.accounts and
                    data['entry_id'] == self.event and type(data['seq']) is int and data['seq'] > 0 and
                    row is not None and tuple(row) == (data['seq'], self.event, bounty, actor), 'bounty entry')
            pending.append((self.event, actor))
            return

        require(actor == publisher, 'bounty publisher')
        if action == 'cancel-bounty':
            require(obj == bounty and not pending and data['state'] == 'cancelled' and
                    reward == data['refund_g'], 'bounty refund')
            self.move('bounty_refund', bounty, pool, 'wallet:' + publisher, reward)
        else:
            require(pending and pending[0][0] == data['entry_id'], 'bounty head')
            entry, author = pending.popleft()
            if action == 'reject-entry':
                require(obj == entry, 'bounty rejection')
                return
            require(obj == bounty and data['state'] == 'awarded' and author == data['winner_id'] and
                    reward == data['reward_g'], 'bounty award')
            require(data.get('license') == dict(beneficiary_id=publisher, entry_id=entry,
                                                rights='nonexclusive_use', basis='bounty_pay',
                                                event_id=self.event, effective_at=at), 'bounty license')
            self.move('bounty_pay', bounty, pool, 'wallet:' + author, reward)
        del self.open_bounties[bounty]

    def open_version(self, task, data, at):
        # Check each version when created, including those skipped by the next
        # taker. A priority decline or full deposit return adds no money.
        funding = self.stakes[task]
        funding.version += 1
        require(data['state'] == 'open' and data['version'] == funding.version, 'contract version', self.seq)
        reward, deposit, parent, raw = self.db.execute('''SELECT reward_g,deposit_g,parent_attempt_id,terms
            FROM contracts WHERE task_id=? AND version=?''', (task, funding.version)).fetchone()
        terms = json.loads(raw)
        require(reward == data['reward_g'] == self.balances['reward:' + task], 'escrow balance', self.seq)
        require(parent == funding.parent and terms.get('official') == funding.official and
                terms['dispute']['max_publisher_refund_g'] == funding.amount, 'contract origin', self.seq)
        expected = dict(rule='paid-delivery-v1', rights='nonexclusive_use',
                        beneficiary_kind='guild' if funding.official else 'member',
                        beneficiary_id=self.guild if funding.official else funding.publisher,
                        before_payment='verification_and_evidence_only', full_performance='whole_delivery',
                        settlement_or_partial='listed_items_only', publication_and_sublicense=False)
        require(encode(terms.get('license_rule')) == encode(expected), 'license terms')
        require(type(funding.deposit) is int and deposit == funding.deposit and
                all(type(terms[k]) is int and type(value) is int and terms[k] == value > 0 for k, value in
                    [('duration_seconds', funding.duration_seconds), ('extension_seconds', funding.extension_seconds)]),
                'execution terms', self.seq)
        if funding.version == 1:
            funding.penalty = terms.get('penalty', False)
        rule = 'adjudicated_v1' if funding.penalty else 'refund_without_fault_v1'
        require(type(funding.penalty) is bool and terms.get('penalty', False) is funding.penalty and
                terms.get('non_delivery') == rule, 'non-delivery terms')
        require(terms['window_rule'] == 'exclusive-window-v1' and terms['attempt_limit_seconds'] == 604800 and
                max(funding.duration_seconds, funding.extension_seconds) <= 604800 and
                terms['open_until'] == funding.open_until and terms['execution_until'] == funding.execution_until,
                'execution windows')
        require(0 < terms['review_seconds'] == funding.review_seconds <= 259200, 'review period', self.seq)
        dispute = terms['dispute']
        require(type(funding.fallback_seconds) is int and 0 < terms['fallback_seconds'] == funding.fallback_seconds <= 259200 and
                dispute['allocation_rule'] == 'dispute-sources-v1' and
                (dispute['fallback_refund_g'], dispute['fallback_treasury_g']) == funding.fallback,
                'fallback terms', self.seq)
        if funding.version == 1:
            funding.panel = dict(draw='volunteer-pool-v1', appeal_seconds=172800, vote='whole-delivery-v1')
            funding.subcontract = terms['allow_subcontract']
            target = terms.get('member_filter', {}).get('target_member_id')
            ready = len(self.disputes.eligible(task, self.volunteers) - {target}) >= 3
            if funding.official or funding.penalty:
                require(ready, 'public jury at post')
            else:
                require(data['jury_ready'] is ready, 'tree jury at post')
            funding.eligibility = Eligibility.published(self.db, funding, data, terms, self.members)
            funding.delegable = not funding.official and funding.eligibility.unfiltered
        funding.eligibility.check_version(terms, at)
        require(terms['allow_subcontract'] is funding.subcontract and type(funding.subcontract) is bool,
                'subcontract terms', self.seq)
        sponsors = self.sponsors.get(task, ())
        require(terms.get('sponsorship_count', 0) == len(sponsors) and
                terms.get('sponsored_g', 0) == sum(g for _, _, g in sponsors), 'sponsorship terms', self.seq)
        require(terms.get('arbitration') == funding.panel, 'arbitration terms', self.seq)

    def working_attempt(self, obj):
        task, = self.db.execute('SELECT task_id FROM attempts WHERE id=?', (obj,)).fetchone()
        require(task in self.active and not self.active[task].claim and self.active[task].id == obj and
                self.stakes[task].review_until is None, 'inactive attempt')
        return self.active[task], self.stakes[task]

    def cancel(self, task, data, at, refund_to):
        funding = self.stakes[task]
        require(data['state'] == 'cancelled' and data['version'] == funding.version and
                data['publisher_refund_g'] == funding.amount and self.db.execute(
                    'SELECT 1 FROM tasks WHERE id=? AND cancelled_at=?', (task, at)).fetchone(), 'cancellation')
        pool = 'reward:' + task
        self.move('return', pool, pool, refund_to, funding.amount)
        self.return_extras(task, pool)
        self.ends[task] = 'cancelled', None, None

    def return_extras(self, task, pool):
        for kind, ref, owner, amount in self.extras[task]:
            self.move(kind, ref, pool, 'wallet:' + owner, amount)

    def task(self, action, actor, obj, data, at, immediate):
        timer = tick(self.db, at)
        if action == 'delegate':
            attempt, funding = self.working_attempt(data['attempt_id'])
            self.execution.grant(obj, actor, data, attempt, funding, self.accounts)
            task = self.db.execute('SELECT task_id FROM attempts WHERE id=?', (attempt.id,)).fetchone()[0]
            self.disputes.participate(task, data['agent_id'])
            return
        if action == 'revoke-delegation':
            self.execution.close_grant(action, obj, actor, data)
            return
        task = data['task_id']
        pool = 'reward:' + task
        if action == 'post':
            publisher, root = self.db.execute('SELECT publisher,root_task_id FROM tasks WHERE id=?', (task,)).fetchone()
            parent, official, reward = data['parent_attempt_id'], data.get('official'), data['reward_g']
            require(obj == task and actor == publisher, 'task funding')
            if parent is not None:
                attempt, origin = self.working_attempt(parent)
                require(official is None and origin.subcontract and attempt.worker == publisher, 'subcontract funding')
                origin_task = self.db.execute('SELECT task_id FROM attempts WHERE id=?', (parent,)).fetchone()[0]
                attempt.record_execution(timer)
            if official:
                budget = official['budget_id']
                source = 'budget:' + budget
                require(official == self.budgets[budget] and official['reviewer_id'] == actor and
                        source not in self.closed_budgets, 'budget mandate')
                self.open(pool, 'official_reward')
            else:
                source = 'wallet:' + publisher
                self.open(pool, 'reward', publisher)
            self.stakes[task] = Funding(publisher, source, reward, parent, official,
                                        data['review_seconds'], data['fallback_seconds'], data['deposit_g'],
                                        data['duration_seconds'], data['extension_seconds'],
                                        deadline_after(timer, 14 * 86400), deadline_after(timer, 30 * 86400))
            self.disputes.register(task, publisher, origin_task if parent else None, official)
            require(root == self.disputes.roots[task], 'task tree root')
            self.move('fund', task, source, pool, reward)
            self.open_version(task, data, timer)
            return

        funding = self.stakes[task]
        publisher, source, stake = funding.publisher, funding.source, funding.amount
        require(task not in self.ends, 'closed task')
        if action in ('take', 'sponsor', 'decline-priority', 'cancel'):
            require(timer < funding.open_until, 'closed waiting window')
        if action == 'decline-priority':
            require(obj == task and task not in self.active, 'priority reference')
            funding.eligibility.decline(actor, timer, data)
            self.open_version(task, data, timer)
            return
        if action == 'sponsor':
            amount = data['amount_g']
            require(not funding.parent and funding.eligibility.unfiltered and
                    len(self.sponsors[task]) < income.MAX_SPONSORSHIPS,
                    'sponsorship eligibility')
            require(obj == task and task not in self.active and self.db.execute('''SELECT 1 FROM sponsorships
                WHERE task_id=? AND version=? AND event_id=?''', (task, data['version'], self.event)).fetchone(),
                    'sponsorship reference')
            self.disputes.participate(task, actor)
            require(len(self.disputes.eligible(task, self.volunteers)) >= 3, 'public jury at sponsorship')
            self.move('sponsor', self.event, 'wallet:' + actor, pool, amount)
            self.sponsors[task].append((self.event, actor, amount))
            self.extras[task].append(('sponsor_refund', self.event, actor, amount))
            self.open_version(task, data, timer)
            return
        if action not in ('abandon', 'timeout'):
            require(data['version'] == funding.version, 'contract version', self.seq)
        refund_to = 'public_fund' if source in self.closed_budgets else source
        if action in ('cancel', 'expire-task'):
            if action == 'expire-task':
                require(actor is None and data['open_until'] == funding.open_until <= timer, 'task expiry')
            else:
                require(actor == publisher, 'cancellation')
            require(obj == task and task not in self.active and timer >= funding.eligibility.opened_at, 'cancellation')
            self.cancel(task, data, at, refund_to)
            return

        require(obj == data['attempt_id'], 'attempt reference')
        deposit = 'deposit:' + obj
        if action == 'take':
            require(task not in self.active and actor != publisher, 'attempt contract')
            funding.eligibility.check_worker(actor, timer)
            if funding.official:
                require(actor != funding.official['authorizer_id'], 'official worker')
            self.disputes.participate(task, actor)
            if funding.official or funding.penalty or self.sponsors.get(task):
                require(len(self.disputes.eligible(task, self.volunteers)) >= 3, 'public jury at take')
            else:
                require(data['jury_ready'] is (len(self.disputes.eligible(task, self.volunteers)) >= 3), 'tree jury at take')
            attempt = self.execution.take(data, actor, funding)
            attempt.receipt(data, 'working', self.balances[pool], funding.review_seconds)
            self.active[task] = attempt
            self.open(deposit, 'deposit', actor)
            self.move('lock', obj, 'wallet:' + actor, deposit, attempt.locked)
            return

        attempt = self.active[task]
        worker, locked = attempt.worker, attempt.locked
        require(obj == attempt.id and locked == self.balances[deposit], 'inactive or underfunded attempt')
        wallet = 'wallet:' + worker
        if action in ('submit', 'proxy-submit', 'extend', 'proxy-extend', 'timeout', 'abandon'):
            require(funding.review_until is None and not attempt.claim, 'execution after submission')
            if action != 'timeout':
                attempt.record_execution(timer)
        elif attempt.claim:
            require(action in ('vote', 'recuse', 'appeal', 'award-dispute', 'fallback-dispute'), 'penalty action')
        else:
            require(funding.review_until is not None, 'missing submission')
            require(at >= funding.submitted_at, 'review before submission')
        if action in ('proxy-submit', 'proxy-extend'):
            self.restrictions.check_trade(worker, at)
            self.execution.close_grant(action, obj, actor, data, worker)
        elif action in ('submit', 'extend'):
            require(actor == worker, 'execution actor')
        if action in ('submit', 'proxy-submit'):
            # A submission stops forfeiture but makes no posting.
            attempt.receipt(data, 'submitted', self.balances[pool], funding.review_seconds)
            funding.submitted_at = at
            funding.review_until = deadline_after(timer, funding.review_seconds)
            require(data['review_until'] == funding.review_until, 'submission record')
            return
        if action in ('extend', 'proxy-extend'):
            self.move('lock', obj + ':' + attempt.deadline, wallet, deposit, locked)
            self.execution.extend(attempt, data, funding, self.seq)
            attempt.receipt(data, 'working', self.balances[pool], funding.review_seconds)
            return
        if action in ('timeout', 'abandon'):
            ended = self.execution.end(attempt, action, actor, data, timer, funding)
            if attempt.claim:
                require(data['version'] == funding.version and data['at'] == at and data['event_id'] == self.event,
                        'penalty opening')
                self.disputes.member(action, actor, data, funding, worker, False, self.volunteers, attempt.claim)
                return
        if action in ('accept', 'dispute'):
            require(timer < funding.review_until, 'review deadline')
        if action == 'review-expired':
            require(actor is None and data['event_id'] == self.event and data['at'] == at and
                    data['review_until'] == funding.review_until <= timer, 'automatic review expiry')
        if action in DISPUTE_ACTIONS or action == 'review-expired':
            self.disputes.member(action, actor, data, funding, worker, immediate, self.volunteers)
            if action in ('propose', 'settle'):
                # Even a superseded proposal is returned verbatim on a retry.
                split = data['worker_reward_g'], data['treasury_g'], data['total_deposit_g']
                require(all(type(n) is int for n in split) and
                        split == (stake - data['publisher_refund_g'], 0, locked) and
                        data.get('extras_refund_g', 0) == self.balances[pool] - stake, 'offer split')
            if action != 'settle':
                return
        elif action in ('award-dispute', 'fallback-dispute'):
            require(data['closing_event_id'] == self.event and (attempt.claim or data['state'] == 'completed'),
                    'dispute closure')
            self.disputes.release(action, data, timer, funding)
        else:
            require(obj not in self.disputes.active, 'payment during dispute')
            if action == 'accept':
                attempt.receipt(data, 'completed', self.balances[pool], funding.review_seconds)
        del self.active[task]
        if attempt.claim or action in ('timeout', 'abandon'):
            deduction = 0
            require('license' not in data, 'unearned license')
            if attempt.claim:
                ended = data.get('release_at', timer)
                deduction = data.get('verdict', {}).get('deduction_g', 0)
                require(data['state'] == data['reopening']['state'] and data['reopening']['task_id'] == task,
                        'penalty exit')
                data = data['reopening']
            self.execution.reopen(attempt, data, timer, funding, ended, deduction)
            if data['refund_g']:
                self.move('return', obj, deposit, wallet, data['refund_g'])
            if data['forfeit_g']:
                self.move('forfeit', obj, deposit, pool, deduction)
                self.extras[task].append(('forfeit_refund', obj, worker, deduction))
            if data['state'] == 'cancelled':
                self.cancel(task, data, at, refund_to)
                return
            self.open_version(task, data, timer)
            return

        if action == 'accept':
            require(actor == publisher, 'acceptance')
            refund, treasury, payment = 0, 0, data.get('worker_reward_g', data['reward_g'])
        else:
            refund, treasury, payment = data['publisher_refund_g'], data['treasury_g'], data['worker_reward_g']
        by_source = (action in ('settle', 'fallback-dispute') or
                     (action == 'award-dispute' and data['verdict']['performance'] != 'full'))
        extras = sum(entry[3] for entry in self.extras[task]) if by_source else 0
        if not by_source:
            own = 0
            for kind, ref, owner, amount in self.extras[task]:
                if kind == 'forfeit_refund' and worker == owner:
                    self.move(kind, ref, pool, wallet, amount)
                    own += amount
            require(data.get('own_forfeit_refund_g', 0) == own, 'own forfeit refund')
        require(0 <= refund <= stake and treasury == 0 and data.get('extras_refund_g', 0) == extras and
                refund + extras + payment == self.balances[pool] and locked == data['total_deposit_g'],
                'settlement split')
        if refund:
            self.move('return', pool, pool, refund_to, refund)
        if extras:
            self.return_extras(task, pool)
        if payment:
            self.move('pay', task, pool, wallet, payment)
            if action == 'settle':
                items = data['license_items']
            elif action == 'award-dispute':
                items = data['verdict']['license_items']
            else:
                items = []
            grant = dict(beneficiary_kind='guild' if funding.official else 'member',
                         beneficiary_id=self.guild if funding.official else publisher,
                         task_id=task, version=funding.version, attempt_id=obj, rights='nonexclusive_use',
                         scope='listed_items_only' if by_source else 'whole_delivery', license_items=items,
                         basis=action, event_id=self.event, effective_at=at)
            require(encode(data.get('license')) == encode(grant), 'delivery license')
        else:
            require('license' not in data, 'unearned license')
        self.move('return', obj, deposit, wallet, locked)
        self.ends[task] = 'completed', obj, at
        if source.startswith('budget:'):
            self.commitments[source.removeprefix('budget:')]['spent_g'] += stake - refund

    def check_escrows(self):
        # Build ownership from what is still held, not a second copy of income.CHANGES.
        self.owned = Counter()
        self.reserved = Counter()
        self.associated = Counter()
        members = {m for m, in self.db.execute('SELECT id FROM members')}
        require(self.members == members, 'member wallets')
        for table, expected in [('contracts', sum(f.version for f in self.stakes.values())),
                                ('sponsorships', sum(map(len, self.sponsors.values()))),
                                ('bounties', sum(key.startswith('bounty:') for key in self.accounts))]:
            require(self.db.execute(f'SELECT count(*) FROM {table}').fetchone()[0] == expected, table + ' count')
        budgets = self.db.execute('SELECT budget_id,reviewer_id,title FROM budgets')
        require({k: (v['reviewer_id'], v['title']) for k, v in self.budgets.items()} ==
                {k: (reviewer, title) for k, reviewer, title in budgets}, 'budget mandate')
        require(all(not self.balances[b] for b in self.closed_budgets), 'closed budget')
        bids = {a: (b, m, n, end) for a, b, m, n, end in self.db.execute(
            'SELECT auction_id,bid_id,member_id,amount_g,closes_at FROM name_bids')}
        require(bids == self.bids, 'outstanding bids')
        held = {'bid:' + b: n for b, _, n, _ in bids.values()}
        sql = '''SELECT t.id,t.state,t.current_attempt,t.completed_at,t.version,c.reward_g,t.open_until
                 FROM tasks t JOIN contracts c ON t.id=c.task_id AND t.version=c.version'''
        for task, state, current, completed, version, reward, open_until in self.db.execute(sql):
            funding = self.stakes[task]
            require(version == funding.version, 'current contract version')
            require(open_until == funding.open_until, 'waiting timer')
            if task in self.ends:
                require((state, current, completed) == self.ends[task], 'terminal task')
                continue
            if task in self.active:
                expected = 'submitted' if funding.review_until or self.active[task].claim else 'working'
                require(state == expected and current == self.active[task].id, 'active task')
            else:
                require(state == 'open', 'open task')
            held['reward:' + task] = reward
            if funding.source.startswith('budget:'):
                self.commitments[funding.source.removeprefix('budget:')]['escrow_g'] += funding.amount
            else:
                self.owned[funding.publisher] += funding.amount
            for kind, _, owner, amount in self.extras[task]:
                if kind == 'sponsor_refund':
                    self.reserved[owner] += amount
                self.owned[owner] += amount
        public = self.balances['public_fund']
        for budget in self.budgets:
            public += self.balances['budget:' + budget] + sum(self.commitments[budget].values())
        require(public == self.public_in, 'public funds')
        for attempt in self.active.values():
            held['deposit:' + attempt.id] = attempt.locked
        for bounty, current in self.open_bounties.items():
            held['bounty:' + bounty] = current.reward
        for key, (kind, owner) in self.accounts.items():
            amount = self.balances[key]
            if kind in ('reward', 'official_reward', 'deposit', 'bid'):
                require(amount == held.get(key, 0), 'escrow balance')
                if owner:
                    self.associated[owner] += amount
            if kind in ('wallet', 'bid', 'deposit') or key.startswith('bounty:'):
                self.owned[owner] += amount


def check_credentials(db):
    """Reconstruct key purpose and revocations, including consumed recovery keys."""
    node, guild = db.execute('SELECT node_id,guild_id FROM genesis').fetchone()
    keys = {key: (owner, purpose, revoked, handle) for key, owner, purpose, revoked, handle in db.execute(
        'SELECT id,member_id,purpose,revoked_at,key_hash FROM credentials')}
    expected = {}
    current = {}
    for actor, signer, action, obj, at, fingerprint, receipt in db.execute('''
            SELECT actor,credential_id,action,object_id,created_at,request_hash,result FROM events
            WHERE actor IS NOT NULL ORDER BY rowid'''):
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
            request = dict(new_key_hash=keys[obj][3])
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
        require(fingerprint == digest(encode(request).decode()), 'credential request')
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
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError):
        raise AuditError(f'invalid financial record after transfer {replay.seq}') from None

    # Production projections are observations only. Never feed them into replay.
    for account in replay.accounts:
        require(store.balance(db, account) == replay.balances[account], 'account projection')
    budgeted = sum(replay.balances['budget:' + key] for key in replay.budgets)
    require(store.budget_balance(db) == budgeted, 'budget projection')
    for budget in replay.budgets:
        totals = replay.commitments[budget]
        require(fund.commitments(db, budget) == dict(escrow_g=totals['escrow_g'], spent_g=totals['spent_g']),
                'commitment projection')
    for member in replay.members:
        available = replay.balances['wallet:' + member]
        require(store.wallet(db, member) == dict(available_g=available, escrow_g=replay.associated[member]),
                'wallet projection')
        try:
            status = income.status(db, member, replay.as_of)
        except (ValueError, TypeError, OverflowError, store.Problem):
            raise AuditError('invalid ownership history') from None
        require(status['owned_g'] == replay.owned[member] and status['available_g'] == available and
                status['reserved_sponsorship_g'] == replay.reserved[member], 'ownership projection')
    return replay.issued
