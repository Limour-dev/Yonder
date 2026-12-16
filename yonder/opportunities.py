"""Personal, live task alerts. No delivery queue, reservations or implicit reads."""

import json

from .arbitration import roster
from .common import OPPORTUNITY_REASONS
from .moderation import restricted
from .store import Problem, balance

MAX_SUBSCRIPTIONS = 16
FIELDS = {
    'subscribe': {'keyword': 64}, 'unsubscribe': {'subscription_id': 32},
    'opportunities': {'before': int}, 'unbookmark': {'bookmark_id': 32},
    **{action: {'task_id': 32, 'version': int} for action in ('mark-seen', 'bookmark', 'dismiss')},
    'work': {'before': int},
}


def priority_active(terms, now):
    return (terms['eligible'] == 'priority_then_open' and 'priority_declined_at' not in terms
            and now < terms['priority_until'])


def deposit_limit(db, actor, now, funds=None):
    if restricted(db, actor, 'take', now):
        return 0
    return funds['available_g'] if funds is not None else balance(db, 'wallet:' + actor)


def eligible(actor, row, terms, now):
    if actor == terms.get('official', {}).get('authorizer_id'):
        return False
    if actor == row['publisher'] or actor in roster(terms.get('arbitration', {})):
        return False
    if terms['eligible'] == 'one_other_member':
        return True
    members = terms['member_filter']
    if actor in members['excluded_member_ids']:
        return False
    return (actor == members['target_member_id'] or terms['eligible'] == 'open_except' or
            (terms['eligible'] == 'priority_then_open' and not priority_active(terms, now)))


def subscriptions(db, actor):
    return [dict(row) for row in db.execute('''SELECT subscription_id,keyword FROM subscriptions
                                               WHERE member_id=? ORDER BY rowid''', (actor,))]


def matches(db, actor, now, rules, task_id=None, funds=None, *, include_saved=False):
    # Resolve eligibility at read time: a priority window can end without a write.
    keywords = [rule['keyword'].casefold() for rule in rules]
    sql = '''SELECT t.seq,t.id task_id,t.version,t.publisher,c.title,c.criteria,c.terms,c.reward_g,c.deposit_g,
                    m.seen,m.dismissed,m.bookmark_id
             FROM tasks t JOIN contracts c ON c.task_id=t.id AND c.version=t.version
             LEFT JOIN opportunity_marks m ON m.member_id=? AND m.task_id=t.id AND m.version=t.version
             WHERE t.state='open' AND t.publisher!=?'''
    params = (actor, actor)
    if task_id is not None:
        sql += ' AND t.id=?'
        params += (task_id,)
    sql += ' AND c.deposit_g<=?'
    params += (deposit_limit(db, actor, now, funds),)
    for row in db.execute(sql + ' ORDER BY t.seq DESC', params):
        terms = json.loads(row['terms'])
        if not eligible(actor, row, terms, now):
            continue
        reason = None
        if terms['eligible'] == 'target_only':
            reason = 'target'
        elif priority_active(terms, now):
            reason = 'priority'
        elif keywords:
            title, criteria = row['title'].casefold(), row['criteria'].casefold()
            if any(word in title or word in criteria for word in keywords):
                reason = 'keyword'
        # A saved version remains retrievable even after dismissal or unsubscribing.
        if (reason and not row['dismissed']) or (include_saved and row['bookmark_id']):
            yield row, terms, reason


def alerts(db, actor, now, before, limit, funds=None, *, reason=None, new=False, saved=False):
    rules = subscriptions(db, actor)
    items = []
    counts = dict.fromkeys(OPPORTUNITY_REASONS, 0)
    earliest = more = None
    total = new_total = saved_total = 0
    # Only the paged view needs saved versions that are no longer alerts.
    for row, terms, match in matches(db, actor, now, rules, funds=funds, include_saved=bool(limit)):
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
        if 'official' in terms:
            item['official'] = terms['official']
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
                      'subscriptions': rules, 'items': items, 'next_before': more}


# Same order for the lobby shortcut and the full list.
WORK = '''WITH work AS (
    SELECT t.seq posted,t.id task_id,t.version,t.publisher,a.id attempt_id,a.deadline_at,
           CASE WHEN a.deadline_at<=? THEN 'pending_timeout' ELSE 'working' END state
    FROM tasks t JOIN effective_attempts a ON a.id=t.current_attempt
    WHERE t.state='working' AND a.worker=?
) '''


def work_summary(db, actor, now):
    first = db.execute(WORK + '''SELECT task_id,attempt_id,deadline_at,state,count(*) OVER () total
                                 FROM work ORDER BY deadline_at,posted LIMIT 1''', (now, actor)).fetchone()
    if not first:
        return {'total': 0, 'first': None}
    item = dict(first)
    total = item.pop('total')
    item['pending_timeout'] = item.pop('state') == 'pending_timeout'
    summary = {'total': total, 'first': item}
    if item['pending_timeout']:
        # The entire first work page may be overdue. Look past it in this same snapshot.
        active = db.execute(WORK + '''SELECT task_id,attempt_id,deadline_at FROM work
                                      WHERE state='working' ORDER BY deadline_at,posted LIMIT 1''',
                            (now, actor)).fetchone()
        summary['next_working'] = dict(active) if active else None
    return summary


def work(db, actor, before, now, page):
    counts = {'working': 0, 'pending_timeout': 0}
    counts.update(db.execute(WORK + 'SELECT state,count(*) FROM work GROUP BY state', (now, actor)))
    # The last lock identifies the exact deadline seen on the previous page,
    # even if that attempt was since extended, submitted or replaced.
    sql = ''', cursor AS (
                 SELECT coalesce(x.deadline_at,a.deadline_at),t.seq
                 FROM transfers l LEFT JOIN extensions x ON x.lock_seq=l.seq
                 JOIN attempts a ON a.id=coalesce(x.attempt_id,l.reference)
                 JOIN tasks t ON t.id=a.task_id
                 WHERE l.seq=? AND l.kind='lock' AND a.worker=?
             ), batch AS (
                 SELECT * FROM work WHERE ?=0 OR (deadline_at,posted)>(SELECT * FROM cursor)
                 ORDER BY deadline_at,posted LIMIT ?
             )
             SELECT b.task_id,b.attempt_id,b.version,b.publisher,b.state,b.deadline_at,
                    c.title,c.reward_g,c.parent_attempt_id,
                    (SELECT max(seq) FROM transfers WHERE destination='deposit:' || b.attempt_id) seq,
                    (SELECT sum(amount_g) FROM transfers WHERE destination='deposit:' || b.attempt_id) total_deposit_g,
                    (SELECT count(*) FROM contracts child JOIN tasks t ON t.id=child.task_id AND t.version=child.version
                     WHERE child.parent_attempt_id=b.attempt_id AND t.state='submitted') child_reviews
             FROM batch b JOIN contracts c ON c.task_id=b.task_id AND c.version=b.version
             ORDER BY b.deadline_at,b.posted'''
    result = page(db, WORK + sql, (now, actor, before, actor, before))
    return result | {'total': sum(counts.values()), 'counts': counts}


def mutate(db, actor, action, data, event, now):
    if action == 'subscribe':
        keyword = data['keyword'].strip()
        rules = subscriptions(db, actor)
        if any(rule['keyword'].casefold() == keyword.casefold() for rule in rules):
            raise Problem('already_subscribed', 'keyword already present; refresh opportunities', 409)
        if len(rules) >= MAX_SUBSCRIPTIONS:
            raise Problem('subscription_limit', 'unsubscribe from a keyword first', 409)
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
        return row['task_id'], dict(row) | {'bookmark_id': bookmark}

    task = data['task_id']
    match = next(matches(db, actor, now, subscriptions(db, actor), task), None)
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
