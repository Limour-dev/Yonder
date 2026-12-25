"""Publish, withdraw and perform commissions. Subcontracts fund their own escrow."""

import json

from . import arbitration, fund, jury_pool, opportunities, originals
from .common import deadline_after, encode
from .opportunities import priority_active
from .outages import tick
from .settlement import cancel_task, license_beneficiary, next_open_version
from .store import FORBIDDEN, Problem, transfer, uid
from .task_state import (CONFLICT, check_execution_time, check_open_time, periods,
                         task_by_id, waiting_terms, windows)
from .transaction import Source
from .transitions import advance, checked_task



def eligibility_terms(db, publisher, data, now):
    target = data.get('target_member_id')
    excluded = data.get('excluded_member_ids', [])
    if not target and not excluded:
        return {'eligible': 'one_other_member'}
    ids = excluded + ([target] if target else [])
    if publisher in ids or target in excluded:
        raise Problem('invalid_fields', 'omit the publisher and never exclude the target')
    placeholders = ','.join('?' for _ in ids)
    count = db.execute(f'SELECT count(*) FROM members WHERE id IN ({placeholders})', ids).fetchone()[0]
    if count != len(ids):
        raise Problem('invalid_fields', 'check member IDs against this guild')
    if not target and db.execute('SELECT count(*) FROM members').fetchone()[0] <= len(excluded) + 1:
        raise Problem('invalid_fields', 'leave at least one other member eligible')
    rules = {'eligible': 'target_only' if target else 'open_except', 'eligibility_scope': 'task_only',
             'has_exclusions': bool(excluded),
             'member_filter': {'target_member_id': target, 'excluded_member_ids': excluded}}
    if 'priority_seconds' in data:
        rules.update(eligible='priority_then_open', priority_until=deadline_after(tick(db, now), data['priority_seconds']))
    return rules


def standard_terms():
    """Uniform clauses of the guild's contract. No member, clock or publication defaults."""
    return dict(
        window_rule='exclusive-window-v1', **windows(),
        non_delivery='refund_without_fault_v1',
        currency='G', delivery='text', rights='nonexclusive_use',
        contract_visibility='members', delivery_visibility='parties_and_pending_jurors_on_escalation',
        arbitration=arbitration.rules(),
        acceptance='manual_before_review_until_else_automatic_case',
        release='pay_reward_and_return_deposit_on_accept',
        deadline='exclusive_from_take_utc', timeout='return_deposit_without_fault',
        downtime='verified_outages_excluded', timer_stops='on_submit',
        cancellation=dict(who='publisher', when='open_before_open_until', expiry='automatic',
                          no_reopen='refund_all_including_deposit', refund='full_by_source'),
        abandon=dict(when='working_before_deadline', requires='nonblank_text',
                     visibility='publisher_and_attempt_worker', refund='return_deposit_without_fault'),
        extension=dict(when='working_before_deadline', period='append_agreed_seconds_to_deadline',
                       release='other_party_confirms_latest_offer_id_and_seconds'),
        subcontract=False)


def details(db, row):
    """Only the signed version supplies amounts, options, dates and negotiated periods."""
    terms = json.loads(row['terms'])
    initial = terms.pop('initial_reward_g')
    terms.update(standard_terms())
    terms['license_rule'] = dict(**license_beneficiary(db, row['publisher'], terms),
                                 rule='paid-delivery-v1', rights=terms['rights'],
                                 before_payment='verification_and_evidence_only',
                                 full_performance='whole_delivery', settlement_or_partial='listed_items_only',
                                 publication_and_sublicense=False)
    if terms.pop('allow_subcontract'):
        terms['subcontract'] = dict(when='working_before_deadline', who='attempt_worker',
                                    funding='worker_wallet', link_visibility='members',
                                    settlement='independent', parent_responsibility='unchanged')
    terms['dispute'] = dict(
        max_publisher_refund_g=initial, allocation_rule='dispute-sources-v1', fallback_refund_g=initial,
        when='submitted_before_review_until', who='either_party', requires='nonblank_plaintext',
        visibility=terms['delivery_visibility'], release='other_party_confirms_latest_offer_id_refund_and_ordered_license_items',
        worker='remaining_initial_and_deposit',
        extras='pay_only_on_full_performance_award_else_return_by_source',
        no_agreement='return_by_source_unless_awarded',
        fallback_seconds=terms.pop('fallback_seconds'))
    return terms


def mutate(call, event):
    db, actor, action, data, now = call.db, call.actor, call.action, call.data, call.now
    if action == 'cancel':
        task = data['task_id']
        row = task_by_id(db, task)
        if actor != row['publisher']:
            raise Problem(*FORBIDDEN)
        if not row['cancellable'] or row['version'] != data['version']:
            raise Problem(*CONFLICT)
        check_open_time(db, row, json.loads(row['terms']), now)
        return task, cancel_task(db, row, event, now)
    if action == 'decline-priority':
        row = task_by_id(db, data['task_id'])
        terms = json.loads(row['terms'])
        if terms['eligible'] != 'priority_then_open' or actor != terms['member_filter']['target_member_id']:
            raise Problem(*FORBIDDEN)
        if row['state'] != 'open' or row['version'] != data['version'] or not priority_active(db, terms, now):
            raise Problem(*CONFLICT)
        check_open_time(db, row, terms, now)
        # Invalidate a concurrent take of the same version without creating an attempt.
        terms['priority_declined_at'] = now
        result = next_open_version(db, row, encode(terms).decode())
        return row['task_id'], result | {'priority_declined_at': now}
    if action == 'post':
        task = root = uid(db)
        if 'parent_attempt_id' in data:
            parent = checked_task(db, actor, action, data, now)
            if parent['state'] != 'working' or not json.loads(parent['terms'])['allow_subcontract']:
                raise Problem(*CONFLICT)
            check_execution_time(db, parent, now)
            root, = db.execute('SELECT root_task_id FROM tasks WHERE id=?', (parent['task_id'],)).fetchone()
        options = periods(data) | {'allow_subcontract': data.get('allow_subcontract', True)}
        official = 'budget_id' in data
        terms = options | eligibility_terms(db, actor, data, now)
        terms.update(waiting_terms(options, tick(db, now)))
        terms['initial_reward_g'] = data['reward_g']
        terms.update({k: data[k] for k in opportunities.LABELS if k in data})
        size, notes = originals.save_terms(db, event, data['criteria'], data.get('communication', {}))
        if notes:
            terms['communication'] = notes
        deposit = data.get('deposit_g', 0)
        if official:
            terms['official'] = fund.authorize(db, actor, data)
        ready = jury_pool.sufficient(db, root, actor, terms, data.get('target_member_id'))
        seq = db.execute('''INSERT INTO tasks(id,root_task_id,publisher,version,state,created_at,open_until)
                            VALUES (?,?,?,1,0,?,?)''', (task, root, actor, now, terms['open_until'])).lastrowid
        db.changed(Source.TASK, task)
        db.execute('INSERT INTO contracts VALUES (?,1,?,?,?,?,?,?,?,NULL)',
                   (task, data['title'], event, size, data['reward_g'], deposit,
                    encode(terms).decode(), data.get('parent_attempt_id')))
        opportunities.index_open(db, seq, terms, data['title'], event)
        if 'official' in terms:
            source = data['budget_id']
            db.execute("INSERT INTO accounts VALUES (?,7,NULL)", (task,))
        else:
            source = actor
            db.execute("INSERT INTO accounts VALUES (?,1,?)", (task, actor))
        transfer(db, event, 'fund', task, source, task, data['reward_g'])
        return task, {'task_id': task, 'state': 'open', 'version': 1,
                      **({'official': terms['official']} if 'official' in terms else {}),
                      'reward_g': data['reward_g'], 'deposit_g': deposit,
                      **options, 'jury_ready': ready,
                      'specified_terms': sorted(data.keys() & (options.keys() | {'deposit_g'})),
                      'parent_attempt_id': data.get('parent_attempt_id')}
    row = checked_task(db, actor, action, data, now)
    return advance(db, row, actor, action, data, event, now)
