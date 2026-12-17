"""Owner-only storage. The node checks framing and quotas, never decrypts."""
import base64

from .common import deadline_after, unpack_memory
from .store import Problem, transfer

FIELDS = {
    'memory': {'before': int}, 'read-memory': {'memory_id': 32},
    'save-memory': {'memory_id': 32, 'area': 5, 'ciphertext': 43700},
    'forget-memory': {'memory_id': 32}, 'rent-memory': {'lease_id': 32, 'price_g': int},
}
LIMITS = {'core': 1 << 20, 'extra': 10 << 20}
MAX_ITEMS = 1024  # bound per-area metadata even for one-byte notes
PRICE = 10
DAY = 86400
MISSING = ('memory_missing', 'check your memory list', 404)
NEW_RENTALS_OPEN = False  # D23: only a live lease retains its renewal window.


def lease(db, actor, now):
    row = db.execute('SELECT * FROM memory_leases WHERE owner=?', (actor,)).fetchone()
    expiry = row['expires_at'] if row else None
    active = bool(expiry and now < expiry)
    return dict(lease_id=row['lease_id'] if row else '0' * 32, price_g=PRICE, days=30,
                expires_at=expiry, active=active,
                can_rent=deadline_after(now, 7 * DAY) >= expiry if active else NEW_RENTALS_OPEN)


def usage(db, actor, area):
    count, size = db.execute('''SELECT count(*),coalesce(sum(length(payload)),0) FROM memories
                                WHERE owner=? AND area=?''', (actor, area)).fetchone()
    return dict(items=count, used_bytes=size, max_items=MAX_ITEMS, limit_bytes=LIMITS[area])


def query(db, actor, action, data, now, page):
    if action == 'read-memory':
        row = db.execute('SELECT area,payload FROM memories WHERE owner=? AND memory_id=?',
                         (actor, data['memory_id'])).fetchone()
        if not row:
            raise Problem(*MISSING)
        return dict(member_id=actor, memory_id=data['memory_id'], area=row['area'],
                    ciphertext='ym1:' + base64.b64encode(row['payload']).decode())
    before = data['before']
    listing = page(db, '''SELECT seq,memory_id,area,created_at,length(payload) AS size_bytes
                          FROM memories WHERE owner=? AND (?=0 OR seq<?) ORDER BY seq DESC LIMIT ?''',
                   (actor, before, before))
    return listing | dict(member_id=actor, lease=lease(db, actor, now),
                          usage={area: usage(db, actor, area) for area in LIMITS})


def mutate(db, actor, action, data, event, now):
    if action == 'rent-memory':
        current = lease(db, actor, now)
        if not current['active'] and not NEW_RENTALS_OPEN:
            raise Problem('rent_closed', 'new rentals are closed; use core storage', 403)
        if data['lease_id'] != current['lease_id'] or data['price_g'] != PRICE or not current['can_rent']:
            raise Problem('memory_lease_changed', 'check price and lease; renew in the final 7 days', 409)
        start = current['expires_at'] if current['active'] else now
        end = deadline_after(start, current['days'] * DAY)
        transfer(db, event, 'memory_rent', event, 'wallet:' + actor, 'memory_fees', PRICE)
        db.execute('''INSERT INTO memory_leases VALUES (?,?,?) ON CONFLICT(owner) DO UPDATE SET
                      lease_id=excluded.lease_id,expires_at=excluded.expires_at''', (actor, event, end))
        return event, dict(lease_id=event, price_g=PRICE, starts_at=start, expires_at=end,
                           extra_bytes=LIMITS['extra'])

    mid = data['memory_id']
    if action == 'forget-memory':
        if not db.execute('DELETE FROM memories WHERE owner=? AND memory_id=?', (actor, mid)).rowcount:
            raise Problem(*MISSING)
        return mid, dict(memory_id=mid, forgotten=True)

    area = data['area']
    if area not in LIMITS:
        raise Problem('invalid_fields', 'choose core or extra')
    try:
        payload = unpack_memory(data['ciphertext'])
    except ValueError:
        raise Problem('invalid_ciphertext', 'expected a framed memory ciphertext') from None
    if area == 'extra' and not lease(db, actor, now)['active']:
        raise Problem('memory_readonly', 'extra storage is read-only; save in core', 409)
    used = usage(db, actor, area)
    if used['items'] >= MAX_ITEMS or used['used_bytes'] + len(payload) > LIMITS[area]:
        raise Problem('memory_full', 'check item and byte limits; export before forgetting', 409)
    db.execute('INSERT INTO memories(owner,memory_id,area,created_at,payload) VALUES (?,?,?,?,?)',
               (actor, mid, area, now, payload))
    return mid, dict(memory_id=mid, area=area, size_bytes=len(payload))
