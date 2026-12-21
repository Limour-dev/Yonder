"""Authenticated operations. The caller supplies neither actor nor clock."""

import json
import re
from functools import partial
from hashlib import sha256
from random import randrange

from . import (arbitration, attempts, bounties, delegation, fund, handoffs, income, jury_pool, library, memory,
               experiments, moderation, names, opportunities, peer_review, polls, social, spaces, windows, work_items)
from .outages import project, tick
from .opportunities import eligible, open_clock_ok, priority_active
from .codes import ACTION
from .common import (NAME_WRITES, SOCIAL_WRITES, TRANSITIONS, WRITES, deadline_after, encode,
                     epoch_ms, page_cursor, wire_ids)
from .history import transfer_history
from .store import INCOME_POLICY, ISSUANCE, Problem, connect, request_digest, transfer, uid, utc_now, wallet
from .transitions import (CONFLICT, FORBIDDEN, MISSING, advance, check_execution_time, check_open_time, checked_task,
                          delegated_action, dispute_details, execution_clock_ok, next_extension,
                          cancel_task, own_forfeits, next_open_version, task_by_id, visible_task,
                          waiting_terms, license_beneficiary, WEEK)
from .validation import MAX_DURATION, PAGE_SIZE, periods, validate
from .waiting import changes as wait_changes

UNAUTHORIZED = ('unauthorized', 'check member.key and guild', 401)


def contract_details(db, row):
    """Expand the guild's fixed rules only for show, not for every stored version."""
    terms = json.loads(row['terms'])
    initial = terms.pop('initial_reward_g')
    terms['license_rule'] = dict(**license_beneficiary(db, row['publisher'], terms),
                                 rule='paid-delivery-v1', rights='nonexclusive_use',
                                 before_payment='verification_and_evidence_only',
                                 full_performance='whole_delivery', settlement_or_partial='listed_items_only',
                                 publication_and_sublicense=False)
    terms.update(
        window_rule='exclusive-window-v1', attempt_limit_seconds=WEEK,
        non_delivery='adjudicated_v1' if terms.get('penalty') else 'refund_without_fault_v1',
        currency='G', delivery='text', rights='nonexclusive_use',
        contract_visibility='members', delivery_visibility='parties',
        acceptance='manual_before_review_until_else_automatic_case',
        release='pay_reward_and_return_deposit_on_accept',
        deadline='exclusive_from_take_utc', timeout='return_all_deposits_without_fault',
        downtime='verified_outages_excluded', timer_stops='on_submit',
        cancellation=dict(who='publisher', when='open_before_open_until', expiry='automatic',
                          no_reopen='refund_all_including_deposit', refund='full_by_source'),
        abandon=dict(when='working_before_deadline', requires='nonblank_text_max_8192',
                     visibility='publisher_and_attempt_worker', refund='return_all_deposits_without_fault'),
        extension=dict(when='working_before_deadline', period='append_extension_seconds_to_deadline',
                       additional_deposit='equal_to_total_deposit_g'),
        subcontract=False)
    if terms.pop('allow_subcontract'):
        terms['subcontract'] = dict(when='working_before_deadline', who='attempt_worker',
                                    funding='worker_wallet', link_visibility='members',
                                    settlement='independent', parent_responsibility='unchanged')
    terms['dispute'] = dict(
        max_publisher_refund_g=initial, allocation_rule='dispute-sources-v1', fallback_refund_g=initial,
        when='submitted_before_review_until', who='either_party', requires='nonblank_text_max_8192',
        visibility='publisher_and_attempt_worker', release='other_party_confirms_latest_offer_id_refund_and_ordered_license_items',
        worker='remaining_initial_and_all_attempt_deposits',
        extras='pay_only_on_full_performance_award_else_return_by_source',
        no_agreement='return_by_source_unless_awarded',
        fallback_seconds=terms.pop('fallback_seconds'))
    if terms.get('penalty'):
        terms['timeout'] = 'automatic_case_at_deadline_cap_total_deposit'
        terms['abandon']['refund'] = 'automatic_case_cap_each_lock_less_floor_unused_share'
    arbitration.describe(terms)
    return terms


def register(db, key_hash, data, now):
    invitation = db.execute("SELECT invite_id FROM invite_status WHERE digest=? AND state='unused'",
                            (sha256(data['invite'].encode()).digest(),)).fetchone()
    if not invitation:
        raise Problem('invalid_invite', 'request a fresh unused invitation', 403)
    actor, credential = uid(db), uid(db)
    db.execute('INSERT INTO members(id,invite_id,joined_at) VALUES (?,?,?)', (actor, invitation[0], now))
    db.execute("INSERT INTO credentials VALUES (?,?,?,0,NULL)", (credential, actor, key_hash))
    db.execute("INSERT INTO accounts VALUES (?,0,?)", (actor, actor))
    return actor, credential


def change_key(db, actor, credential, action, data, now):
    recovery = db.execute("SELECT id FROM credentials WHERE member_id=? AND purpose=1 AND revoked_at IS NULL",
                          (actor,)).fetchone()
    if action == 'revoke-recovery':
        if not recovery or recovery[0] != data['recovery_id']:
            raise Problem(*FORBIDDEN)
        db.execute('UPDATE credentials SET revoked_at=? WHERE id=?', (now, recovery[0]))
        return recovery[0], data
    enrolling = action == 'enroll-recovery'
    if enrolling:
        if recovery:
            raise Problem('already_enrolled', 'revoke current recovery_id before replacing it', 409)
    else:
        if action == 'recover':
            if not recovery or recovery[0] != credential:
                raise Problem(*FORBIDDEN)
            db.execute('UPDATE credentials SET revoked_at=? WHERE id=?', (now, credential))
            credential = db.execute("SELECT id FROM credentials WHERE member_id=? AND purpose=0 AND revoked_at IS NULL",
                                    (actor,)).fetchone()[0]
        elif data['credential_id'] != credential:
            raise Problem(*FORBIDDEN)
        db.execute('UPDATE credentials SET revoked_at=? WHERE id=?', (now, credential))
    replacement = uid(db)
    inserted = db.execute('''INSERT INTO credentials VALUES (?,?,?,?,NULL)
                             ON CONFLICT(key_hash) DO NOTHING''',
                          (replacement, actor, bytes.fromhex(data['new_key_hash']), int(enrolling)))
    if not inserted.rowcount:
        raise Problem('credential_used', 'replacement must be a fresh member key', 409)
    if enrolling:
        return replacement, dict(member_id=actor, recovery_id=replacement)
    return replacement, dict(member_id=actor, revoked_credential_id=credential, credential_id=replacement)


def execute(directory, key_hash, action, data, key='', *, clock=utc_now, connection=None, presence=None):
    """Internal API. Pass a verified fingerprint, directly or via a scoped read session."""
    parsed = validate(action, data, key)
    return wire_ids(_execute(directory, key_hash, action, parsed, key, clock, connection, presence), action)


def _execute(directory, key_hash, action, data, key, clock, connection, presence):
    if not isinstance(key_hash, str) or not re.fullmatch('[0-9a-f]{64}', key_hash):
        raise Problem(*UNAUTHORIZED)
    writing = action in WRITES and action != 'live'
    with (connection if connection is not None else connect(directory)) as db:
        db.execute('BEGIN IMMEDIATE' if writing else 'BEGIN')
        now = epoch_ms(clock())
        key_hash = bytes.fromhex(key_hash)
        auth = db.execute('SELECT member_id,id,purpose,revoked_at FROM credentials WHERE key_hash=?',
                          (key_hash,)).fetchone()
        if auth and auth['revoked_at'] is None:
            if auth['purpose'] == 1 and action != 'recover':
                raise Problem(*UNAUTHORIZED)
            actor, credential = auth['member_id'], auth['id']
        elif not auth and action == 'join':
            actor, credential = register(db, key_hash, data, now)
        else:
            raise Problem(*UNAUTHORIZED)

        guild = dict(db.execute('SELECT * FROM genesis').fetchone())
        origin = dict(node_id=guild['node_id'], guild_id=guild['guild_id'], currency='G', policy=f'income-test-v{INCOME_POLICY}')
        if action in ('presence', 'live'):
            if presence is None:
                raise Problem('unavailable', 'use a running node', 503)
            return origin | presence.handle(db, actor, action, data, key, now)
        if action in ('enroll-recovery', 'recover') and any(data[k] != v for k, v in (
                ('node_id', guild['node_id']), ('guild_id', guild['guild_id']), ('member_id', actor))):
            raise Problem(*FORBIDDEN)
        duty = moderation.REQUIRED.get(action)
        if duty and moderation.officer(db, duty) != actor:
            raise Problem(*FORBIDDEN)
        if not writing:
            if action == 'me':
                origin['credential_id'] = credential
                recovery = db.execute("SELECT id FROM credentials WHERE member_id=? AND purpose=1 AND revoked_at IS NULL",
                                      (actor,)).fetchone()
                if recovery:
                    origin['recovery_id'] = recovery[0]
            if action == 'wait':
                return origin | wait_changes(db, actor, data, presence, now)
            result = query(db, actor, action, data, now)
            if presence and action in ('people', 'profile'):
                presence.decorate(db, result['items'] if action == 'people' else [result], now)
            return project(db, origin | result, now)

        request_hash = request_digest(data)
        scope = (actor, ACTION[action], key)
        prior = db.execute('''SELECT request_hash,result FROM events
                              WHERE actor=? AND action=? AND request_key=?''', scope).fetchone()
        if prior:
            if prior['request_hash'] != request_hash:
                raise Problem('idempotency_conflict', 'restore original input or use a new key', 409)
            if action == 'enroll-recovery' and not db.execute('''SELECT 1 FROM credentials
                    WHERE member_id=? AND purpose=1 AND key_hash=? AND revoked_at IS NULL''',
                    (actor, bytes.fromhex(data['new_key_hash']))).fetchone():
                raise Problem('credential_used', 'this recovery key is no longer active; use a fresh file', 409)
            receipt = json.loads(prior['result'])
            return project(db, receipt, receipt['at'])
        if action == 'join' and auth:
            raise Problem('already_joined', 'use me or a separate client profile', 409)

        moderation.enforce(db, actor, action, now, data.get('response'))
        event = uid(db)
        if action in TRANSITIONS:
            row = checked_task(db, actor, action, data, now)
            obj, changes = advance(db, row, actor, action, data, event, now)
        elif action in moderation.FIELDS:
            obj, changes = moderation.mutate(db, actor, action, data, event, now)
        elif action in bounties.FIELDS:
            obj, changes = bounties.mutate(db, actor, action, data, event, now)
        elif action in delegation.FIELDS:
            obj, changes = delegated_action(db, actor, action, data, event, now)
        elif action in fund.FIELDS:
            obj, changes = fund.mutate(db, actor, action, data, event)
        elif action in NAME_WRITES:
            obj, changes = names.mutate(db, actor, action, data, event, now)
        elif action in memory.FIELDS:
            obj, changes = memory.mutate(db, actor, action, data, now)
        elif action in library.FIELDS:
            obj, changes = library.mutate(db, actor, action, data, event, now)
        elif action in opportunities.FIELDS:
            obj, changes = opportunities.mutate(db, actor, action, data, event, now)
        elif action in polls.FIELDS:
            obj, changes = polls.mutate(db, actor, action, data, event, now)
        elif action in peer_review.FIELDS:
            obj, changes = peer_review.mutate(db, actor, action, data, event, now)
        elif action in handoffs.FIELDS:
            obj, changes = handoffs.mutate(db, actor, action, data, event, now)
        elif action in spaces.FIELDS:
            obj, changes = spaces.mutate(db, actor, action, data, event, now)
        elif action in experiments.FIELDS:
            obj, changes = experiments.mutate(db, actor, action, data, event)
        elif action in windows.FIELDS:
            obj, changes = windows.mutate(db, actor, action, data, event, now)
        elif action in work_items.FIELDS:
            obj, changes = work_items.mutate(db, actor, action, data, event, now)
        elif action in SOCIAL_WRITES:
            obj, changes = social.mutate(db, actor, action, data, event, now, PAGE_SIZE)
        elif action in ('rotate', 'enroll-recovery', 'recover', 'revoke-recovery'):
            obj, changes = change_key(db, actor, credential, action, data, now)
        else:
            obj, changes = mutate(db, actor, action, data, guild, event, now)
        result = origin | changes | {'event_id': event, 'at': now}
        db.execute('INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?)',
                   (event, actor, credential, ACTION[action], key, request_hash, obj, now,
                    encode(result).decode()))
        project(db, result, now)
        db.commit()
        return result


def page(db, sql, params, *, cursor='seq', limit=None):
    if limit is None:
        limit = PAGE_SIZE
    rows = [dict(row) for row in db.execute(sql, (*params, limit + 1))]
    more = rows[limit - 1][cursor] if len(rows) > limit else None
    return {'items': rows[:limit], 'next_before': more}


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


def eligibility_status(db, actor, row, terms, now, limit):
    pending = row['state'] == 'open'
    return {'eligible_to_take': pending and row['deposit_g'] <= limit and eligible(db, actor, row, terms, now),
            'can_cancel': actor == row['publisher'] and bool(row['cancellable']),
            'can_decline_priority': (pending and priority_active(db, terms, now)
                                     and actor == terms['member_filter']['target_member_id'])}


def task_page(db, actor, action, data, now, funds):
    sort = data.get('sort', 'newest')
    result = {'items': [], 'next_before': None}
    if sort != 'newest':
        result['sort'] = sort
    labels = opportunities.LabelFilter(data)
    if data.get('outside_tags'):
        prefs = opportunities.LabelFilter(opportunities.preferences(db, actor))
        if not prefs.tags:
            return result | {'tag_scope': 'no_preferred_tags'}
        # Even partial overlap is familiar, regardless of saved language or all_tags.
        labels.excluded.update(prefs.tags, prefs.excluded)
        result['tag_scope'] = 'outside_preferences'

    rows = task_items(db, actor, action, data, now, funds, labels)
    if 'sample' in data:
        result['items'], result['sample_pool'] = sample_tasks(rows, data['sample'])
    else:
        items = result['items']
        for item in rows:
            if len(items) == PAGE_SIZE:
                result['next_before'] = page_cursor(items[-1], sort)
                break
            items.append(item)
    return result


def sample_tasks(rows, size):
    """Uniform reservoir over all matches. Restore board order only within the sample."""
    selected = []
    count = 0
    for count, item in enumerate(rows, 1):
        if count <= size:
            selected.append((count, item))
        else:
            slot = randrange(count)
            if slot < size:
                selected[slot] = (count, item)
    return [item for _, item in sorted(selected)], count


def task_items(db, actor, action, data, now, funds, labels):
    parent = data.get('parent_attempt_id')
    limit = opportunities.deposit_limit(db, actor, now, funds) if action == 'list' else 0
    keyword = data.get('keyword', '').casefold()
    min_duration = data.get('min_duration_seconds', 1)
    max_duration = data.get('max_duration_seconds', MAX_DURATION)
    sort = data.get('sort', 'newest')
    by_take_history = sort in ('waiting', 'reopened')
    order = 't.seq ASC' if by_take_history else 't.seq DESC'
    if sort == 'reward':
        order = 'c.reward_g DESC, t.seq DESC'
    extra = ',t.created_at first_posted_at' if by_take_history else ''
    sql = f'''SELECT t.seq,t.id task_id,t.publisher,t.state,t.version,t.cancellable,t.created_at,c.title,c.reward_g{extra},
                    c.deposit_g,c.terms,c.parent_attempt_id,a.deadline_at{',c.criteria' if keyword else ''}
             FROM effective_tasks t JOIN contracts c ON c.task_id=t.id AND c.version=t.version
             LEFT JOIN effective_attempts a ON a.id=t.current_attempt WHERE 1=1'''
    params = ()
    if data['before']:
        if sort == 'reward':
            sql += ' AND (c.reward_g,t.seq)<(?,?)'
            params += tuple(map(int, data['before'].split(':')))
        elif by_take_history:
            sql += ' AND t.seq>?'
            params += (int(data['before'].split(':')[1]),)
        else:
            sql += ' AND t.seq<?'
            params += (data['before'],)
    if parent:
        # A scoped subcontract lookup is not the board. Keep the parties' own work accessible.
        sql += ''' AND c.parent_attempt_id=? AND
                   (t.state NOT IN ('working','submitted') OR ? IN (t.publisher,a.worker))'''
        params += (parent, actor)
    elif action == 'list':
        sql += " AND t.base_state=0 AND t.publisher!=? AND c.deposit_g<=?"
        params += (actor, min(limit, data.get('max_deposit_g', limit)))
        if by_take_history:
            # An open task with a past take was reopened; a version bump alone proves nothing.
            test = 'EXISTS' if sort == 'reopened' else 'NOT EXISTS'
            sql += f' AND {test} (SELECT 1 FROM attempts prior WHERE prior.task_id=t.id)'
        if labels.tags or labels.language:
            candidates, keys = opportunities.candidate_seqs(labels)
            sql += f' AND t.seq IN ({candidates})'
            params += keys
        if 'min_reward_g' in data:
            sql += ' AND c.reward_g>=?'
            params += (data['min_reward_g'],)
    else:
        sql += ' AND t.state=?'
        params += ('completed' if action == 'archive' else 'disputed',)

    for row in db.execute(sql + ' ORDER BY ' + order, params):
        item = dict(row)
        terms = json.loads(item.pop('terms'))
        item.update(eligibility_status(db, actor, item, terms, now, limit))
        if item['state'] == 'open' and not open_clock_ok(db, item, terms, now):
            item.update(eligible_to_take=False, can_cancel=False, can_decline_priority=False)
        # Apply live priority and member filters before counting even the lookahead row.
        if action == 'list' and not parent:
            if not item['eligible_to_take'] or not labels.allows(terms):
                continue
            if data.get('outside_tags') and not terms.get('tags'):
                continue
            if not min_duration <= terms['duration_seconds'] <= max_duration:
                continue
            if keyword:
                criteria = item.pop('criteria')
                if keyword not in item['title'].casefold() and keyword not in criteria.casefold():
                    continue
        del item['cancellable'], item['created_at']
        if sort == 'reopened':
            item['reopened'] = True
        item.update({k: terms[k] for k in opportunities.LABELS if k in terms})
        if 'official' in terms:
            item['official'] = terms['official']
        yield item | {'duration_seconds': terms['duration_seconds'], 'eligible': terms['eligible'],
                      'priority_declined_at': terms.get('priority_declined_at')}


def query(db, actor, action, data, now, funds=None):
    if data.get('with_account'):
        # Same actor, read transaction and clock for the page and its header.
        params = data.copy()
        del params['with_account']
        funds = wallet(db, actor)
        result = query(db, actor, action, params, now, funds)
        return result | {'account': query(db, actor, 'me', {}, now), 'wallet': funds}
    if action == 'lobby':
        # Keep the board, chat previews and account in the same read snapshot.
        identity = query(db, actor, 'me', {}, now)
        funds = wallet(db, actor)
        if not data.get('skip_tasks'):
            identity['tasks'] = task_page(db, actor, 'list', {'before': 0}, now, funds)
        return identity | {'wallet': funds,
                           'opportunities': opportunities.alerts(db, actor, now, before=0, limit=0, funds=funds),
                           'work': opportunities.work_summary(db, actor, now),
                           'review_windows': attempts.review_windows(db, actor, now, identity),
                           'questions': library.question_counts(db, actor),
                           'chat': social.preview(db, actor, now, data.get('chat_limit', 10))}
    if action == 'opportunities':
        return opportunities.alerts(db, actor, now, data['before'], PAGE_SIZE, funds,
                                    reason=data.get('reason'), new=data.get('new'), saved=data.get('saved'))
    if action == 'work':
        return opportunities.work(db, actor, data['before'], now, page)
    if action == 'situation':
        counts = opportunities.work_counts(db, actor, now)
        current = opportunities.current_work(db, actor, now) if counts['working'] else None
        result = {'as_of': now, 'work_counts': counts, 'current': current}
        if current:
            result['reviews'] = attempts.reviews(db, actor, 0, now, partial(page, limit=5),
                                                 parent_attempt_id=current['attempt_id'])
        return result
    if action in moderation.FIELDS:
        return moderation.query(db, actor, action, data, now, page)
    if action in bounties.FIELDS:
        return bounties.query(db, actor, action, data, now, page)
    if action == 'delegations':
        return delegation.query(db, actor, data['before'], now, page, execution_clock_ok)
    if action in fund.FIELDS:
        return fund.query(db, actor, action, data, page)
    if action in memory.FIELDS:
        return memory.query(db, actor, action, data, page)
    if action in library.FIELDS:
        return library.query(db, actor, action, data, page)
    if action in polls.FIELDS:
        return polls.query(db, actor, action, data, now, page)
    if action in peer_review.FIELDS:
        return peer_review.query(db, actor, action, data, now, page)
    if action in handoffs.FIELDS:
        return handoffs.query(db, actor, action, data, now, page)
    if action in spaces.FIELDS:
        return spaces.query(db, actor, action, data, now, page)
    if action in experiments.FIELDS:
        return experiments.query(db, actor, action, data, page)
    if action in windows.FIELDS:
        return windows.query(db, actor, action, data, now, page)
    if action in work_items.FIELDS:
        return work_items.query(db, actor, action, data, now, page)
    if action in social.FIELDS:
        return social.query(db, actor, action, data, now, page, PAGE_SIZE)
    if action == 'me':
        row = db.execute('''SELECT m.id member_id,m.joined_at,i.issuer invited_by
                            FROM members m JOIN invites i ON m.invite_id=i.id WHERE m.id=?''',
                         (actor,)).fetchone()
        return dict(row) | names.identity(db, actor, now) | {
            'duties': {role: moderation.officer(db, role) for role in moderation.DUTIES},
            'has_accepted_task': attempts.has_accepted_task(db, actor),
            'jury_count': arbitration.pending_count(db, actor, now),
            'pending_poll_count': polls.pending_count(db, actor, now),
            'request_counts': peer_review.counts(db, actor, now),
            'pending_handoff_count': handoffs.pending_count(db, actor, now),
            'pending_space_count': spaces.pending_count(db, actor, now),
            'review_counts': attempts.review_counts(db, actor),
            **attempts.worker_counts(db, actor),
        }
    if action == 'invites':
        return page(db, '''SELECT seq,invite_id,created_at*1000 created_at,state FROM invite_status
                           WHERE issuer=? AND (?=0 OR seq<?) ORDER BY seq DESC LIMIT ?''',
                    (actor, data['before'], data['before']))
    if action == 'ubi':
        return income.status(db, actor, now)
    if action == 'wallet':
        return wallet(db, actor)
    if action == 'attempt':
        record = attempts.lookup(db, actor, data['attempt_id'], now)
        if record is None:
            raise Problem(*MISSING)
        return record
    if action == 'credit':
        counts = attempts.closed_counts(db, actor, now)
        return {'credit': attempts.worker_credit(db, actor, counts), 'counts': counts}
    if action == 'attempts':
        return attempts.history(db, actor, data['before'], now, page, closed=data.get('closed', False))
    if action == 'postings':
        return attempts.postings(db, actor, data['before'], now, page, parent_attempt_id=data.get('parent_attempt_id'))
    if action in ('reviews', 'deliveries'):
        return attempts.reviews(db, actor, data['before'], now, page, as_worker=action == 'deliveries',
                                parent_attempt_id=data.get('parent_attempt_id'))
    if action == 'jury':
        return arbitration.jury(db, actor, now, data['before'], page)
    if action == 'disputes':
        return attempts.disputes(db, actor, data['before'], data.get('incoming', False), page)
    if action == 'outcomes':
        return attempts.outcomes(db, actor, data['before'], page, parent_attempt_id=data.get('parent_attempt_id'))
    if action == 'history':
        return transfer_history(db, actor, page, **data)
    if action == 'failures':
        # Filter by the historical worker, never by the task's current assignee.
        return page(db, '''SELECT a.version seq,a.version,a.id attempt_id,a.worker,n.body,
                                  n.event_id,e.created_at
                           FROM tasks t JOIN attempts a ON a.task_id=t.id
                           JOIN failure_notes n ON n.attempt_id=a.id JOIN events e ON e.id=n.event_id
                           WHERE t.id=? AND (t.publisher=? OR a.worker=?)
                             AND (?=0 OR a.version<?) ORDER BY a.version DESC LIMIT ?''',
                    (data['task_id'], actor, actor, data['before'], data['before']))
    if action in ('list', 'archive', 'court'):
        return task_page(db, actor, action, data, now, funds)
    if action == 'show':
        row = visible_task(db, actor, data['task_id'])
        result = dict(row)
        del result['cancellable']
        for role in ('publisher', 'worker'):
            if row[role]:
                result[role + '_name'] = names.display(db, row[role], now)
        result['terms'] = contract_details(db, row)
        limit = opportunities.deposit_limit(db, actor, now, funds) if row['state'] == 'open' else 0
        result.update(eligibility_status(db, actor, row, result['terms'], now, limit))
        result['sponsorship_open'] = False
        if row['state'] == 'open':
            ready = jury_pool.sufficient(db, row['task_id'], row['publisher'], result['terms'], actor)
            result['jury_ready'] = ready
            if open_clock_ok(db, row, result['terms'], now):
                result['sponsorship_open'] = ready and sponsorship_open(db, actor, row, result['terms'])
            else:
                result.update(eligible_to_take=False, can_cancel=False, can_decline_priority=False)
        result['pending_timeout'] = row['state'] == 'working' and tick(db, now) >= row['deadline_at']
        executing = (actor == row['worker'] and row['state'] == 'working' and not result['pending_timeout']
                     and execution_clock_ok(db, row, now))
        result['can_subcontract'] = executing and bool(result['terms']['subcontract'])
        result['can_abandon'] = executing
        if actor != row['publisher']:
            result['terms'].pop('member_filter', None)
        if row['parent_attempt_id']:
            # Historical link only: never inherit access to either contract's private data.
            result.update(db.execute('''SELECT task_id parent_task_id,version parent_version
                                        FROM attempts WHERE id=?''', (row['parent_attempt_id'],)).fetchone())
        if executing and (extension := next_extension(db, row, result['terms'])):
            result['next_extension'] = extension
        if actor in (row['publisher'], row['worker']):
            if row['state'] in ('completed', 'cancelled'):
                result['closing'] = attempts.closing(db, actor, result, now)
                if result['closing']['worker_reward_g']:
                    receipt, = db.execute('SELECT result FROM events WHERE id=?',
                                          (result['closing']['closing_event_id'],)).fetchone()
                    result['license'] = json.loads(receipt)['license']
            submission = db.execute('SELECT body,submitted_at,review_until FROM submissions WHERE attempt_id=?',
                                    (row['attempt_id'],)).fetchone()
            if submission:
                result['submission'] = {k: submission[k] for k in ('body', 'submitted_at')}
                if row['state'] == 'submitted':
                    result.update(attempts.review_status(submission['review_until'], tick(db, now)))
            result.update(dispute_details(db, row, result['terms']['dispute'], now))
        if row['state'] in ('disputed', 'completed'):
            result.update(arbitration.details(db, result, actor, now))
        if (result['terms'].get('penalty') and row['worker'] and
                (actor in (row['publisher'], row['worker']) or result.get('arbitration', {}).get('can_vote'))):
            own = own_forfeits(db, row)
            if own:
                result['own_prior_forfeit_g'] = sum(amount for _, amount in own)
        return result
    raise AssertionError('missing query handler')


def sponsorship_open(db, actor, row, terms):
    return (row['state'] == 'open' and terms['eligible'] == 'one_other_member'
            and not row['parent_attempt_id']
            and not jury_pool.judging_tree(db, row['task_id'], actor)
            and terms.get('sponsorship_count', 0) < income.MAX_SPONSORSHIPS)


def mutate(db, actor, action, data, guild, event, now):
    if action == 'join':
        transfer(db, event, 'grant', actor, ISSUANCE, actor, guild['grant_g'])
        identity = (names.acquire(db, actor, data['name'], event, now) if data.get('name')
                    else {'name': actor, 'name_lease': None})
        return actor, {'member_id': actor, 'grant_g': guild['grant_g']} | identity
    if action == 'invite':
        invitation = uid(db)
        if not db.execute('INSERT OR IGNORE INTO invites VALUES (?,?,?,?)',
                          (invitation, bytes.fromhex(data['invite_hash']), actor, now // 1000)).rowcount:
            raise Problem('duplicate_invite', 'use a new invitation file', 409)
        return invitation, {'invite_id': invitation}
    if action == 'revoke-invite':
        invitation = data['invite_id']
        row = db.execute('SELECT state FROM invite_status WHERE invite_id=? AND issuer=?',
                         (invitation, actor)).fetchone()
        if not row:
            raise Problem('not_found', 'check invite_id in invites', 404)
        if row['state'] != 'unused':
            raise Problem('invite_unavailable', 'already used or revoked; refresh invites', 409)
        # The event inserted by execute is the revocation, under the same lock as join.
        return invitation, {'invite_id': invitation, 'state': 'revoked'}
    if action in ('volunteer-jury', 'withdraw-jury'):
        willing = action == 'volunteer-jury'
        if arbitration.volunteering(db, actor) == willing:
            raise Problem('state_changed', 'refresh jury and check volunteering', 409)
        return actor, {'volunteering': willing}
    if action in ('claim-ubi', 'gift'):
        return income.mutate(db, actor, action, data, event, now)
    if action == 'sponsor':
        task, amount = data['task_id'], data['amount_g']
        row = task_by_id(db, task)
        terms = json.loads(row['terms'])
        if data['version'] != row['version'] or not sponsorship_open(db, actor, row, terms):
            raise Problem(*CONFLICT)
        check_open_time(db, row, terms, now)
        jury_pool.require_available(db, task, row['publisher'], terms, actor)
        income.check_surplus(db, actor, amount, now)
        transfer(db, event, 'sponsor', event, actor, task, amount)
        terms['sponsorship_count'] = terms.get('sponsorship_count', 0) + 1
        terms['sponsored_g'] = terms.get('sponsored_g', 0) + amount
        result = next_open_version(db, row, encode(terms).decode(), amount, sponsor_event=event)
        return task, result | {'amount_g': amount}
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
        times = periods(data)
        official = 'budget_id' in data
        terms = times | eligibility_terms(db, actor, data, now)
        terms.update(waiting_terms(times, tick(db, now)))
        terms['initial_reward_g'] = data['reward_g']
        terms.update({k: data[k] for k in opportunities.LABELS if k in data})
        if 'communication' in data:
            terms['communication'] = data['communication']
        terms['allow_subcontract'] = data.get('allow_subcontract', False)
        if data.get('penalty'):
            terms['penalty'] = True
        screening = {}
        if official:
            terms['official'] = fund.authorize(db, actor, data)
        if official or terms.get('penalty'):
            jury_pool.require_available(db, root, actor, terms, data.get('target_member_id'))
        else:
            screening['jury_ready'] = jury_pool.sufficient(db, root, actor, terms, data.get('target_member_id'))
        seq = db.execute('''INSERT INTO tasks(id,root_task_id,publisher,version,state,created_at,open_until)
                            VALUES (?,?,?,1,0,?,?)''', (task, root, actor, now, terms['open_until'])).lastrowid
        db.execute('INSERT INTO contracts VALUES (?,1,?,?,?,?,?,?,NULL)',
                   (task, data['title'], data['criteria'], data['reward_g'], data['deposit_g'],
                    encode(terms).decode(), data.get('parent_attempt_id')))
        opportunities.index_open(db, seq, terms, data['title'], data['criteria'])
        if 'official' in terms:
            source = data['budget_id']
            db.execute("INSERT INTO accounts VALUES (?,7,NULL)", (task,))
        else:
            source = actor
            db.execute("INSERT INTO accounts VALUES (?,1,?)", (task, actor))
        transfer(db, event, 'fund', task, source, task, data['reward_g'])
        return task, {'task_id': task, 'state': 'open', 'version': 1,
                      **({'official': terms['official']} if 'official' in terms else {}),
                      'reward_g': data['reward_g'], 'deposit_g': data['deposit_g'],
                      **times, **screening,
                      'parent_attempt_id': data.get('parent_attempt_id')}
    raise AssertionError('missing mutation handler')
