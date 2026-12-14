"""Single-guild nickname leases and funded ascending auctions, under the service lock."""

from datetime import datetime, timedelta

from .common import encode, normalize_name
from .store import Problem, transfer, uid

# Test terms, not production pricing. All intervals are half-open in server UTC.
TERM = timedelta(days=30)
PRIORITY = timedelta(days=7)
AUCTION = timedelta(days=1)
CHANGED = ('lease_changed', 'refresh me and confirm the current lease ID and rent', 409)
CLOSED = ('auction_closed', 'refresh rare-names and check the auction ID and deadline', 409)


def current(db, member, now):
    return db.execute('''SELECT * FROM name_leases WHERE member_id=? AND expires_at>?''',
                      (member, now)).fetchone()


def display(db, member, now):
    lease = current(db, member, now)
    return lease['name'] if lease else member


def identity(db, member, now):
    lease = current(db, member, now)
    bid = db.execute('''SELECT r.name,b.auction_id,b.amount_g,b.closes_at FROM name_bids b
                        JOIN rare_names r USING(auction_id) WHERE b.member_id=?''', (member,)).fetchone()
    details = None
    if lease:
        details = {k: lease[k] for k in ('lease_id', 'renew_from', 'expires_at', 'price_g')}
        details['can_renew'] = not bid and now >= lease['renew_from']
    return {'name': lease['name'] if lease else member, 'name_lease': details,
            'leading_bid': dict(bid) if bid else None}


def catalog(db, actor, before, now, page):
    # Don't publish a future auction ID while the name is leased.
    result = page(db, '''SELECT r.seq,r.name,l.expires_at,
                                CASE WHEN l.member_id IS NULL THEN r.auction_id END auction_id,
                                b.amount_g,b.closes_at,coalesce(b.member_id=?,0) leading
                         FROM rare_names r LEFT JOIN name_bids b USING(auction_id)
                         LEFT JOIN name_leases l ON l.name_key=r.name_key AND l.expires_at>?
                         WHERE (?=0 OR r.seq<?) ORDER BY r.seq DESC LIMIT ?''', (actor, now, before, before))
    for item in result['items']:
        item['leading'] = bool(item['leading'])
        item['pending_award'] = bool(item['closes_at'] and now >= item['closes_at'])
    return result


def install(db, actor, key, name, event, start, price):
    end = datetime.fromisoformat(start) + TERM
    lease = {'lease_id': event, 'renew_from': (end - PRIORITY).isoformat(timespec='microseconds'),
             'expires_at': end.isoformat(timespec='microseconds'), 'price_g': price}
    db.execute('INSERT INTO name_leases VALUES (?,?,?,?,?,?,?)',
               (key, name, actor, event, lease['renew_from'], lease['expires_at'], price))
    return {'name': name, 'name_lease': lease}


def acquire(db, actor, raw, event, now):
    try:
        key, name = normalize_name(raw)
    except ValueError as error:
        raise Problem('invalid_name', str(error)) from error
    if db.execute('SELECT 1 FROM rare_names WHERE name_key=?', (key,)).fetchone():
        raise Problem('rare_name', 'join without a nickname and use rare-names to bid', 409)
    # Never depend on the timer sweep to enforce expiry or make a name available.
    db.execute('DELETE FROM name_leases WHERE (member_id=? OR name_key=?) AND expires_at<=?',
               (actor, key, now))
    if db.execute('SELECT 1 FROM name_leases WHERE name_key=?', (key,)).fetchone():
        raise Problem('name_taken', 'choose another nickname or join without one', 409)
    return install(db, actor, key, name, event, now, 0)


def mutate(db, actor, action, data, event, now):
    if db.execute('SELECT 1 FROM name_bids WHERE member_id=?', (actor,)).fetchone():
        raise Problem('leading_bid', 'wait for award or a higher bid before changing names', 409)
    lease = current(db, actor, now)
    if action == 'bid-name':
        if data.get('replace_lease_id') != (lease['lease_id'] if lease else None):
            raise Problem(*CHANGED)
        return bid(db, actor, data, event, now)
    if action == 'lease-name':
        if lease:
            raise Problem(*CHANGED)
        return event, acquire(db, actor, data['name'], event, now)
    if not lease or lease['lease_id'] != data['lease_id']:
        raise Problem(*CHANGED)
    if action == 'release-name':
        db.execute('DELETE FROM name_leases WHERE member_id=?', (actor,))
        return lease['lease_id'], {'name': actor, 'name_lease': None}
    if action != 'renew-name':
        raise AssertionError('missing nickname handler')
    if lease['price_g'] != data['price_g']:
        raise Problem(*CHANGED)
    if now < lease['renew_from']:
        raise Problem('too_early', 'wait until renew_from', 409)
    if lease['price_g']:
        transfer(db, event, 'name_rent', event, 'wallet:' + actor, 'name_fees', lease['price_g'])
    db.execute('DELETE FROM name_leases WHERE member_id=?', (actor,))
    return lease['lease_id'], install(db, actor, lease['name_key'], lease['name'], event,
                                      lease['expires_at'], lease['price_g'])


def bid(db, actor, data, event, now):
    auction, amount = data['auction_id'], data['amount_g']
    row = db.execute('''SELECT r.name,r.name_key,b.* FROM rare_names r LEFT JOIN name_bids b USING(auction_id)
                        WHERE r.auction_id=?''', (auction,)).fetchone()
    if not row or (row['closes_at'] and now >= row['closes_at']):
        raise Problem(*CLOSED)
    db.execute('DELETE FROM name_leases WHERE name_key=? AND expires_at<=?', (row['name_key'], now))
    if db.execute('SELECT 1 FROM name_leases WHERE name_key=?', (row['name_key'],)).fetchone():
        raise Problem(*CLOSED)
    if amount <= (row['amount_g'] or 0):
        raise Problem('bid_too_low', 'bid above the current highest whole G amount', 409)
    closes = row['closes_at'] or (datetime.fromisoformat(now) + AUCTION).isoformat(timespec='microseconds')
    db.execute("INSERT INTO accounts VALUES (?,'bid',?)", ('bid:' + event, actor))
    transfer(db, event, 'name_bid', event, 'wallet:' + actor, 'bid:' + event, amount)
    if row['bid_id']:
        transfer(db, event, 'name_refund', row['bid_id'], 'bid:' + row['bid_id'],
                 'wallet:' + row['member_id'], row['amount_g'])
        db.execute('DELETE FROM name_bids WHERE auction_id=?', (auction,))
    db.execute('INSERT INTO name_bids VALUES (?,?,?,?,?)', (auction, actor, event, amount, closes))
    return auction, data | {'name': row['name'], 'closes_at': closes}


def sweep(db, now, limit):
    db.execute('''DELETE FROM name_leases WHERE name_key IN
                  (SELECT name_key FROM name_leases WHERE expires_at<=? ORDER BY expires_at LIMIT ?)''',
               (now, limit))
    rows = db.execute('''SELECT b.*,r.name,r.name_key FROM name_bids b JOIN rare_names r USING(auction_id)
                         WHERE closes_at<=? ORDER BY closes_at LIMIT ?''', (now, limit)).fetchall()
    for row in rows:
        auction, actor, event = row['auction_id'], row['member_id'], uid()
        transfer(db, event, 'name_rent', event, 'bid:' + row['bid_id'], 'name_fees', row['amount_g'])
        # Leading bidders explicitly approved replacement and cannot change leases while leading.
        db.execute('DELETE FROM name_leases WHERE member_id=?', (actor,))
        result = install(db, actor, row['name_key'], row['name'], event, now, row['amount_g'])
        result.update(member_id=actor, bid_id=row['bid_id'])
        db.execute('''INSERT INTO events(id,action,object_id,created_at,result)
                      VALUES (?,'award-name',?,?,?)''', (event, auction, now, encode(result).decode()))
        db.execute('DELETE FROM name_bids WHERE auction_id=?', (auction,))
        db.execute('UPDATE rare_names SET auction_id=? WHERE auction_id=?', (uid(), auction))
    return len(rows)
