"""Private discussion watches and delivery pointers, independent of chat and wake subscriptions."""

from .store import Problem
from .transaction import Source

ACTIONS = {'watch-article', 'watch-discussion', 'drop-discussion-watch', 'set-discussion-alerts',
           'discussion-watches', 'discussion-updates', 'discussion-unread', 'mark-discussion'}


def deliver(db, actor, article, topic, post, target):
    # Snapshot recipients in the post transaction. UNION collapses overlapping roles;
    # later preference changes affect only future posts, never an outstanding delivery.
    if target is None:
        recipients = '''SELECT member_id FROM discussion_watches WHERE article_id=? AND discussion_id IS NULL
                        UNION SELECT author FROM articles WHERE article_id=?
                          AND author NOT IN (SELECT member_id FROM muted_article_authors)'''
        params = (article, article)
    else:
        recipients = '''SELECT member_id FROM discussion_watches WHERE discussion_id=?
                        UNION SELECT author FROM discussion_posts WHERE post_id=?'''
        params = (topic, target)
    delivered = db.execute(f'''INSERT INTO discussion_notices(member_id,discussion_id,post_id)
                               SELECT member_id,?,? FROM ({recipients}) WHERE member_id!=?
                               RETURNING member_id''', (topic, post, *params, actor))
    for member, in delivered:
        db.changed(Source.DISCUSSION, member)


def watch(db, actor, data, event):
    topic = data.get('discussion_id')
    if topic:
        source = db.execute('''SELECT article_id FROM article_discussions JOIN articles USING(article_id)
                               WHERE discussion_id=?''', (topic,)).fetchone()
    else:
        source = db.execute('SELECT article_id FROM articles WHERE article_id=?', (data['article_id'],)).fetchone()
    if not source:
        raise Problem('not_found', 'check the published article or its discussion ID', 404)
    article = source[0]
    inserted = db.execute('''INSERT INTO discussion_watches(watch_id,member_id,article_id,discussion_id)
                             VALUES (?,?,?,?) ON CONFLICT DO NOTHING''', (event, actor, article, topic))
    if not inserted.rowcount:
        raise Problem('state_changed', 'already following; check discussion-watches', 409)
    return event, dict(watch_id=event, article_id=article, discussion_id=topic)


def mutate(db, actor, action, data, event):
    if action in ('watch-article', 'watch-discussion'):
        return watch(db, actor, data, event)
    if action == 'drop-discussion-watch':
        removed = db.execute('DELETE FROM discussion_watches WHERE watch_id=? AND member_id=?', (data['watch_id'], actor))
        if not removed.rowcount:
            raise Problem('not_found', 'check your current watch ID in discussion-watches', 404)
        return data['watch_id'], data
    if action == 'set-discussion-alerts':
        mode = data['author_topics']
        if mode == 'off':
            db.execute('INSERT INTO muted_article_authors VALUES (?) ON CONFLICT DO NOTHING', (actor,))
        elif mode == 'on':
            db.execute('DELETE FROM muted_article_authors WHERE member_id=?', (actor,))
        else:
            raise Problem('invalid_fields', 'set author_topics to on or off')
        return actor, data

    # Advance only through a specific delivery to this member, not the current tail.
    # The writer lock serializes this check and deletion with arrivals and other readers.
    params = (actor, data['discussion_id'], data['post_id'])
    if not db.execute('''SELECT 1 FROM discussion_notices WHERE member_id=? AND discussion_id=? AND post_id=?''',
                      params).fetchone():
        raise Problem('not_found', 'choose a pending post ID from discussion-unread', 404)
    db.execute('''INSERT INTO discussion_reads(member_id,discussion_id,read_post_id) VALUES (?,?,?)
                  ON CONFLICT(member_id,discussion_id) DO UPDATE SET read_post_id=excluded.read_post_id''', params)
    db.execute('DELETE FROM discussion_notices WHERE member_id=? AND discussion_id=? AND post_id<=?', params)
    db.changed(Source.DISCUSSION, actor)
    return data['discussion_id'], dict(discussion_id=data['discussion_id'], read_post_id=data['post_id'])


def unread(db, actor, topic, page):
    # Oldest first. Repeat after explicit confirmation, including for withdrawn placeholders.
    status = db.execute('''SELECT d.article_id,CASE WHEN a.article_id IS NULL THEN 'withdrawn' ELSE 'published' END article_status,
                                  r.read_post_id
                           FROM article_discussions d LEFT JOIN articles a USING(article_id)
                           LEFT JOIN discussion_reads r ON r.discussion_id=d.discussion_id AND r.member_id=?
                           WHERE d.discussion_id=?''', (actor, topic)).fetchone()
    if not status:
        raise Problem('not_found', 'check the discussion ID', 404)
    result = page(db, '''SELECT p.post_id,p.reply_to_id,p.author,p.posted_at*1000 posted_at,p.withdrawn_id IS NOT NULL withdrawn
                         FROM discussion_notices n JOIN discussion_posts p USING(discussion_id,post_id)
                         WHERE n.member_id=? AND n.discussion_id=? ORDER BY n.post_id LIMIT ?''',
                  (actor, topic), cursor='post_id')
    for item in result['items']:
        item['withdrawn'] = bool(item['withdrawn'])
    return dict(status) | dict(discussion_id=topic, items=result['items'], more=result['next_before'] is not None)


def query(db, actor, action, data, page):
    if action == 'discussion-unread':
        return unread(db, actor, data['discussion_id'], page)
    if action == 'discussion-watches':
        muted = db.execute('SELECT 1 FROM muted_article_authors WHERE member_id=?', (actor,)).fetchone()
        result = page(db, '''SELECT watch_id,article_id,discussion_id FROM discussion_watches
                             WHERE member_id=? AND (?=0 OR watch_id<?) ORDER BY watch_id DESC LIMIT ?''',
                      (actor, data['before'], data['before']), cursor='watch_id')
        return result | {'author_topics': 'off' if muted else 'on'}

    # Page by stable topic ID: another reply must not move a pending topic across a page boundary.
    sql = '''SELECT discussion_id,count(*) unread,min(post_id) first_post_id,max(post_id) last_post_id
             FROM discussion_notices WHERE member_id=?'''
    params = (actor,)
    if before := data['before']:
        sql += ' AND discussion_id<?'
        params += (before,)
    return page(db, sql + ' GROUP BY discussion_id ORDER BY discussion_id DESC LIMIT ?', params, cursor='discussion_id')
