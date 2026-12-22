"""Dispute and jury requests, offers and participant-only case projections."""

import json

from . import arbitration, attempts, originals
from .cases import open_case, release_dispute
from .common import deadline_after
from .outages import tick
from .parameters import check_fields
from .settlement import allocation, complete, own_forfeits
from .store import FORBIDDEN, MAX_G, Problem
from .task_state import CONFLICT
from .transitions import checked_task, require_plaintext

FIELDS = {
    'disputes': {'before': int},
    'dispute': {'attempt_id': 16, 'body': originals.validate},
    'volunteer-jury': {}, 'withdraw-jury': {},
    'jury': {'before': int},
    'vote': {'attempt_id': 16, 'case_id': 16, 'publisher_refund_g': int, 'body': originals.validate,
             'performance': 8, 'liability': 24},
    'recuse': {'attempt_id': 16, 'case_id': 16},
    'appeal': {'attempt_id': 16, 'decision_id': 16, 'body': originals.validate},
    'propose': {'attempt_id': 16, 'after_id': 16, 'publisher_refund_g': int},
    'settle': {'attempt_id': 16, 'offer_id': 16, 'publisher_refund_g': int},
}


def license_items(items):
    if (type(items) is not list or not items or
            any(type(s) is not str or not s or s != s.strip() or not s.isprintable()
                or s.startswith('yonder:hpke:') for s in items) or len(set(items)) != len(items)):
        raise Problem('invalid_fields', 'list distinct printable plaintext items')


def validate(action, data, key):
    fields = FIELDS[action].copy()
    if action in ('jury', 'disputes') and 'with_account' in data:
        fields['with_account'] = bool
    if action == 'disputes' and 'incoming' in data:
        fields['incoming'] = bool
    if action == 'vote' and data.get('performance') == 'missing':
        fields['deduction_g'] = int
    if action in ('vote', 'propose', 'settle') and 'license_items' in data:
        fields['license_items'] = license_items
    check_fields(data, fields, bounds={'publisher_refund_g': (0, MAX_G), 'deduction_g': (0, MAX_G)})


def query(db, actor, action, data, now, page):
    if action == 'jury':
        return arbitration.jury(db, actor, now, data['before'], page)
    return attempts.disputes(db, actor, data['before'], data.get('incoming', False), page)


def mutate(db, actor, action, data, event, now):
    if action in ('volunteer-jury', 'withdraw-jury'):
        willing = action == 'volunteer-jury'
        if arbitration.volunteering(db, actor) == willing:
            raise Problem('state_changed', 'refresh jury and check volunteering', 409)
        return actor, {'volunteering': willing}
    row = checked_task(db, actor, action, data, now)
    if action in ('dispute', 'vote', 'appeal'):
        require_plaintext(data['body'])
    return row['attempt_id'], negotiate(db, row, actor, action, data, event, now, json.loads(row['terms']))


def dispute_details(db, row, dispute, now):
    """Only for the publisher and this attempt's worker, including after settlement."""
    case = db.execute('''SELECT d.event_id,d.system_note body,d.body_bytes,d.initial_until,e.actor,e.created_at FROM disputes d
                         JOIN events e ON e.id=d.event_id WHERE d.attempt_id=?''',
                      (row['attempt_id'],)).fetchone()
    if not case:
        return {}
    result = {'dispute': dict(case)}
    if row['state'] == 'disputed':
        timer = db.execute('SELECT release_at,award_g FROM dispute_deadlines WHERE attempt_id=?',
                           (row['attempt_id'],)).fetchone()
        fallback = timer['award_g'] is None
        refund = dispute['fallback_refund_g'] if fallback else timer['award_g']
        award = None if fallback else arbitration.initial_award(db, row['attempt_id'])
        timer_info = dict(release_at=timer['release_at'], basis='fallback' if fallback else 'arbitrated',
                          due=tick(db, now) >= timer['release_at'])
        if claim := arbitration.penalty_claim(db, row['attempt_id']):
            result['penalty_claim'] = claim
            result['auto_release'] = timer_info | dict(deduction_g=award['deduction_g'] if award else 0)
        else:
            full = bool(award and award['performance'] == 'full')
            own = own_forfeits(db, row) if full else ()
            result['auto_release'] = timer_info | allocation(row, refund, full=full, own=own)
    offer = latest_offer(db, row['attempt_id'])
    if offer:
        result['offer'] = dict(offer) | allocation(row, offer['publisher_refund_g'])
    return result


def latest_offer(db, attempt):
    row = db.execute('''SELECT o.event_id,o.after_id,o.publisher_refund_g,e.actor,e.created_at,e.result
                        FROM offers o JOIN events e ON e.id=o.event_id
                        WHERE o.attempt_id=? ORDER BY o.seq DESC LIMIT 1''', (attempt,)).fetchone()
    if row:
        offer = dict(row)
        offer['license_items'] = json.loads(offer.pop('result'))['license_items']
        return offer


def check_dispute_clock(db, attempt, now):
    # Settlement and arbitration share a timeline. Both panels are bounded;
    # for the unbounded offer chain only the indexed head is needed.
    latest, = db.execute('''SELECT max(created_at) FROM events WHERE id IN (
        SELECT event_id FROM disputes WHERE attempt_id=?1
        UNION ALL SELECT (SELECT event_id FROM offers WHERE attempt_id=?1 ORDER BY seq DESC LIMIT 1)
        UNION ALL SELECT case_id FROM arbitration_seats WHERE attempt_id=?1
        UNION ALL SELECT event_id FROM appeals WHERE attempt_id=?1
        UNION ALL SELECT event_id FROM seat_departures WHERE attempt_id=?1
        UNION ALL SELECT event_id FROM ballots WHERE attempt_id=?1
    )''', (attempt,)).fetchone()
    if now < latest:
        raise Problem('clock_error', 'server time precedes last dispute event; check clock before retrying', 409)


def negotiate(db, row, actor, action, data, event, now, terms):
    attempt = row['attempt_id']
    result = {'task_id': row['task_id'], 'attempt_id': attempt, 'version': row['version'],
              'state': 'disputed'}
    if action == 'dispute':
        if row['state'] != 'submitted':
            raise Problem(*CONFLICT)
        return open_case(db, row, event, tick(db, now), body_bytes=originals.save(db, event, data['body']))
    if row['state'] != 'disputed':
        raise Problem(*CONFLICT)
    check_dispute_clock(db, attempt, now)
    if action == 'recuse':
        return result | arbitration.recuse(db, actor, data, event, now)
    if action == 'appeal':
        deadline = deadline_after(tick(db, now), terms['fallback_seconds'])
        arbitration.appeal(db, data, event, now, deadline)
        result['release_at'] = deadline
        return result | {'case_id': event, 'decision_id': data['decision_id']}
    claim = arbitration.penalty_claim(db, attempt)
    if claim and action != 'vote':
        raise Problem(*CONFLICT)  # no delivery to purchase or license
    refund = data['publisher_refund_g']
    if refund > terms['initial_reward_g']:
        raise Problem('invalid_amount', 'refund cannot exceed the original publisher funding')
    if action == 'vote':
        verdict = (arbitration.missing_verdict(data, claim) if claim else
                   arbitration.delivery_verdict(data, terms['initial_reward_g']))
        result.update(case_id=data['case_id'], publisher_refund_g=refund, verdict=verdict)
        if not arbitration.vote(db, actor, data, event, now, verdict):
            return result
        return release_dispute(db, row, result, now, refund, 'award-dispute')
    items = data.get('license_items', [])
    if bool(items) != (refund < terms['initial_reward_g']):
        raise Problem('invalid_fields', 'list licensed items for any paid settlement; omit on full refund')
    result['license_items'] = items
    offer = latest_offer(db, attempt)
    if action == 'propose':
        head = offer or db.execute('SELECT event_id FROM disputes WHERE attempt_id=?', (attempt,)).fetchone()
        if data['after_id'] != head['event_id']:
            raise Problem(*CONFLICT)
        db.execute('''INSERT INTO offers(attempt_id,event_id,after_id,publisher_refund_g)
                      VALUES (?,?,?,?)''', (attempt, event, data['after_id'], refund))
        result['after_id'] = data['after_id']
    elif action == 'settle':
        if (not offer or offer['event_id'] != data['offer_id'] or offer['publisher_refund_g'] != refund or
                offer['license_items'] != items):
            raise Problem(*CONFLICT)
        if offer['actor'] == actor:
            raise Problem(*FORBIDDEN)
        split = complete(db, row, event, now, action, refund, full=False, items=items)
        return result | split | dict(state='completed', offer_id=offer['event_id'])
    else:
        raise AssertionError('missing dispute handler')
    return result | allocation(row, refund)
