"""Live board, scoped child listings and disclosure of one contract in the caller's snapshot."""

import json
import re
from random import Random

from . import arbitration, attempts, disputes, economy, jury_pool, names, opportunities, originals
from .common import page_cursor
from .opportunities import eligible, open_clock_ok, priority_active
from .outages import tick
from .parameters import MAX_DURATION, PAGE_SIZE, check_fields
from .settlement import license_beneficiary, own_forfeits
from .store import MAX_G, Problem
from .task_state import WEEK, execution_clock_ok, next_extension, visible_task

FIELDS = {'list': {'before': int}, 'archive': {'before': int}, 'court': {'before': int},
          'show': {'task_id': 16}}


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
        result['items'], result['sample_pool'] = sample_tasks(rows, data['sample'], data.get('sample_seed'))
    else:
        items = result['items']
        for item in rows:
            if len(items) == PAGE_SIZE:
                result['next_before'] = page_cursor(items[-1], sort)
                break
            items.append(item)
    return result


def sample_tasks(rows, size, seed):
    """Uniform reservoir over all matches. Restore board order only within the sample."""
    draw = Random(seed).randrange
    selected = []
    count = 0
    for count, item in enumerate(rows, 1):
        if count <= size:
            selected.append((count, item))
        else:
            slot = draw(count)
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
                    c.deposit_g,c.terms,c.parent_attempt_id,a.deadline_at{',c.publication_id' if keyword else ''}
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
                hit = opportunities.keyword_match(db, item, terms, {keyword: data['keyword']})
                if not hit:
                    continue
                del item['publication_id']
                item['keyword_match'] = hit
        del item['cancellable'], item['created_at']
        if sort == 'reopened':
            item['reopened'] = True
        item.update({k: terms[k] for k in opportunities.LABELS if k in terms})
        if 'official' in terms:
            item['official'] = terms['official']
        yield item | {'duration_seconds': terms['duration_seconds'], 'eligible': terms['eligible'],
                      'priority_declined_at': terms.get('priority_declined_at')}


def validate(action, data, key):
    fields = FIELDS[action].copy()
    if action == 'show':
        if 'body_offset' in data:
            fields.update(body_field=32, body_offset=int, version=int)
        elif 'preview' in data:
            fields['preview'] = bool
    if 'with_account' in data:
        fields['with_account'] = bool
    if action == 'list' and 'parent_attempt_id' in data:
        fields['parent_attempt_id'] = 16
    if action == 'list' and 'parent_attempt_id' not in data:
        fields.update({k: v for k, v in opportunities.FILTERS.items() if k in data})
        if 'sample' in data:
            if data.get('before') != 0:
                raise Problem('invalid_fields', 'a random sample has no cursor; start with before=0')
            fields['sample'] = int
            if 'sample_seed' in data:
                fields['sample_seed'] = int
        if 'outside_tags' in data:
            fields['outside_tags'] = bool
        if 'keyword' in data:
            fields['keyword'] = None
        for field in ('min_reward_g', 'max_deposit_g', 'min_duration_seconds', 'max_duration_seconds'):
            if field in data:
                fields[field] = int
        if 'sort' in data:
            if data['sort'] not in ('newest', 'reward', 'waiting', 'reopened'):
                raise Problem('invalid_fields', 'choose newest, reward, waiting or reopened')
            fields['sort'] = 8
        if data.get('sort') == 'reward' and data.get('before') != 0:
            cursor = data.get('before')
            if (not isinstance(cursor, str) or not re.fullmatch(r'[1-9][0-9]{0,15}:[1-9][0-9]{0,15}', cursor)
                    or any(int(part) > MAX_G for part in cursor.split(':'))):
                raise Problem('invalid_fields', 'use next_before from a reward-sorted page')
            fields['before'] = 33
        if data.get('sort') in ('waiting', 'reopened') and data.get('before') != 0:
            sort = data['sort']
            cursor = data.get('before')
            if (not isinstance(cursor, str) or not re.fullmatch(rf'{sort}:[1-9][0-9]{{0,15}}', cursor)
                    or int(cursor.split(':')[1]) > MAX_G):
                raise Problem('invalid_fields', f'use next_before from the {sort} page')
            fields['before'] = 25
    check_fields(data, fields, bounds={'min_reward_g': (0, MAX_G), 'max_deposit_g': (0, MAX_G)})
    if action == 'list' and data.get('min_duration_seconds', 1) > data.get('max_duration_seconds', MAX_DURATION):
        raise Problem('invalid_fields', 'minimum duration exceeds maximum')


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


def query(db, actor, action, data, now, page, *, funds=None):
    if action in ('list', 'archive', 'court'):
        return task_page(db, actor, action, data, now, funds)
    if action == 'show':
        row = visible_task(db, actor, data['task_id'])
        result = dict(row)
        event = result.pop('publication_id')
        size = result.pop('criteria_bytes')
        result['terms'] = contract_details(db, row)
        notes = result['terms'].pop('communication', {})
        fields = {}
        start = 0
        for name in sorted(notes):
            fields[name] = event, start, start + notes[name]
            start += notes[name]
        fields['criteria'] = event, start, start + size
        if 'body_offset' in data:
            if row['version'] != data['version']:
                raise Problem('state_changed', 'read the current contract', 409)
            return originals.named(db, result, 'task_id', data, fields)
        if data.get('preview'):
            result['preview'] = True
            for name, (ref, left, right) in fields.items():
                text = originals.portion(db, ref, right, left, 4 * 161)
                result[name] = text[:160] + ('…' if len(text) > 160 else '')
        else:
            originals.named(db, result, 'task_id', data, fields)
        if notes:
            result['terms']['communication'] = {k: result.pop(k) for k in notes if k in result}
        del result['cancellable']
        for role in ('publisher', 'worker'):
            if row[role]:
                result[role + '_name'] = names.display(db, row[role], now)
        limit = opportunities.deposit_limit(db, actor, now, funds) if row['state'] == 'open' else 0
        result.update(eligibility_status(db, actor, row, result['terms'], now, limit))
        result['sponsorship_open'] = False
        if row['state'] == 'open':
            ready = jury_pool.sufficient(db, row['task_id'], row['publisher'], result['terms'], actor)
            result['jury_ready'] = ready
            if open_clock_ok(db, row, result['terms'], now):
                result['sponsorship_open'] = ready and economy.sponsorship_open(db, actor, row, result['terms'])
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
            submission = db.execute('SELECT event_id,body_bytes,submitted_at,review_until FROM submissions WHERE attempt_id=?',
                                    (row['attempt_id'],)).fetchone()
            if submission:
                result['submission'] = {k: submission[k] for k in ('event_id', 'body_bytes', 'submitted_at')}
                if row['state'] == 'submitted':
                    result.update(attempts.review_status(submission['review_until'], tick(db, now)))
            result.update(disputes.dispute_details(db, row, result['terms']['dispute'], now))
        if row['state'] in ('disputed', 'completed'):
            result.update(arbitration.details(db, result, actor, now))
        if (result['terms'].get('penalty') and row['worker'] and
                (actor in (row['publisher'], row['worker']) or result.get('arbitration', {}).get('can_vote'))):
            own = own_forfeits(db, row)
            if own:
                result['own_prior_forfeit_g'] = sum(amount for _, amount in own)
        return result
    raise AssertionError('missing board query')
