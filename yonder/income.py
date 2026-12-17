"""Trial basic income: project unissued entitlements from immutable ledger events."""

from .common import DAY_MS
from .store import ISSUANCE, Problem, balance, transfer

MAX_SPONSORSHIPS = 16

# Funding and deposits move between the member's own accounts. Only actual
# spending changes ownership. The publisher never owns penalties or top-ups.
# Refundable contributions and prior deposits remain their owners' frozen
# assets until paid. Each outstanding voluntary contribution reserves surplus.
CHANGES = '''
    WITH changes(seq,delta,claimed,reserved) AS (
        SELECT seq,amount_g,kind=7,0 FROM transfers
        WHERE destination=?1 AND +kind IN (4,7,8,3,13) -- grant, UBI, gift, task and bounty pay
        UNION ALL
        SELECT t.seq,-t.amount_g,0,0 FROM transfers t
        WHERE t.source IN (SELECT id FROM accounts WHERE owner=?1)
          AND +t.kind IN (8,13)
        UNION ALL
        -- Both pay and treasury can occur in one closing event. Charge the
        -- personal stake net of its refund once, not the whole reward pool.
        SELECT coalesce(p.seq,t.seq),coalesce(r.amount_g,0)-f.amount_g,0,0
        FROM transfers f
        LEFT JOIN transfers p ON p.kind=3 AND p.reference=f.reference
        LEFT JOIN transfers t ON t.kind=11 AND t.reference=f.reference
        LEFT JOIN transfers r ON r.kind=1 AND r.reference=f.destination
        WHERE f.source=?1 AND +f.kind=0
          AND (p.seq IS NOT NULL OR t.seq IS NOT NULL)
        UNION ALL
        SELECT coalesce(p.seq,s.seq),iif(p.seq IS NULL,0,-s.amount_g),0,
               iif(p.seq IS NULL AND s.kind=9,s.amount_g,0)
        FROM transfers s JOIN tasks t ON t.id=s.destination
        LEFT JOIN transfers p ON p.kind=3 AND p.reference=t.id
        -- Sponsor and forfeit refunds immediately follow their respective codes.
        LEFT JOIN transfers r ON r.kind=s.kind+1 AND r.reference=s.reference
        WHERE s.source IN (SELECT id FROM accounts WHERE owner=?1)
          AND +s.kind IN (9,5) AND r.seq IS NULL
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
        instant = end if previous is None else max(previous, end)
        if previous is not None:
            elapsed = instant - previous
            room = min(cap, limit - owned) * DAY_MS - pending
            pending += max(0, min(room, elapsed * policy['daily_g']))
        previous = instant

    for at, delta, claimed, held in db.execute(CHANGES, (actor,)):
        accrue(at)
        owned += delta
        reserved += held
        if claimed:
            pending -= delta * DAY_MS
    if previous is not None and now < previous:
        raise Problem('clock_error', 'server time precedes an asset event', 409)
    accrue(now)
    whole, remainder = divmod(pending, DAY_MS)
    total = owned + whole
    available = balance(db, actor)
    surplus = max(0, total - reserved - policy['gift_threshold_g'])
    stopped = []
    if whole >= cap:
        stopped.append('unclaimed_cap')
    if total >= limit:
        stopped.append('asset_limit')
    return dict(policy, as_of=now, available_g=available, owned_g=owned, pending_g=whole,
                pending_remainder=remainder, units_per_g=DAY_MS, total_whole_g=total, stopped_by=stopped,
                reserved_sponsorship_g=reserved, giftable_g=min(available, surplus))


def check_surplus(db, actor, amount, now):
    if amount > status(db, actor, now)['giftable_g']:
        raise Problem('gift_limit', 'check giftable_g in ubi; only available surplus can be given', 409)


def mutate(db, actor, action, data, event, now):
    amount = data['amount_g']
    if action == 'claim-ubi':
        if amount > status(db, actor, now)['pending_g']:
            raise Problem('ubi_limit', 'refresh ubi and check pending_g', 409)
        transfer(db, event, 'ubi', event, ISSUANCE, actor, amount)
        return actor, {'amount_g': amount}
    recipient = data['member_id']
    if actor == recipient or not db.execute('SELECT 1 FROM members WHERE id=?', (recipient,)).fetchone():
        raise Problem('invalid_recipient', 'choose another member of this guild')
    check_surplus(db, actor, amount, now)
    transfer(db, event, 'gift', event, actor, recipient, amount)
    return recipient, data
