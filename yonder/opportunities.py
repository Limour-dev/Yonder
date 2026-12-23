"""Personal, live task alerts. No delivery queue, reservations or implicit reads."""

import json
import re
import unicodedata

from . import jury_pool, originals
from .common import OPPORTUNITY_REASONS
from .moderation import restricted
from .outages import tick
from .store import Problem, balance
from .parameters import PAGE_SIZE, check_fields

FIELDS = {
    'subscribe': {'keyword': None}, 'unsubscribe': {'subscription_id': 16},
    'set-preferences': {'ack_storage': bool},
    'opportunities': {'before': int}, 'unbookmark': {'bookmark_id': 16},
    **{action: {'task_id': 16, 'version': int} for action in ('mark-seen', 'bookmark', 'dismiss')},
    'work': {'before': int},
}


def tag_keys(tags):
    return {unicodedata.normalize('NFC', tag).casefold() for tag in tags}


def validate(action, data, key):
    fields = FIELDS[action].copy()
    if action == 'opportunities':
        if 'reason' in data:
            if data['reason'] not in OPPORTUNITY_REASONS:
                raise Problem('invalid_fields', 'choose target, priority, preference or keyword')
            fields['reason'] = 10
        for flag in ('new', 'saved'):
            if flag in data:
                fields[flag] = bool
    if action in ('work', 'opportunities') and 'with_account' in data:
        fields['with_account'] = bool
    if action == 'set-preferences':
        if 'clear' in data:
            fields['clear'] = bool
        else:
            fields.update({k: v for k, v in FILTERS.items() if k in data})
    check_fields(data, fields)
    if action == 'set-preferences' and not data.get('clear'):
        if not FILTERS.keys() & data.keys():
            raise Problem('invalid_fields', 'choose a preference or explicitly clear')
        LabelFilter(data)  # Reject conflicting filters before storage.


def query(db, actor, action, data, now, page, *, funds=None):
    if action == 'opportunities':
        return alerts(db, actor, now, data['before'], PAGE_SIZE, funds,
                      reason=data.get('reason'), new=data.get('new'), saved=data.get('saved'))
    return work(db, actor, data['before'], now, page)


def check_tags(tags):
    if (type(tags) is not list or not tags or
            any(type(tag) is not str or not tag or not tag.isprintable() or ' ' in tag
                for tag in tags) or len(tag_keys(tags)) != len(tags)):
        raise Problem('invalid_tags', 'use distinct printable tags without spaces')


def check_language(value):
    if not isinstance(value, str) or not re.fullmatch('[a-zA-Z]{2,3}(?:-[a-zA-Z0-9]{2,8}){0,2}', value):
        raise Problem('invalid_language', 'use a short language code such as en or zh-Hans')


LABELS = {'tags': check_tags, 'language': check_language}
FILTERS = LABELS | {'all_tags': bool, 'excluded_tags': check_tags}


class LabelFilter:
    """Shared by explicit board queries and the member's saved alert rule."""
    def __init__(self, data):
        self.tags = tag_keys(data.get('tags', []))
        self.excluded = tag_keys(data.get('excluded_tags', []))
        self.all_tags = data.get('all_tags', False)
        self.language = data.get('language', '').lower()
        if self.tags & self.excluded or (self.all_tags and not self.tags):
            raise Problem('invalid_tags', 'include tags for all_tags and do not also exclude them')

    def allows(self, terms, *, keyword=False):
        # An excluded tag vetoes both ordinary alert sources, not personal invitations.
        tags = tag_keys(terms.get('tags', [])) if self.tags or self.excluded else set()
        if tags & self.excluded:
            return False
        if keyword:
            return True
        if self.language and terms.get('language', '').lower() != self.language:
            return False
        return not self.tags or (self.tags <= tags if self.all_tags else bool(self.tags & tags))


def preferences(db, actor):
    filters, = db.execute('SELECT discovery_filters FROM members WHERE id=?', (actor,)).fetchone()
    return json.loads(filters) if filters else {}


def open_clock_ok(db, row, terms, now):
    if tick(db, now) >= terms['open_until']:
        return False
    # Each new version comes from exactly one decline, sponsorship or failed
    # attempt. The former two need not have any attempt at all.
    if row['version'] == 1:
        return now >= row['created_at']
    task, version = row['task_id'], row['version']
    if 'priority_declined_at' in terms and now < terms['priority_declined_at']:
        return False
    if 'sponsorship_count' in terms:
        sponsor = db.execute('''SELECT e.created_at FROM contracts c JOIN events e ON e.id=c.sponsor_event_id
                                WHERE c.task_id=? AND c.version=?''', (task, version)).fetchone()
        if sponsor:
            return now >= sponsor[0]
    actions = '(11,12,1,10)'
    failure = db.execute(f'''SELECT e.created_at FROM attempts a JOIN events e ON e.object_id=a.id
                             WHERE a.task_id=? AND a.version=? AND e.action IN {actions}''',
                         (task, version - 1)).fetchone()
    return now >= (failure[0] if failure else row['created_at'])


def priority_active(db, terms, now):
    return (terms['eligible'] == 'priority_then_open' and 'priority_declined_at' not in terms
            and tick(db, now) < terms['priority_until'])


def deposit_limit(db, actor, now, funds=None):
    if restricted(db, actor, 'take', now):
        return -1  # No eligible deposit, including zero.
    return funds['available_g'] if funds is not None else balance(db, actor)


def eligible(db, actor, row, terms, now):
    if actor == terms.get('official', {}).get('authorizer_id'):
        return False
    if actor == row['publisher']:
        return False
    if jury_pool.judging_tree(db, row['task_id'], actor):
        return False
    if terms['eligible'] == 'one_other_member':
        return True
    members = terms['member_filter']
    if actor in members['excluded_member_ids']:
        return False
    return (actor == members['target_member_id'] or terms['eligible'] == 'open_except' or
            (terms['eligible'] == 'priority_then_open' and not priority_active(db, terms, now)))


def subscriptions(db, actor):
    return [dict(row) for row in db.execute('''SELECT subscription_id,keyword FROM subscriptions
                                               WHERE member_id=? ORDER BY rowid''', (actor,))]


def signature(blocks):
    # Adjacent pairs span storage blocks. Collisions only add candidates.
    chars = pairs = 0
    previous = None
    for field in blocks:
        for code in map(ord, field):
            chars |= 1 << (code % 63)
            if previous is not None:
                pairs |= 1 << ((31 * previous ^ code) % 63)
            previous = code
    return chars, pairs


UNICODE_VERSION = int.from_bytes(bytes(map(int, unicodedata.unidata_version.split('.'))), 'big')

def criteria_blocks(db, event, terms):
    return originals.blocks(db, event, sum(terms.get('communication', {}).values()))


def index_open(db, seq, terms, title, event):
    # clear_open_keys removes the previous version on take, cancellation or replacement.
    body = signature(block.casefold() for block in criteria_blocks(db, event, terms))
    masks = tuple(a | b for a, b in zip(signature([title.casefold()]), body))
    target = terms.get('member_filter', {}).get('target_member_id') if 'priority_declined_at' not in terms else None
    db.execute('INSERT INTO open_signatures VALUES (?,?,?,?,?)', (seq, UNICODE_VERSION, *masks, target))
    keys = [(0, tag, seq) for tag in tag_keys(terms.get('tags', []))]
    if 'language' in terms:
        keys.append((1, terms['language'].lower(), seq))
    if keys:
        db.executemany('INSERT INTO open_keys VALUES (?,?,?)', keys)


def candidate_seqs(labels, actor=None, *, include_saved=False):
    # Any requested tag is a necessary (not sufficient) condition even for all_tags.
    # Don't union in a potentially common language when we can narrow by tag.
    keys = list(labels.tags)
    kind = 0
    if not keys and labels.language:
        kind = 1
        keys.append(labels.language)
    sql = f'SELECT seq FROM open_keys WHERE kind={kind} AND key IN (' + ','.join('?' for _ in keys) + ')'
    if actor:
        sql += ' UNION ALL SELECT seq FROM open_signatures WHERE target_member_id=?'
        keys.append(actor)
    if include_saved:
        sql += ''' UNION ALL SELECT t.seq FROM opportunity_marks m JOIN tasks t ON t.id=m.task_id
                  WHERE m.member_id=? AND m.bookmark_id IS NOT NULL AND m.version=t.version'''
        keys.append(actor)
    return sql, tuple(keys)


def keyword_seqs(keywords):
    # Case folding may change on a Python upgrade. Recheck such rows in full.
    sql = 'SELECT seq FROM open_signatures WHERE unicode_version!=?'
    params = [UNICODE_VERSION]
    for word in keywords:
        chars, pairs = signature([word])
        sql += ' OR ((chars & ?)=? AND (pairs & ?)=?)'
        params.extend((chars, chars, pairs, pairs))
    return sql, tuple(params)


def matches(db, actor, now, rules, prefs, task_id=None, funds=None, *, include_saved=False):
    # Resolve eligibility at read time: a priority window can end without a write.
    keywords = {rule['keyword'].casefold(): rule['keyword'] for rule in rules}
    labels = LabelFilter(prefs)
    limit = deposit_limit(db, actor, now, funds)
    if limit < 0:
        return
    params = (actor, actor, limit)
    prefix = ''
    if task_id is not None:
        where = 't.id=?'
        params += (task_id,)
    else:
        seqs, keys = candidate_seqs(labels, actor, include_saved=include_saved)
        if keywords:
            prefix = f'WITH other(seq) AS ({seqs})'
            hits, words = keyword_seqs(keywords)
            where = f't.seq IN (SELECT seq FROM other UNION ALL {hits})'
            params = keys + params + words
        else:
            where = f't.seq IN ({seqs})'
            params += keys
    sql = f'''{prefix}
              SELECT t.seq,t.id task_id,t.version,t.publisher,t.created_at,c.title,c.publication_id,c.terms,c.parent_attempt_id,c.reward_g,c.deposit_g,
                     m.seen,m.dismissed,m.bookmark_id
              FROM tasks t JOIN contracts c ON c.task_id=t.id AND c.version=t.version
              LEFT JOIN opportunity_marks m ON m.member_id=? AND m.task_id=t.id AND m.version=t.version
              WHERE t.state=0 AND t.publisher!=? AND c.deposit_g<=? AND {where} ORDER BY t.seq DESC'''
    for row in db.execute(sql, params):
        terms = json.loads(row['terms'])
        if not eligible(db, actor, row, terms, now) or not open_clock_ok(db, row, terms, now):
            continue
        reason = None
        keyword_hit = None
        if terms['eligible'] == 'target_only':
            reason = 'target'
        elif priority_active(db, terms, now):
            reason = 'priority'
        elif (labels.tags or labels.language) and labels.allows(terms):
            reason = 'preference'
        elif keywords and labels.allows(terms, keyword=True):
            keyword_hit = keyword_match(db, row, terms, keywords)
            if keyword_hit:
                reason = 'keyword'
        # A saved version remains retrievable even after dismissal or unsubscribing.
        if (reason and not row['dismissed']) or (include_saved and row['bookmark_id']):
            yield row, terms, reason, keyword_hit


def keyword_match(db, row, terms, keywords):
    """Respect subscription order even when an earlier rule matches later in the text."""
    title = row['title'].casefold()
    pending = list(keywords)
    best = None
    for i, word in enumerate(pending):
        if word in title:
            best = {'keyword': keywords[word], 'field': 'title'}
            pending = pending[:i]
            break
    if not pending:
        return best
    tail = ''
    keep = max(map(len, pending)) + 24
    source = criteria_blocks(db, row['publication_id'], terms)
    block = next(source, '')
    for following in source:
        text = tail + block + following[:24]
        best, pending = first_match(text, pending, keywords, best)
        if not pending:
            return best
        tail, block = (tail + block)[-keep:], following
    return first_match(tail + block, pending, keywords, best)[0]


def first_match(text, pending, keywords, best):
    folded = text.casefold()
    for i, word in enumerate(pending):
        start = folded.find(word)
        if start >= 0:
            return {'keyword': keywords[word], 'field': 'criteria',
                    'excerpt': excerpt(text, folded, start, word)}, pending[:i]
    return best, pending


def excerpt(text, folded, start, word):
    end = start + len(word)
    if len(text) != len(folded):
        # A match can even begin or end inside an expansion such as ß → ss.
        offset = 0
        for i, char in enumerate(text):
            if offset <= start:
                first = i
            offset += len(char.casefold())
            if offset >= end:
                start, end = first, i + 1
                break
    return text[max(0, start - 24):end + 24]


def alerts(db, actor, now, before, limit, funds=None, *, reason=None, new=False, saved=False):
    rules = subscriptions(db, actor)
    prefs = preferences(db, actor)
    items = []
    counts = dict.fromkeys(OPPORTUNITY_REASONS, 0)
    earliest = more = None
    total = new_total = saved_total = 0
    # Only the paged view needs saved versions that are no longer alerts.
    candidates = matches(db, actor, now, rules, prefs, funds=funds, include_saved=bool(limit))
    for row, terms, match, keyword in candidates:
        live = bool(match and not row['dismissed'])
        unseen = live and not row['seen']
        # The lobby reports only new alerts. List tabs cover all live alerts, across pages.
        if live and (limit or unseen):
            counts[match] += 1
            if match == 'priority' and (earliest is None or terms['priority_until'] < earliest):
                earliest = terms['priority_until']
        if not limit:
            continue
        new_total += unseen
        saved_total += bool(row['bookmark_id'])
        if (saved and not row['bookmark_id']) or (not saved and not live):
            continue
        if (new and not unseen) or (reason and reason != match):
            continue
        total += 1
        if before and row['seq'] >= before:
            continue
        if len(items) == limit:
            more = items[-1]['seq']
            continue
        item = {key: row[key] for key in ('seq', 'task_id', 'version', 'publisher', 'title', 'reward_g', 'deposit_g')}
        item.update({k: terms[k] for k in LABELS if k in terms})
        if 'official' in terms:
            item['official'] = terms['official']
        if live and match == 'keyword':
            item['keyword_match'] = keyword
        items.append(item | {'reason': match, 'duration_seconds': terms['duration_seconds'],
                             'seen': bool(row['seen']), 'dismissed': bool(row['dismissed']),
                             'bookmark_id': row['bookmark_id'],
                             'priority_until': terms['priority_until'] if match == 'priority' else None})
    summary = {'reason_counts': counts}
    if earliest:
        summary['earliest_priority_until'] = earliest
    if not limit:
        return summary | {'total': sum(counts.values())}
    return summary | {'total': total, 'new_total': new_total, 'saved_total': saved_total,
                      'subscriptions': rules, 'preferences': prefs, 'items': items, 'next_before': more}


def latest_extension(db, attempt):
    row = db.execute('''SELECT result FROM events WHERE object_id=? AND action IN (13,14)
                        ORDER BY id DESC LIMIT 1''', (attempt,)).fetchone()
    return json.loads(row[0]) if row else None


def extension_notice(db, actor, item):
    if item['state'] == 'working':
        last = latest_extension(db, item['attempt_id'])
        if last and 'after_id' in last and last['proposer_id'] != actor:
            item['incoming_extension_seconds'] = last['extension_seconds']


# Same order for the lobby shortcut and the full list.
WORK = '''WITH work AS (
    SELECT t.seq posted,t.id task_id,t.version,t.publisher,a.id attempt_id,a.deadline_at,
           CASE WHEN a.deadline_at<=? THEN 'pending_timeout' ELSE 'working' END state
    FROM tasks t JOIN effective_attempts a ON a.id=t.current_attempt
    WHERE t.state=1 AND a.worker=?
) '''


# Look up deposits and direct child deliveries only after selecting the shortcut or page.
WORK_DETAILS = '''
    (SELECT coalesce(sum(amount_g),0) FROM transfers WHERE destination=b.attempt_id) total_deposit_g,
    (SELECT count(*) FROM contracts child JOIN tasks t ON t.id=child.task_id AND t.version=child.version
     WHERE child.parent_attempt_id=b.attempt_id AND t.state=2) child_reviews'''


def work_summary(db, actor, now):
    counts = work_counts(db, actor, now)
    total = sum(counts.values())
    if not total:
        return {'total': 0, 'counts': counts, 'first': None}

    def shortcut(state):
        item = current_work(db, actor, now, state)
        item['pending_timeout'] = item.pop('state') == 'pending_timeout'
        return item

    expired = counts['pending_timeout']
    first = shortcut('pending_timeout' if expired else 'working')
    summary = {'total': total, 'counts': counts, 'first': first, 'as_of': now}
    if expired:
        summary['next_working'] = shortcut('working') if counts['working'] else None
    return summary


def work_counts(db, actor, now):
    counts = {'working': 0, 'pending_timeout': 0}
    counts.update(db.execute(WORK + 'SELECT state,count(*) FROM work GROUP BY state', (tick(db, now), actor)))
    return counts


WORK_ROWS = f'''
    SELECT b.task_id,b.attempt_id,b.version,b.publisher,b.state,b.deadline_at,
           c.title,c.reward_g,c.parent_attempt_id,
           coalesce((SELECT max(event_id) FROM extensions WHERE attempt_id=b.attempt_id),b.attempt_id) seq,
           {WORK_DETAILS}
    FROM batch b JOIN contracts c ON c.task_id=b.task_id AND c.version=b.version
    ORDER BY b.deadline_at,b.posted'''


def current_work(db, actor, now, state='working'):
    # Filter before limiting: even a full page of expired attempts must not hide this one.
    sql = ''', batch AS (
                 SELECT * FROM work WHERE state=? ORDER BY deadline_at,posted LIMIT 1
             ) '''
    row = db.execute(WORK + sql + WORK_ROWS, (tick(db, now), actor, state)).fetchone()
    if row is None:
        return None
    item = dict(row)
    del item['seq']
    item['remaining_seconds'] = max(0, (item['deadline_at'] - tick(db, now)) // 1000)
    extension_notice(db, actor, item)
    return item


def work(db, actor, before, now, page):
    counts = work_counts(db, actor, now)
    # A cursor names the original attempt or the precise extension viewed on that page.
    sql = ''', cursor AS (
                 SELECT coalesce(x.deadline_at,a.deadline_at),t.seq
                 FROM (SELECT ? id) p LEFT JOIN extensions x ON x.event_id=p.id
                 JOIN attempts a ON a.id=coalesce(x.attempt_id,p.id)
                 JOIN tasks t ON t.id=a.task_id WHERE a.worker=?
             ), batch AS (
                 SELECT * FROM work WHERE ?=0 OR (deadline_at,posted)>(SELECT * FROM cursor)
                 ORDER BY deadline_at,posted LIMIT ?
             ) '''
    at = tick(db, now)
    result = page(db, WORK + sql + WORK_ROWS, (at, actor, before, actor, before))
    if not before and counts['pending_timeout'] and counts['working']:
        result['next_working'] = current_work(db, actor, now)
    for item in result['items']:
        extension_notice(db, actor, item)
        item['remaining_seconds'] = max(0, (item['deadline_at'] - at) // 1000)
    return result | {'total': sum(counts.values()), 'counts': counts}


def mutate(db, actor, action, data, event, now):
    if action == 'set-preferences':
        filters = {k: data[k] for k in FILTERS if k in data}
        saved = json.dumps(filters, ensure_ascii=False) if filters else None
        db.execute('UPDATE members SET discovery_filters=? WHERE id=?', (saved, actor))
        # Keep the rule itself out of the permanent event result.
        return actor, {'preferences_set': bool(filters)}
    if action == 'subscribe':
        keyword = data['keyword'].strip()
        rules = subscriptions(db, actor)
        if any(rule['keyword'].casefold() == keyword.casefold() for rule in rules):
            raise Problem('already_subscribed', 'keyword already present; refresh opportunities', 409)
        db.execute('INSERT INTO subscriptions VALUES (?,?,?)', (actor, event, keyword))
        return event, {'subscription_id': event, 'keyword': keyword}
    if action == 'unsubscribe':
        rule = data['subscription_id']
        if not db.execute('DELETE FROM subscriptions WHERE member_id=? AND subscription_id=?',
                          (actor, rule)).rowcount:
            raise Problem('not_found', 'check subscription_id in opportunities', 404)
        return rule, {'subscription_id': rule}
    if action == 'unbookmark':
        bookmark = data['bookmark_id']
        row = db.execute('''UPDATE opportunity_marks SET bookmark_id=NULL WHERE member_id=? AND bookmark_id=?
                            RETURNING task_id,version''', (actor, bookmark)).fetchone()
        if not row:
            raise Problem('not_found', 'check bookmark_id in opportunities --saved', 404)
        db.execute('''DELETE FROM opportunity_marks WHERE member_id=? AND task_id=? AND version=?
                      AND seen=0 AND dismissed=0''', (actor, row['task_id'], row['version']))
        return row['task_id'], dict(row) | {'bookmark_id': bookmark}

    task = data['task_id']
    match = next(matches(db, actor, now, subscriptions(db, actor), preferences(db, actor), task), None)
    if not match or match[0]['version'] != data['version']:
        raise Problem('state_changed', 'refresh opportunities before marking this version', 409)
    column = {'mark-seen': 'seen', 'bookmark': 'bookmark_id', 'dismiss': 'dismissed'}[action]
    if match[0][column]:
        raise Problem('state_changed', 'already marked; refresh opportunities', 409)
    value = event if action == 'bookmark' else True
    db.execute(f'''INSERT INTO opportunity_marks(member_id,task_id,version,{column}) VALUES (?,?,?,?)
                   ON CONFLICT(member_id,task_id,version) DO UPDATE SET {column}=excluded.{column}''',
               (actor, task, data['version'], value))
    return task, data | {column: value}
