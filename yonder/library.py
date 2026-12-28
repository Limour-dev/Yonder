"""Guild articles and revisions."""

from . import manuscripts, originals, references
from .store import Problem
MISSING = ('not_found', 'check the published article ID in search', 404)





def historical_hit(db, event, keyword):
    # A detached note can match one frame, never adjacent prose or a body position.
    if not keyword.startswith('\0') or not references.FRAME.fullmatch(raw := keyword.encode()):
        return False
    _, query = next(references.segments([raw]))
    # As on read, a withdrawn source no longer discloses its old paragraph.
    return db.execute('''SELECT 1 FROM mentions WHERE event_id=? AND offset IS NULL
        AND (kind,node_id,guild_id,object_id)=(?,?,?,?)
        AND (? IS NULL OR (paragraph=? AND object_id IN (SELECT article_id FROM articles)))''',
        (event, *query.address, query.locator, query.locator)).fetchone() is not None




def excerpt(db, event, keyword=''):
    if hit := originals.find(db, event, keyword, excerpt='body'):
        return next(iter(hit.values()))

def historical_notes(db, event):
    notes = []
    for number, target, paragraph, article, relation in db.execute('''
        SELECT m.note_number,m.object_id,m.paragraph,a.article_id,r.relation
        FROM mentions m LEFT JOIN articles a ON a.article_id=m.object_id
        LEFT JOIN article_relations r ON r.article_id=m.event_id AND r.position=m.note_number-1
        WHERE m.event_id=? AND m.offset IS NULL AND m.kind='D' ORDER BY m.note_number''', (event,)):
        note = dict(article_id=target, article_status='published' if article else 'withdrawn')
        if article and paragraph:
            note['paragraph'] = paragraph
        if relation:
            note['relation'] = relation
        if number:
            note['number'] = number
        notes.append(note)
    return notes


def sources(db, article, *, source_id=None, revisions=False, identify=False):
    details = 's.title source_title,s.author source_author_id,' if identify else ''
    sql = f'''SELECT c.source_id source_article_id,c.relation,{details}
                     CASE WHEN s.article_id IS NULL THEN 'withdrawn' ELSE 'published' END source_status
              FROM article_relations c LEFT JOIN articles s ON s.article_id=c.source_id
              WHERE c.article_id=?'''
    params = [article]
    if source_id is not None:
        sql += ' AND c.source_id=?'
        params.append(source_id)
    if revisions:
        sql += " AND c.relation='revision'"
    return [dict(row) for row in db.execute(sql + ' ORDER BY c.position', params)]


def work_links(db, actor, data, page):
    # Both kinds of work use immutable event IDs. Resolve both endpoints from
    # live views; a withdrawn source or revoked grant leaves no stub.
    sql = manuscripts.VISIBLE + ''', works(id,author,title) AS NOT MATERIALIZED (
        SELECT draft_id,author_id,NULL FROM visible WHERE author_id IN (?1,?2)
        UNION ALL SELECT article_id,author,title FROM articles WHERE author IN (?1,?2)
    ), edges(work,source,relation) AS (
        SELECT draft_id,parent_draft_id,'continuation' FROM drafts WHERE parent_draft_id IS NOT NULL
        UNION ALL SELECT draft_id,source_id,'citation' FROM draft_citations
        UNION ALL SELECT article_id,draft_id,'draft_source' FROM article_drafts
        UNION ALL SELECT article_id,source_id,relation FROM article_relations
        UNION ALL SELECT event_id,object_id,'mention' FROM mentions JOIN genesis USING(node_id,guild_id)
                  JOIN articles ON article_id=event_id WHERE kind='D'
    ) SELECT w.author author_id,s.author source_author_id,w.title,s.title source_title,
             w.id work,s.id source,group_concat(DISTINCT e.relation) relations,
             w.id || ':' || s.id cursor
      FROM works w JOIN edges e ON e.work=w.id JOIN works s ON s.id=e.source
      WHERE w.author!=s.author'''
    params = [actor, data['member_id']]
    if before := data['before']:
        sql += ' AND (w.id,s.id)<(?,?)'
        params.extend(map(int, before.split(':')))
    # One row per pair, even for several paragraphs or a cited continuation.
    sql += ' GROUP BY w.id,s.id ORDER BY w.id DESC,s.id DESC LIMIT ?'
    result = page(db, sql, params, cursor='cursor')
    for item in result['items']:
        del item['cursor']
        item['relations'] = sorted(item['relations'].split(','))
        for key, prefix in (('work', ''), ('source', 'source_')):
            kind = 'article_id'
            if item[prefix + 'title'] is None:
                del item[prefix + 'title']
                kind = 'draft_id'
            item[prefix + kind] = item.pop(key)
    return result


def article_relations(db, actor, data, page):
    article = data['article_id']
    author = article_author(db, article)
    sql = '''SELECT c.article_id,a.author,a.title,a.published_at*1000 published_at
             FROM article_relations c JOIN articles a USING(article_id) WHERE c.source_id=?'''
    params = [article]
    if relation := data.get('relation'):
        sql += ' AND c.relation=?'
        params.append(relation)
    if before := data['before']:
        sql += ' AND c.article_id<?'
        params.append(before)
    sql += ' GROUP BY c.article_id ORDER BY c.article_id DESC LIMIT ?'
    result = page(db, sql, params, cursor='article_id')
    if relation:
        result['relation'] = relation
    for item in result['items']:
        item['relations'] = sources(db, item['article_id'], source_id=article)
    return dict(article_id=article, author=author, relations=sources(db, article, identify=True),
                historical_notes=historical_notes(db, article),
                draft_sources=manuscripts.visible_sources(db, actor, article)) | result


def revision_updates(db, actor, data, page):
    sql = '''SELECT n.revision_id,a.author,a.published_at*1000 published_at
             FROM revision_notices n JOIN articles a ON a.article_id=n.revision_id WHERE n.member_id=?'''
    params = [actor]
    if before := data['before']:
        sql += ' AND n.revision_id<?'
        params.append(before)
    result = page(db, sql + ' ORDER BY n.revision_id DESC LIMIT ?', params, cursor='revision_id')
    for item in result['items']:
        item['relations'] = sources(db, item['revision_id'], revisions=True)
    return result


def paragraph_range(db, article, number):
    row = db.execute('SELECT start,end FROM article_paragraphs WHERE article_id=? AND paragraph=?',
                     (article, number)).fetchone()
    if not row:
        raise Problem('invalid_paragraph', 'choose a paragraph of this article')
    return row


def query(call):
    db, actor, action, data, now, page = call.db, call.actor, call.action, call.data, call.now, call.page
    if action == 'article-watches':
        before = data.get('before', 0)
        return page(db, '''SELECT article_id FROM revision_watches WHERE member_id=?
                           AND (?=0 OR article_id<?) ORDER BY article_id DESC LIMIT ?''',
                    (actor, before, before), cursor='article_id')
    if action == 'work-links':
        return work_links(db, actor, data, page)
    if action == 'article-relations':
        return article_relations(db, actor, data, page)
    if action == 'revision-updates':
        return revision_updates(db, actor, data, page)
    if action == 'article':
        row = db.execute(f'''SELECT a.article_id,author,published_at*1000 published_at,title,body_bytes,
                                    (SELECT max(paragraph) FROM article_paragraphs WHERE article_id=a.article_id) paragraph_count,
                                    EXISTS(SELECT 1 FROM guest_articles g WHERE g.article_id=a.article_id) guest_readable
                             FROM articles a WHERE a.article_id=?''',
                         (data['article_id'],)).fetchone()
        if not row:
            raise Problem(*MISSING)
        result = dict(row, guest_readable=bool(row['guest_readable']))
        result['relations'] = sources(db, row['article_id'], identify=True)
        result['historical_notes'] = historical_notes(db, row['article_id'])
        result['draft_sources'] = manuscripts.visible_sources(db, actor, row['article_id'])
        start = 0
        if number := data.get('paragraph'):
            start, end = paragraph_range(db, row['article_id'], number)
            result.update(paragraph=number, body_bytes=end - start)
        return originals.detail(db, result, ref='article_id', start=start)

    keyword = data.get('keyword', '')
    before = data['before']
    author = actor if data.get('mine') else None
    sql = f'''SELECT seq,article_id,author,published_at*1000 published_at,title,
                     EXISTS(SELECT 1 FROM guest_articles g WHERE g.article_id=a.article_id) guest_readable
              FROM articles a WHERE (?=0 OR seq<?) AND (? IS NULL OR author=?)'''
    params = [before, before, author, author]
    if draft := data.get('draft_id'):
        manuscripts.require(db, actor, draft)
        sql = manuscripts.DERIVED + sql + ' AND a.article_id IN (SELECT article_id FROM derived)'
        params = [actor, draft, *params]
    needle = keyword.encode().lower()

    def match(row):
        hit = originals.passage(db, row['article_id'], keyword) if keyword else None
        if not hit and (needle in row['title'].encode().lower() or historical_hit(db, row['article_id'], keyword)):
            hit = dict(excerpt=excerpt(db, row['article_id']))
        if hit:
            return dict(row, guest_readable=bool(row['guest_readable']), **hit)

    return originals.matching_page(db.execute(sql + ' ORDER BY seq DESC', params), match, limit=data.get('page_size'))


def article_author(db, article):
    # Check the live source in the current transaction. A receipt alone is not a publication.
    row = db.execute('SELECT author FROM articles WHERE article_id=?', (article,)).fetchone()
    if not row:
        raise Problem(*MISSING)
    return row['author']






def mutate(call, event):
    db, actor, action, data, now = call.db, call.actor, call.action, call.data, call.now
    if action in ('watch-article', 'unwatch-article'):
        article = data['article_id']
        if action == 'watch-article':
            article_author(db, article)
            db.execute('INSERT OR IGNORE INTO revision_watches(member_id,article_id) VALUES (?,?)', (actor, article))
        else:
            db.execute('DELETE FROM revision_watches WHERE member_id=? AND article_id=?', (actor, article))
        return article, dict(article_id=article)
    if action == 'mark-revision':
        removed = db.execute('DELETE FROM revision_notices WHERE member_id=? AND revision_id=?',
                             (actor, data['revision_id']))
        if not removed.rowcount:
            raise Problem('not_found', 'choose a pending revision from revision-updates', 404)
        return data['revision_id'], data

    if action == 'article-access':
        article = data['article_id']
        if article_author(db, article) != actor:
            raise Problem('forbidden', 'only the author can change guest access', 403)
        share = 'share_with_guests' in data
        if share:
            db.execute('''INSERT INTO guest_articles(article_id,grant_id) VALUES (?,?)
                          ON CONFLICT(article_id) DO UPDATE SET grant_id=excluded.grant_id''', (article, event))
        else:
            db.execute('DELETE FROM guest_articles WHERE article_id=?', (article,))
        return article, dict(article_id=article, guest_readable=share)

    if action == 'withdraw-article':
        article = data['article_id']
        deleted = db.execute('DELETE FROM articles WHERE article_id=? AND author=?', (article, actor))
        if not deleted.rowcount:
            raise Problem(*MISSING)
        db.execute('DELETE FROM main.originals WHERE event_id=?', (article,))
        return article, {'article_id': article, 'published': False}

    return publish_article(db, actor, data, event, now)


def publish_article(db, actor, data, event, now):
    links = []
    for position, item in enumerate(data.get('relations', ())):
        source = int(item['source_article_id'], 16)
        author = article_author(db, source)
        relation = item['relation']
        if author != actor:
            raise Problem('forbidden', 'only the source author can revise', 403)
        links.append((event, position, source, relation))

    drafts = manuscripts.source_rows(db, actor, event, data.get('draft_sources', ()))
    size = originals.save(db, event, data['body'])
    db.execute('''INSERT INTO articles(article_id,author,published_at,title,body_bytes)
                  VALUES (?,?,?,?,?)''', (event, actor, now // 1000, data.get('title', ''), size))
    originals.index_paragraphs(db, event)
    db.executemany('INSERT INTO article_drafts VALUES (?,?,?,?)', drafts)
    if links:
        db.executemany('INSERT INTO article_relations VALUES (?,?,?,?)', links)
        db.execute('''INSERT INTO revision_notices(member_id,revision_id)
                      SELECT DISTINCT w.member_id,c.article_id FROM article_relations c
                      JOIN revision_watches w ON w.article_id=c.source_id
                      WHERE c.article_id=? AND c.relation='revision' AND w.member_id!=?''',
                   (event, actor))
    # A replayable receipt must not expose draft links after the writer loses access.
    return event, dict(article_id=event, published=True, relations=data.get('relations', []))
