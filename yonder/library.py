"""Guild articles and revisions."""

from . import manuscripts, originals, statements
from .store import Problem

MISSING = ('not_found', 'check the published article ID in search', 404)


def doorway(call):
    keys = call.data.keys() & {'share_with_guild', 'member_id', 'object_id', 'space_id', 'share_with_guests'}
    if len(keys) > 1:
        raise Problem('invalid_fields', 'choose one doorway per opening')
    if not keys:
        return {}
    key = keys.pop()
    if key == 'share_with_guild':
        from .store import public_stream
        return dict(space_id=public_stream(call.db))
    return {key: call.data[key]}


def open_work(call, event, article):
    from . import rights
    route = doorway(call)
    if not route and call.action == 'publish-article':
        return {}  # Only the author, until explicitly opened.
    if not route:
        raise Problem('invalid_fields', 'choose O, S or U')
    key, target = next(iter(route.items()))
    if key == 'share_with_guests':
        rights.issue(call.db, call.actor, article, None, 'guest', event)
        return dict(guest_readable=True)
    source = {'object_id': 'custody WHERE id', 'member_id': 'identities WHERE id', 'space_id': 'spaces WHERE space_id'}[key]
    if not call.db.execute(f'SELECT 1 FROM {source}=?', (target,)).fetchone():
        raise Problem('not_found', 'choose a valid doorway; a subject cannot be held', 404)
    rights.issue(call.db, call.actor, article, target, 'read', event, via=key == 'space_id')
    return route


def require(db, actor, article):
    if not db.execute('SELECT 1 FROM readable_works WHERE article_id=? AND reader=?', (article, actor)).fetchone():
        raise Problem('not_found', 'no readable edition: check personal access, direct custody or current entry', 404)

def excerpt(db, event, keyword=''):
    if hit := originals.find(db, event, keyword, excerpt='body'):
        return next(iter(hit.values()))


def sources(db, actor, article, *, identify=False):
    details = ",CASE WHEN text_available(s.article_id) THEN s.title ELSE '' END source_title,s.author source_author_id" if identify else ''
    sql = f'''SELECT c.target source_article_id,'revision' relation{details}
              FROM expression_links c JOIN published s ON s.article_id=c.target
              WHERE c.expression=? AND c.predicate='修订' AND c.target IN
              (SELECT article_id FROM readable_works WHERE reader=?) ORDER BY c.position'''
    return [dict(row) for row in db.execute(sql, (article, actor))]


def provenance(db, actor, article):
    return dict(relations=sources(db, actor, article, identify=True),
                draft_sources=manuscripts.visible_sources(db, actor, article))


def revision_updates(call):
    db, actor, data = call.db, call.actor, call.data
    sql = '''SELECT n.revision_id,a.author,a.published_at*1000 published_at
             FROM unread_links n JOIN published a ON a.article_id=n.revision_id WHERE n.member_id=?'''
    params = [actor]
    if before := data['before']:
        sql += ' AND n.revision_id<?'
        params.append(before)
    result = call.page(db, sql + ' ORDER BY n.revision_id DESC LIMIT ?', params, cursor='revision_id')
    for item in result['items']:
        item['relations'] = sources(db, actor, item['revision_id'])
    return result


def watches(call):
    before = call.data.get('before', 0)
    return call.page(call.db, '''SELECT article_id FROM subscriptions WHERE member_id=?
                                 AND (?=0 OR article_id<?) ORDER BY article_id DESC LIMIT ?''',
                     (call.actor, before, before), cursor='article_id')


def read_article(call):
    db, article = call.db, call.data['article_id']
    require(db, call.actor, article)
    row = db.execute('''SELECT a.article_id,author,published_at*1000 published_at,CASE WHEN text_available(a.article_id) THEN title ELSE '' END title,body_bytes,
                               CASE WHEN text_available(a.article_id) THEN (SELECT max(paragraph) FROM paragraphs
                                   WHERE root_id=a.root_id) ELSE 0 END paragraph_count,
                               EXISTS(SELECT 1 FROM guest_shelf g WHERE g.article_id=a.article_id) guest_readable
                        FROM published a WHERE a.article_id=?''', (article,)).fetchone()
    if not row:
        raise Problem(*MISSING)
    result = dict(row, guest_readable=bool(row['guest_readable'])) | provenance(db, call.actor, article)
    for door, target in db.execute('SELECT doorway,min(subject) FROM work_paths WHERE article_id=? AND reader=? GROUP BY doorway',
                                   (article, call.actor)):
        if door == 'U':
            result['personal'] = True
        else:
            result['via_space_id' if door == 'S' else 'via_object_id'] = target
    if roles := statements.work_roles(db, article):
        result['roles'] = roles
    return originals.ARTICLE.detail(db, result, call.data.get('paragraph'))


def search(call, method=None):
    db, actor, data = call.db, call.actor, call.data
    keyword = data.get('keyword', '')
    before = data['before']
    author = actor if data.get('mine') else None
    sql = '''SELECT seq,article_id,author,published_at*1000 published_at,title,
                     EXISTS(SELECT 1 FROM guest_shelf g WHERE g.article_id=a.article_id) guest_readable
              FROM published a WHERE (?=0 OR seq<?) AND (? IS NULL OR author=?)'''
    params = [before, before, author, author]
    if draft := data.get('draft_id'):
        manuscripts.require(db, actor, draft)
        sql = manuscripts.VISIBLE.format(actor='?1') + manuscripts.DERIVED + sql + ' AND a.article_id IN (SELECT article_id FROM derived)'
        params = [actor, draft, *params]
    sql += ' AND a.article_id IN (SELECT article_id FROM readable_works WHERE reader=?)'
    params.append(actor)
    if route := doorway(call):
        key, target = next(iter(route.items()))
        # A reader can test their own paths, not another reader's grants.
        sql += ''' AND EXISTS(SELECT 1 FROM work_paths p WHERE p.article_id=a.article_id AND p.reader=?
                   AND p.subject=? AND p.doorway=?)'''
        params.extend((actor, target, {'space_id':'S', 'member_id':'U', 'object_id':'O'}[key]))
    if method:
        sql += """ AND EXISTS (SELECT 1 FROM mentions WHERE event_id=a.article_id
                  AND kind='Q' AND selection IS NOT NULL AND node_id=? AND guild_id=?)"""
        params.extend((call.guild['node_id'], call.guild['guild_id']))
    needle = keyword.encode().lower()

    def match(row):
        event = row['article_id']
        if originals.faded(db, event):
            return
        item = dict(row, guest_readable=bool(row['guest_readable']))
        if method:
            if not (found := method(event)):
                return
            offset, item['method_roles'] = found
            if not keyword:
                paragraph = originals.ARTICLE.containing(db, event, offset, offset + 1)
                return item | dict(matched_paragraph=paragraph.number, excerpt=paragraph.excerpt(db, event, offset))
        if keyword and (hit := originals.passage(db, event, keyword, originals.ARTICLE)):
            return item | hit
        if needle in row['title'].encode().lower():
            return item | dict(excerpt=excerpt(db, event))

    return originals.matching_page(db.execute(sql + ' ORDER BY seq DESC', params), match, limit=data.get('page_size'))


def article_author(db, article):
    # Check the live source in the current transaction. A receipt alone is not a publication.
    row = db.execute('SELECT author FROM published WHERE article_id=?', (article,)).fetchone()
    if not row:
        raise Problem(*MISSING)
    return row['author']


def watch(call, event):
    article = call.data['article_id']
    if call.action == 'watch-article':
        require(call.db, call.actor, article)
    return article, dict(article_id=article)


def mark_revision(call, event):
    revision = call.data['revision_id']
    if not call.db.execute('SELECT 1 FROM unread_links WHERE member_id=? AND revision_id=?', (call.actor, revision)).fetchone():
        raise Problem('not_found', 'choose a pending revision from revision-updates', 404)
    return revision, call.data


def add_access(call, event):
    db, article = call.db, call.data['article_id']
    if article_author(db, article) != call.actor:
        raise Problem('forbidden', 'only the author can add reading paths', 403)
    return article, dict(article_id=article) | open_work(call, event, article)


def publish(call, event):
    db, actor, data = call.db, call.actor, call.data
    relations = data.get('relations', [])
    links = revision_links(db, actor, event, relations)
    drafts = manuscripts.source_rows(db, actor, event, data.get('draft_sources', ()))

    originals.leave(call, event, event, 'work')
    opening = open_work(call, event, event)
    db.executemany("INSERT INTO expression_links VALUES (?,'取材',?,?,?)", drafts)
    if links:
        db.executemany("INSERT INTO expression_links VALUES (?,'修订',?,?,NULL)", links)

    # A replayable receipt must not expose draft links after the writer loses access.
    receipt = dict(article_id=event, published=True, relations=relations) | opening | statements.receipt(data)
    if 'publish_commands' in data:
        receipt['published_commands'] = data['publish_commands']
    return event, receipt


def revision_links(db, actor, event, relations):
    links = []
    for position, item in enumerate(relations):
        source = int(item['source_article_id'], 16)
        if article_author(db, source) != actor:
            raise Problem('forbidden', 'only the source author can revise', 403)
        links.append((event, position, source))
    return links


READS = {
    'search': search,
    'article': read_article,
    'article-watches': watches,
    'revision-updates': revision_updates,
}

WRITES = {
    'watch-article': watch,
    'unwatch-article': watch,
    'mark-revision': mark_revision,
    'article-access': add_access,
    'publish-article': publish,
}


def query(call):
    return READS[call.action](call)


def mutate(call, event):
    return WRITES[call.action](call, event)
