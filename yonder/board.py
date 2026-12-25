"""Live board, scoped child listings and disclosure of one contract in the caller's snapshot."""

import json
from random import Random

from . import arbitration, attempts, contracts, disputes, economy, jury_pool, names, opportunities, originals, statements
from .common import page_cursor
from .outages import tick
from .parameters import MAX_TERM_SECONDS, page_size
from .task_state import execution_clock_ok, next_extension, open_actions, visible_task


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
        limit = page_size(data)
        for item in rows:
            if len(items) == limit:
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
    max_duration = data.get('max_duration_seconds', MAX_TERM_SECONDS)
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
        item.update(open_actions(db, actor, item, terms, now, limit))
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




def add_closing(db, actor, result, signed):
    closing = attempts.closing(db, actor, result, signed)
    result['closing'] = closing
    if closing['worker_reward_g']:
        receipt, = db.execute('SELECT result FROM events WHERE id=?', (closing['closing_event_id'],)).fetchone()
        result['license'] = json.loads(receipt)['license']


def query(call):
    db, actor, action, data, now, page = call.db, call.actor, call.action, call.data, call.now, call.page
    funds = call.funds
    if action in ('list', 'archive', 'court'):
        return task_page(db, actor, action, data, now, funds)
    if action in ('show', 'attempt'):
        if action == 'attempt':
            row = attempts.signed_attempt(db, actor, data['attempt_id'], now)
            row['statement'] = statements.statement(db, actor, row, page, data['before'])
            row.update(db.execute('''SELECT publication_id,criteria_bytes,terms FROM contracts
                                     WHERE task_id=? AND version=?''', (row['task_id'], row['version'])).fetchone())
        else:
            row = visible_task(db, actor, data['task_id'])
        result = dict(row)
        event = result.pop('publication_id')
        size = result.pop('criteria_bytes')
        result['terms'] = contracts.details(db, row)
        notes = result['terms'].pop('communication', {})
        fields = {}
        start = 0
        for name in sorted(notes):
            fields[name] = event, start, start + notes[name]
            start += notes[name]
        fields['criteria'] = event, start, start + size
        if data.get('preview'):
            result['preview'] = True
            for name, (ref, left, right) in fields.items():
                text, clipped = originals.excerpt_prefix(db, ref, right, left)
                result[name] = text + ('…' if clipped else '')
        else:
            originals.named(result, fields)
        if notes:
            result['terms']['communication'] = {k: result.pop(k) for k in notes if k in result}
        if action == 'attempt':
            if actor != row['publisher']:
                result['terms'].pop('member_filter', None)
            for table, key in (('submissions', 'submission'), ('failure_notes', 'failure')):
                evidence = db.execute(f'SELECT event_id,body_bytes FROM {table} WHERE attempt_id=?',
                                      (row['attempt_id'],)).fetchone()
                if evidence:
                    result[key] = dict(evidence)
            if row['submitted_at'] is not None and row['closing_event_id']:
                # A submitted attempt cannot reopen. Only then is the final
                # settlement of the task necessarily this round's settlement.
                add_closing(db, actor, result, row)
            if data.get('include_evidence') and not data.get('preview'):
                include_evidence(result)
            return result
        del result['cancellable']
        for role in ('publisher', 'worker'):
            if row[role]:
                result[role + '_name'] = names.display(db, row[role], now)
        limit = opportunities.deposit_limit(db, actor, now, funds) if row['state'] == 'open' else 0
        terms = result['terms']
        result.update(open_actions(db, actor, row, terms, now, limit, sponsor=economy.sponsorship_open))
        if row['state'] == 'open':
            result['jury_ready'] = jury_pool.sufficient(db, row['task_id'], row['publisher'], terms, actor)
        result['pending_timeout'] = row['state'] == 'working' and tick(db, now) >= row['deadline_at']
        executing = (row['state'] == 'working' and not result['pending_timeout'] and execution_clock_ok(db, row, now))
        result['can_abandon'] = executing and actor == row['worker']
        result['can_subcontract'] = result['can_abandon'] and bool(result['terms']['subcontract'])
        if actor != row['publisher']:
            result['terms'].pop('member_filter', None)
        if row['parent_attempt_id']:
            # Historical link only: never inherit access to either contract's private data.
            result.update(db.execute('''SELECT task_id parent_task_id,version parent_version
                                        FROM attempts WHERE id=?''', (row['parent_attempt_id'],)).fetchone())
        if executing and (extension := next_extension(db, row, result['terms'])):
            result['next_extension'] = extension
        if actor in (row['publisher'], row['worker']):
            signed = None
            if row['attempt_id']:
                signed = attempts.signed_attempt(db, actor, row['attempt_id'], now)
                result['statement'] = statements.statement(db, actor, signed, page)
            if row['state'] in ('completed', 'cancelled'):
                add_closing(db, actor, result, signed)
            submission = db.execute('SELECT event_id,body_bytes,submitted_at,review_until FROM submissions WHERE attempt_id=?',
                                    (row['attempt_id'],)).fetchone()
            if submission:
                result['submission'] = {k: submission[k] for k in ('event_id', 'body_bytes', 'submitted_at')}
                if row['state'] == 'submitted':
                    result.update(attempts.review_status(submission['review_until'], tick(db, now)))
            result.update(disputes.dispute_details(db, row, result['terms']['dispute'], now))
        if row['state'] in ('disputed', 'completed'):
            result.update(arbitration.details(db, result, actor, now))
        if not data.get('preview'):
            include_evidence(result)
        return result
    raise AssertionError('missing board query')


def include_evidence(result):
    """Attach only originals disclosed by this view, including both rounds of ballots."""
    court = result.get('arbitration', {})
    if 'appeal_bytes' in court:
        court['appeal_body'] = originals.Source(court['case_id'], 0, court.pop('appeal_bytes'))
    for row in (result.get('submission'), result.get('failure'), result.get('dispute'),
                *court.get('ballots', ()), *court.get('initial', {}).get('ballots', ())):
        if row and (size := row.pop('body_bytes', None)):
            row['body'] = originals.Source(row['event_id'], 0, size)
