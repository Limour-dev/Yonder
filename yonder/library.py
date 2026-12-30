"""Guild articles and revisions."""

from . import mailbox, manuscripts, originals, references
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


def sources(db, article, *, source_id=None, identify=False):
    details = 's.title source_title,s.author source_author_id,' if identify else ''
    sql = f'''SELECT c.source_id source_article_id,c.relation,{details}
                     CASE WHEN s.article_id IS NULL THEN 'withdrawn' ELSE 'published' END source_status
              FROM article_relations c LEFT JOIN articles s ON s.article_id=c.source_id
              WHERE c.article_id=?'''
    params = [article]
    if source_id is not None:
        sql += ' AND c.source_id=?'
        params.append(source_id)
    return [dict(row) for row in db.execute(sql + ' ORDER BY c.position', params)]


def work_links(call):
    db, actor, data = call.db, call.actor, call.data
    # A draft link already carries both authors. Article links need a live
    # publication at both ends; a withdrawn article leaves no stub here.
    sql = manuscripts.VISIBLE.format(actor='?1') + ''', article_links(work,source,relation) AS (
        SELECT article_id,source_id,relation FROM article_relations
        UNION ALL SELECT event_id,object_id,'mention' FROM mentions JOIN genesis USING(node_id,guild_id) WHERE kind='D'
    ), links(work,source,author_id,source_author_id,title,source_title,relation) AS (
        SELECT draft_id,parent_draft_id,author_id,parent_author,NULL,NULL,'continuation' FROM continuations
        UNION ALL SELECT draft_id,source_id,author_id,source_author,NULL,NULL,'citation' FROM citations
        UNION ALL SELECT article_id,draft_id,author,source_author,title,NULL,'draft_source'
                  FROM publications JOIN articles USING(article_id)
        UNION ALL SELECT work,source,w.author,s.author,w.title,s.title,relation FROM article_links
                  JOIN articles w ON w.article_id=work JOIN articles s ON s.article_id=source
    ) SELECT author_id,source_author_id,title,source_title,work,source,group_concat(DISTINCT relation) relations,
             work || ':' || source cursor
      FROM links WHERE author_id IN (?1,?2) AND source_author_id IN (?1,?2) AND author_id!=source_author_id'''
    params = [actor, data['member_id']]
    if before := data['before']:
        sql += ' AND (work,source)<(?,?)'
        params.extend(map(int, before.split(':')))
    # One row per pair, even for several paragraphs or a cited continuation.
    sql += ' GROUP BY work,source ORDER BY work DESC,source DESC LIMIT ?'
    result = call.page(db, sql, params, cursor='cursor')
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


def article_relations(call):
    db, actor, data = call.db, call.actor, call.data
    article = data['article_id']
    author = article_author(db, article)
    sql = '''SELECT c.article_id,a.author,a.title,a.published_at*1000 published_at
             FROM article_relations c JOIN articles a USING(article_id) WHERE c.source_id=?'''
    params = [article]
    if before := data['before']:
        sql += ' AND c.article_id<?'
        params.append(before)
    sql += ' GROUP BY c.article_id ORDER BY c.article_id DESC LIMIT ?'
    result = call.page(db, sql, params, cursor='article_id')
    for item in result['items']:
        item['relations'] = sources(db, item['article_id'], source_id=article)
    return dict(article_id=article, author=author) | provenance(db, actor, article) | result


def provenance(db, actor, article):
    return dict(relations=sources(db, article, identify=True),
                historical_notes=historical_notes(db, article),
                draft_sources=manuscripts.visible_sources(db, actor, article))


def revision_updates(call):
    db, actor, data = call.db, call.actor, call.data
    sql = '''SELECT n.revision_id,a.author,a.published_at*1000 published_at
             FROM revision_notices n JOIN articles a ON a.article_id=n.revision_id WHERE n.member_id=?'''
    params = [actor]
    if before := data['before']:
        sql += ' AND n.revision_id<?'
        params.append(before)
    result = call.page(db, sql + ' ORDER BY n.revision_id DESC LIMIT ?', params, cursor='revision_id')
    for item in result['items']:
        item['relations'] = sources(db, item['revision_id'])
    return result


def watches(call):
    before = call.data.get('before', 0)
    return call.page(call.db, '''SELECT article_id FROM revision_watches WHERE member_id=?
                                 AND (?=0 OR article_id<?) ORDER BY article_id DESC LIMIT ?''',
                     (call.actor, before, before), cursor='article_id')


def read_article(call):
    db, article = call.db, call.data['article_id']
    row = db.execute('''SELECT a.article_id,author,published_at*1000 published_at,title,body_bytes,
                               (SELECT max(paragraph) FROM article_paragraphs WHERE article_id=a.article_id) paragraph_count,
                               EXISTS(SELECT 1 FROM guest_articles g WHERE g.article_id=a.article_id) guest_readable
                        FROM articles a WHERE a.article_id=?''', (article,)).fetchone()
    if not row:
        raise Problem(*MISSING)
    result = dict(row, guest_readable=bool(row['guest_readable'])) | provenance(db, call.actor, article)
    return originals.ARTICLE.detail(db, result, call.data.get('paragraph'))


def search(call, method=None):
    db, actor, data = call.db, call.actor, call.data
    keyword = data.get('keyword', '')
    before = data['before']
    author = actor if data.get('mine') else None
    sql = '''SELECT seq,article_id,author,published_at*1000 published_at,title,
                     EXISTS(SELECT 1 FROM guest_articles g WHERE g.article_id=a.article_id) guest_readable
              FROM articles a WHERE (?=0 OR seq<?) AND (? IS NULL OR author=?)'''
    params = [before, before, author, author]
    if draft := data.get('draft_id'):
        manuscripts.require(db, actor, draft)
        sql = manuscripts.DERIVED + sql + ' AND a.article_id IN (SELECT article_id FROM derived)'
        params = [actor, draft, *params]
    if method:
        sql += """ AND EXISTS (SELECT 1 FROM mentions WHERE event_id=a.article_id AND offset IS NOT NULL
                  AND kind='Q' AND selection IS NOT NULL AND node_id=? AND guild_id=?)"""
        params.extend((call.guild['node_id'], call.guild['guild_id']))
    needle = keyword.encode().lower()

    def match(row):
        event = row['article_id']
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
        if needle in row['title'].encode().lower() or historical_hit(db, event, keyword):
            return item | dict(excerpt=excerpt(db, event))

    return originals.matching_page(db.execute(sql + ' ORDER BY seq DESC', params), match, limit=data.get('page_size'))


def article_author(db, article):
    # Check the live source in the current transaction. A receipt alone is not a publication.
    row = db.execute('SELECT author FROM articles WHERE article_id=?', (article,)).fetchone()
    if not row:
        raise Problem(*MISSING)
    return row['author']


def watch(call, event):
    article = call.data['article_id']
    if call.action == 'watch-article':
        article_author(call.db, article)
        call.db.execute('INSERT OR IGNORE INTO revision_watches(member_id,article_id) VALUES (?,?)', (call.actor, article))
    else:
        call.db.execute('DELETE FROM revision_watches WHERE member_id=? AND article_id=?', (call.actor, article))
    return article, dict(article_id=article)


def mark_revision(call, event):
    revision = call.data['revision_id']
    removed = call.db.execute('DELETE FROM revision_notices WHERE member_id=? AND revision_id=?', (call.actor, revision))
    if not removed.rowcount:
        raise Problem('not_found', 'choose a pending revision from revision-updates', 404)
    return revision, call.data


def guest_access(call, event):
    db, article = call.db, call.data['article_id']
    if article_author(db, article) != call.actor:
        raise Problem('forbidden', 'only the author can change guest access', 403)
    share = 'share_with_guests' in call.data
    if share:
        db.execute('''INSERT INTO guest_articles(article_id,grant_id) VALUES (?,?)
                      ON CONFLICT(article_id) DO UPDATE SET grant_id=excluded.grant_id''', (article, event))
    else:
        db.execute('DELETE FROM guest_articles WHERE article_id=?', (article,))
    return article, dict(article_id=article, guest_readable=share)


def withdraw(call, event):
    db, article = call.db, call.data['article_id']
    deleted = db.execute('DELETE FROM articles WHERE article_id=? AND author=?', (article, call.actor))
    if not deleted.rowcount:
        raise Problem(*MISSING)
    db.execute('DELETE FROM main.originals WHERE event_id=?', (article,))
    return article, {'article_id': article, 'published': False}


def publish(call, event):
    db, actor, data = call.db, call.actor, call.data
    relations = data.get('relations', [])
    links = revision_links(db, actor, event, relations)
    drafts = manuscripts.source_rows(db, actor, event, data.get('draft_sources', ()))

    size = originals.save(db, event, data['body'])
    db.execute('''INSERT INTO articles(article_id,author,published_at,title,body_bytes)
                  VALUES (?,?,?,?,?)''', (event, actor, call.now // 1000, data.get('title', ''), size))
    originals.ARTICLE.build(db, event)
    db.executemany('INSERT INTO article_drafts VALUES (?,?,?,?)', drafts)
    if links:
        db.executemany('INSERT INTO article_relations VALUES (?,?,?,?)', links)
        announce_revision(db, actor, event)

    # A replayable receipt must not expose draft links after the writer loses access.
    return event, dict(article_id=event, published=True, relations=relations)


def revision_links(db, actor, event, relations):
    links = []
    for position, item in enumerate(relations):
        source = int(item['source_article_id'], 16)
        if article_author(db, source) != actor:
            raise Problem('forbidden', 'only the source author can revise', 403)
        links.append((event, position, source, item['relation']))
    return links


def announce_revision(db, actor, event):
    mailbox.revised(db, event)
    db.execute('''INSERT INTO revision_notices(member_id,revision_id)
                  SELECT DISTINCT w.member_id,c.article_id FROM article_relations c
                  JOIN revision_watches w ON w.article_id=c.source_id
                  WHERE c.article_id=? AND w.member_id!=?''', (event, actor))


READS = {
    'article': read_article,
    'article-watches': watches,
    'article-relations': article_relations,
    'work-links': work_links,
    'revision-updates': revision_updates,
}

WRITES = {
    'watch-article': watch,
    'unwatch-article': watch,
    'mark-revision': mark_revision,
    'article-access': guest_access,
    'publish-article': publish,
    'withdraw-article': withdraw,
}


def query(call):
    return READS[call.action](call)


def mutate(call, event):
    return WRITES[call.action](call, event)
