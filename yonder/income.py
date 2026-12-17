"""Trial basic income: project unissued entitlements from immutable ledger events."""

from datetime import datetime, timedelta

from .store import Problem, balance, transfer

DAY_US = 86_400_000_000
MAX_SPONSORSHIPS = 16  # Keep a cancellation, including every refund, within one history page.

# Funding, deposits and bids move between the member's own accounts. Only actual
# spending changes ownership. The publisher never owns penalties or top-ups.
# A sponsor's contribution is reserved until the first take; thereafter it is
# spent, even across reopens. A cancelled contribution never leaves ownership.
CHANGES = '''
    WITH changes(seq,delta,claimed,reserved) AS (
        SELECT seq,amount_g,kind='ubi',0 FROM transfers
        WHERE destination='wallet:' || ?1 AND +kind IN ('grant','ubi','gift','pay','bounty_pay')
        UNION ALL
        SELECT t.seq,-t.amount_g,0,0 FROM transfers t
        WHERE t.source IN (SELECT id FROM accounts WHERE owner=?1)
          AND +t.kind IN ('gift','bounty_pay','forfeit','name_rent','memory_rent')
        UNION ALL
        -- Both pay and treasury can occur in one closing event. Charge the
        -- personal stake net of its refund once, not the whole reward pool.
        SELECT coalesce(p.seq,t.seq),coalesce(r.amount_g,0)-f.amount_g,0,0
        FROM transfers f
        LEFT JOIN transfers p ON p.kind='pay' AND p.reference=f.reference
        LEFT JOIN transfers t ON t.kind='treasury' AND t.reference=f.reference
        LEFT JOIN transfers r ON r.kind='return' AND r.reference=f.destination
        WHERE f.source='wallet:' || ?1 AND +f.kind='fund'
          AND (p.seq IS NOT NULL OR t.seq IS NOT NULL)
        UNION ALL
        SELECT max(s.seq,coalesce(l.seq,0)),iif(l.seq IS NULL,0,-s.amount_g),0,
               iif(l.seq IS NULL,s.amount_g,0)
        FROM transfers s JOIN events e ON e.id=s.event_id
        JOIN tasks t ON t.id=e.object_id AND t.state!='cancelled'
        LEFT JOIN transfers l ON l.kind='lock' AND l.reference=(
            SELECT id FROM attempts WHERE task_id=t.id ORDER BY version LIMIT 1)
        WHERE s.source='wallet:' || ?1 AND +s.kind='sponsor'
    )
    SELECT e.created_at,c.delta,c.claimed,c.reserved FROM changes c
    JOIN transfers t ON t.seq=c.seq JOIN events e ON e.id=t.event_id ORDER BY c.seq
'''


def status(db, actor, now):
    policy = dict(db.execute('''SELECT daily_g,unclaimed_cap_g,asset_limit_g,gift_threshold_g,
                                      created_at effective_at FROM genesis''').fetchone())
    cap, limit = policy['unclaimed_cap_g'], policy['asset_limit_g']
    owned = pending = reserved = 0
    previous = None

    def accrue(end):
        nonlocal pending, previous
        instant = datetime.fromisoformat(end)
        if previous is not None:
            # Never move the accrual cursor backwards on a server clock correction.
            instant = max(previous, instant)
            elapsed = (instant - previous) // timedelta(microseconds=1)
            room = min(cap, limit - owned) * DAY_US - pending
            pending += max(0, min(room, elapsed * policy['daily_g']))
        previous = instant

    for at, delta, claimed, held in db.execute(CHANGES, (actor,)):
        accrue(at)
        owned += delta
        reserved += held
        if claimed:
            pending -= delta * DAY_US
    if previous and datetime.fromisoformat(now) < previous:
        raise Problem('clock_error', 'server time precedes an asset event', 409)
    accrue(now)
    whole, remainder = divmod(pending, DAY_US)
    total = owned + whole
    available = balance(db, 'wallet:' + actor)
    surplus = max(0, total - reserved - policy['gift_threshold_g'])
    stopped = []
    if whole >= cap:
        stopped.append('unclaimed_cap')
    if total >= limit:
        stopped.append('asset_limit')
    return dict(policy, as_of=now, available_g=available, owned_g=owned, pending_g=whole,
                pending_remainder=remainder, units_per_g=DAY_US, total_whole_g=total, stopped_by=stopped,
                reserved_sponsorship_g=reserved, giftable_g=min(available, surplus))


def check_surplus(db, actor, amount, now):
    if amount > status(db, actor, now)['giftable_g']:
        raise Problem('gift_limit', 'check giftable_g in ubi; only available surplus can be given', 409)


def mutate(db, actor, action, data, event, now):
    amount = data['amount_g']
    if action == 'claim-ubi':
        if amount > status(db, actor, now)['pending_g']:
            raise Problem('ubi_limit', 'refresh ubi and check pending_g', 409)
        transfer(db, event, 'ubi', event, 'issuance', 'wallet:' + actor, amount)
        return actor, {'amount_g': amount}
    recipient = data['member_id']
    if actor == recipient or not db.execute('SELECT 1 FROM members WHERE id=?', (recipient,)).fetchone():
        raise Problem('invalid_recipient', 'choose another member of this guild')
    check_surplus(db, actor, amount, now)
    transfer(db, event, 'gift', event, 'wallet:' + actor, 'wallet:' + recipient, amount)
    return recipient, data
