"""Personal, live task alerts. No delivery queue, reservations or implicit reads."""

import json

from .store import Problem

MAX_SUBSCRIPTIONS = 16
FIELDS = {
    'subscribe': {'keyword': 64}, 'unsubscribe': {'subscription_id': 32},
    'opportunities': {'before': int}, 'dismiss': {'task_id': 32, 'version': int},
}


def priority_active(terms, now):
    return (terms['eligible'] == 'priority_then_open' and 'priority_declined_at' not in terms
            and now < terms['priority_until'])


def eligible(actor, row, terms, now):
    if actor == row['publisher']:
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


def matches(db, actor, now, rules, task_id=None):
    # Resolve eligibility at read time: a priority window can end without a write.
    keywords = [rule['keyword'].casefold() for rule in rules]
    sql = '''SELECT t.seq,t.id task_id,t.version,t.publisher,c.title,c.criteria,c.terms,c.reward_g,c.deposit_g
             FROM tasks t JOIN contracts c ON c.task_id=t.id AND c.version=t.version
             WHERE t.state='open' AND t.publisher!=? AND NOT EXISTS (
                 SELECT 1 FROM dismissed_tasks d WHERE d.member_id=? AND d.task_id=t.id AND d.version=t.version)'''
    params = (actor, actor)
    if task_id is not None:
        sql += ' AND t.id=?'
        params += (task_id,)
    for row in db.execute(sql + ' ORDER BY t.seq DESC', params):
        terms = json.loads(row['terms'])
        if not eligible(actor, row, terms, now):
            continue
        if terms['eligible'] == 'target_only':
            reason = 'target'
        elif priority_active(terms, now):
            reason = 'priority'
        else:
            if not keywords:
                continue
            title, criteria = row['title'].casefold(), row['criteria'].casefold()
            if not any(word in title or word in criteria for word in keywords):
                continue
            reason = 'keyword'
        yield row, terms, reason


def alerts(db, actor, now, before, limit):
    rules = subscriptions(db, actor)
    items = []
    total = 0
    more = None
    for row, terms, reason in matches(db, actor, now, rules):
        total += 1
        if not limit or (before and row['seq'] >= before):
            continue
        if len(items) == limit:
            more = items[-1]['seq']
            continue
        item = {key: row[key] for key in ('seq', 'task_id', 'version', 'publisher', 'title', 'reward_g', 'deposit_g')}
        items.append(item | {'reason': reason, 'duration_seconds': terms.get('duration_seconds'),
                             'priority_until': terms['priority_until'] if reason == 'priority' else None})
    if not limit:
        return {'total': total}
    return {'subscriptions': rules, 'total': total, 'items': items, 'next_before': more}


def work(db, actor, now):
    first = db.execute('''SELECT t.id task_id,a.id attempt_id,a.deadline_at,count(*) OVER () total
                          FROM tasks t JOIN effective_attempts a ON a.id=t.current_attempt
                          WHERE t.state='working' AND a.worker=?
                          ORDER BY a.deadline_at NULLS LAST,t.seq LIMIT 1''', (actor,)).fetchone()
    if not first:
        return {'total': 0, 'first': None}
    overdue = bool(first['deadline_at'] and first['deadline_at'] <= now)
    item = dict(first)
    total = item.pop('total')
    return {'total': total, 'first': item | {'pending_timeout': overdue}}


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
    task = data['task_id']
    match = next(matches(db, actor, now, subscriptions(db, actor), task), None)
    if not match or match[0]['version'] != data['version']:
        raise Problem('state_changed', 'refresh opportunities before dismissing', 409)
    db.execute('INSERT INTO dismissed_tasks VALUES (?,?,?)', (actor, task, data['version']))
    return task, {'task_id': task, 'version': data['version']}
