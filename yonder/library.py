"""Guild articles, discussions and Q&A, each with its own search scope."""

from . import discussion_inbox, manuscripts, originals
from .codes import label
from .common import ARTICLE_RELATIONS, DISCUSSION
from .parameters import check_fields, cursor_field
from .store import Problem

FIELDS = {
    **discussion_inbox.FIELDS,
    'publish-article': {'title': None, 'body': originals.validate, 'share_with_guild': bool},
    'withdraw-article': {'article_id': 16}, 'article': {'article_id': 16},
    'article-access': {'article_id': 16, 'share_with_guests': bool},
    'article-relations': {'article_id': 16, 'before': int},
    'revision-updates': {'before': int}, 'mark-revision': {'revision_id': 16},
    'search': {'before': int},
    'discuss': {'article_id': 16, 'body': originals.validate, 'share_with_guild': bool},
    'reply-discussion': {'discussion_id': 16, 'reply_to_id': 16, 'body': originals.validate, 'share_with_guild': bool},
    'withdraw-discussion-post': {'post_id': 16},
    'discussions': {'before': int}, 'discussion': {'discussion_id': 16, 'before': int},
    'search-discussions': {'keyword': None, 'before': int},
    'discussion-links': {'article_id': 16, 'before': int},
    'discussion-post': {'post_id': 16},
    'article-draft': {'post_id': 16},
    'ask': {'title': None, 'body': originals.validate, 'share_with_guild': bool},
    'answer': {'question_id': 16, 'body': originals.validate, 'share_with_guild': bool},
    'choose-answer': {'question_id': 16, 'answer_id': 16},
    'questions': {'before': int}, 'question': {'question_id': 16, 'before': int},
    'read-answer': {'answer_id': 16},
}
MISSING = ('not_found', 'check the published article ID in search', 404)
MISSING_QUESTION = ('not_found', 'check the question ID in questions', 404)

# Resolve just the direct citation against live publications in this read snapshot.
# The unique article_id index also serves the IN lookup; no source text is selected.
CITE_STATUS = """CASE WHEN cite_id IS NULL THEN 'none'
                      WHEN cite_id IN (SELECT article_id FROM articles) THEN 'published'
                      ELSE 'withdrawn' END"""
ANSWER_FIELDS = f'seq,answer_id,author,answered_at*1000 answered_at,body_bytes,cite_id,{CITE_STATUS} cite_status'

# The shelf only summarizes availability. Never choose a representative source.
SHELF_STATUS = '''(SELECT CASE WHEN count(*)=0 THEN 'none' WHEN count(s.article_id)=0 THEN 'withdrawn'
                               WHEN count(s.article_id)=count(*) THEN 'published' ELSE 'mixed' END
                   FROM article_citations c LEFT JOIN articles s ON s.article_id=c.source_id
                   WHERE c.article_id=a.article_id)'''
POST_SOURCE = '''c.cite_post_id,CASE WHEN c.cite_post_id IS NULL THEN 'none'
                   WHEN EXISTS (SELECT 1 FROM discussion_posts p WHERE p.post_id=c.cite_post_id
                                AND p.withdrawn_id IS NULL) THEN 'published' ELSE 'withdrawn' END cite_post_status'''

# Counts include placeholders. Withdrawal neither bumps a topic nor moves its page boundary.
REPLY_COUNT = '(SELECT count(*)-1 FROM discussion_posts p WHERE p.discussion_id=d.discussion_id)'
DISCUSSION_STATS = f'''(SELECT count(*) FROM article_discussions d WHERE d.article_id=a.article_id) discussion_count,
                       (SELECT coalesce(sum({REPLY_COUNT}),0) FROM article_discussions d
                        WHERE d.article_id=a.article_id) reply_count,
                       (SELECT p.posted_at*1000 FROM article_discussions d JOIN discussion_posts p ON p.post_id=d.last_post_id
                        WHERE d.article_id=a.article_id ORDER BY d.last_post_id DESC LIMIT 1) last_discussion_at'''

# Only the requested post's body is selected. Resolve direct links, never excerpts or receipts.
POSTS = '''SELECT p.post_id,p.discussion_id,p.author,p.posted_at*1000 posted_at,p.body_bytes,p.paragraph,
                  p.reply_to_id,target.author reply_to_author_id,
                  p.cite_article_id,CASE WHEN p.cite_article_id IS NULL THEN 'none'
                    WHEN source.article_id IS NULL THEN 'withdrawn' ELSE 'published' END cite_article_status,
                  p.cite_post_id,CASE WHEN p.cite_post_id IS NULL THEN 'none'
                    WHEN cited.post_id IS NULL OR cited.withdrawn_id IS NOT NULL THEN 'withdrawn' ELSE 'published' END cite_post_status
           FROM discussion_posts p LEFT JOIN discussion_posts target ON target.post_id=p.reply_to_id
           LEFT JOIN articles source ON source.article_id=p.cite_article_id
           LEFT JOIN discussion_posts cited ON cited.post_id=p.cite_post_id'''


def check_relation(value):
    if value not in ARTICLE_RELATIONS:
        raise Problem('invalid_fields', 'choose citation, revision or response')


def citations(items):
    if not isinstance(items, list) or not items:
        raise Problem('invalid_fields', 'provide citations or omit them')
    optional = {'paragraph': int, 'relation': check_relation, 'cite_post_id': 16}
    for item in items:
        if not isinstance(item, dict):
            raise Problem('invalid_fields', 'cite a published article')
        check_fields(item, {'cite_id': 16, **{k: v for k, v in optional.items() if k in item}})


def validate(action, data, key):
    if action in ('question', 'read-answer', 'discussion-post') and 'body_offset' in data:
        ref = {'question': 'question_id', 'read-answer': 'answer_id', 'discussion-post': 'post_id'}[action]
        return check_fields(data, {ref: 16, 'body_offset': int})
    fields = FIELDS[action].copy()
    cursor_field(action, data, fields)
    if action == 'article-access' and 'guild_only' in data:
        fields = {'article_id': 16, 'guild_only': bool}
    if action in ('search', 'questions', 'question') and 'keyword' in data:
        fields['keyword'] = None
    if action in ('question', 'discussion') and 'preview' in data:
        fields['preview'] = bool
    if action in ('search', 'questions') and 'mine' in data:
        fields['mine'] = bool
    if action == 'questions':
        if 'pending' in data:
            fields['pending'] = bool
        elif 'unanswered' in data:
            fields['unanswered'] = bool
    if action == 'answer' and 'cite_id' in data:
        fields['cite_id'] = 16
    if action == 'article-relations' and 'relation' in data:
        fields['relation'] = check_relation
    if action == 'publish-article' and 'citations' in data:
        fields['citations'] = citations
    if action == 'publish-article' and 'draft_sources' in data:
        fields['draft_sources'] = manuscripts.article_sources
    if action == 'search' and 'draft_id' in data:
        fields['draft_id'] = 16
    if action == 'article' and 'body_offset' in data:
        fields['body_offset'] = int
    if action in ('article', 'discuss', 'reply-discussion') and 'paragraph' in data:
        fields['paragraph'] = int
    if action in ('discuss', 'reply-discussion'):
        fields.update({k: 16 for k in ('cite_article_id', 'cite_post_id') if k in data})
    if action in ('discuss', 'discussions') and 'kind' in data:
        fields['kind'] = 12
    if action == 'discussions' and 'article_id' in data:
        fields['article_id'] = 16
    check_fields(data, fields)


def question_counts(db, actor):
    return dict(db.execute('''SELECT count(*) FILTER (WHERE NOT EXISTS
                                  (SELECT 1 FROM answers a WHERE a.question_id=q.question_id)) unanswered,
                                count(*) FILTER (WHERE author=? AND EXISTS
                                  (SELECT 1 FROM answers a WHERE a.question_id=q.question_id)) pending
                              FROM questions q WHERE chosen_id IS NULL''', (actor,)).fetchone())


def excerpt(db, event, keyword=''):
    """Search results always label the text as an excerpt, even for a short post."""
    if hit := originals.find(db, event, keyword, excerpt='body'):
        text, = hit.values()
        return text


def questions(db, actor, data):
    keyword = data.get('keyword', '')
    pending = data.get('pending', False)
    author = actor if pending or data.get('mine') else None
    before = data['before']
    rows = db.execute('''SELECT q.seq,q.question_id,q.title,q.author,q.asked_at*1000 asked_at,q.chosen_id,
                            (SELECT count(*) FROM answers a WHERE a.question_id=q.question_id) answer_count
                         FROM questions q WHERE (?=0 OR q.seq<?) AND (? IS NULL OR q.author=?)
                           AND (NOT ? OR (q.chosen_id IS NULL AND answer_count>0))
                           AND (NOT ? OR answer_count=0) ORDER BY q.seq DESC''',
                      (before, before, author, author, pending, data.get('unanswered', False)))

    def match(row):
        item = dict(row, matched_answer_id=None, matched_cite_status=None, excerpt=None)
        if not keyword:
            return item
        # A newer matching answer takes precedence over the choice and the question itself.
        sql = f'SELECT answer_id,{CITE_STATUS} FROM answers WHERE question_id=? ORDER BY seq DESC'
        for answer, status in db.execute(sql, (row['question_id'],)):
            if text := excerpt(db, answer, keyword):
                return dict(item, matched_answer_id=answer, matched_cite_status=status, excerpt=text)
        text = excerpt(db, row['question_id'], keyword)
        if not text and keyword.encode().lower() in row['title'].encode().lower():
            text = excerpt(db, row['question_id'])
        if text:
            return dict(item, excerpt=text)

    return originals.matching_page(rows, match)


def question_post(db, ref):
    row = db.execute('''SELECT question_id,title,body_bytes,author,asked_at*1000 asked_at,chosen_id
                        FROM questions WHERE question_id=?''', (ref,)).fetchone()
    if not row:
        raise Problem(*MISSING_QUESTION)
    return dict(row)


def read_answer(db, data):
    row = db.execute(f'SELECT question_id,{ANSWER_FIELDS} FROM answers WHERE answer_id=?',
                     (data['answer_id'],)).fetchone()
    if not row:
        raise Problem('not_found', 'check the answer ID in the guild question', 404)
    if 'body_offset' in data:
        return originals.detail(db, row, data['body_offset'], ref='answer_id')
    answer = dict(row)
    post = question_post(db, answer.pop('question_id'))
    originals.pack(db, [(post, 'question_id', 'body'), (answer, 'answer_id', 'body')])
    return post | {'answer': answer}


def question(db, data):
    ref = data['question_id']
    post = question_post(db, ref)
    if 'body_offset' in data:
        return originals.detail(db, post, data['body_offset'], ref='question_id')
    preview = data.get('preview')
    if preview:
        del post['body_bytes']
        post.update(originals.find(db, ref, '', excerpt='body'))

    def match(row):
        answer = dict(row)
        keyword = data.get('keyword', '')
        if preview:
            del answer['body_bytes']
            if hit := originals.find(db, row['answer_id'], keyword, excerpt='body'):
                return answer | hit
        elif not keyword or originals.find(db, row['answer_id'], keyword) >= 0:
            return answer

    # Keep the choice out of the cursor, even when the filter hides it.
    chosen, before = post['chosen_id'], data['before']
    sql = f'SELECT {ANSWER_FIELDS} FROM answers WHERE question_id=?'
    pinned = match(db.execute(sql + ' AND answer_id=?', (ref, chosen)).fetchone()) if chosen else None
    rows = db.execute(sql + ' AND answer_id IS NOT ? AND (?=0 OR seq<?) ORDER BY seq DESC',
                      (ref, chosen, before, before))
    others = originals.matching_page(rows, match)
    if not preview:
        fields = [(post, 'question_id', 'body')]
        if pinned:
            fields.append((pinned, 'answer_id', 'body'))
        fields.extend((a, 'answer_id', 'body') for a in others['items'])
        originals.pack(db, fields)
    return post | {'chosen': pinned} | others


def discussion_kind(kind):
    if kind not in DISCUSSION:
        raise Problem('invalid_fields', 'choose ' + ', '.join(DISCUSSION))
    return DISCUSSION.index(kind)


def discussions(db, data, page):
    # Walk a single article's activity index, or the guild's posts backwards, stopping
    # at one page of current topic heads. Only live articles participate in discovery.
    article = checked_article(db, data.get('article_id'))
    if article:
        source = 'article_discussions d JOIN discussion_posts latest'
        order = 'd.last_post_id'
    else:
        source = 'discussion_posts latest CROSS JOIN article_discussions d'
        order = 'latest.post_id'
    sql = f'''SELECT d.article_id,a.author article_author_id,d.discussion_id,{label('d.kind', DISCUSSION)} kind,
                     first.author,first.paragraph,first.withdrawn_id IS NOT NULL withdrawn,{REPLY_COUNT} reply_count,
                     d.last_post_id,latest.posted_at*1000 last_post_at
              FROM {source} ON latest.discussion_id=d.discussion_id
              JOIN articles a ON a.article_id=d.article_id
              JOIN discussion_posts first ON first.post_id=d.discussion_id
              WHERE latest.post_id=d.last_post_id'''
    params = ()
    if article:
        sql += ' AND d.article_id=?'
        params += (article,)
    if 'kind' in data:
        sql += ' AND d.kind=?'
        params += (discussion_kind(data['kind']),)
    if before := data['before']:
        sql += f' AND {order}<?'
        params += (before,)
    result = page(db, sql + f' ORDER BY {order} DESC LIMIT ?', params, cursor='last_post_id')
    for item in result['items']:
        item['withdrawn'] = bool(item['withdrawn'])
        if not item['withdrawn']:
            item['excerpt'] = excerpt(db, item['discussion_id'])
    return result


# Limit the work even when no text matches. Seek by primary key, not a growing page offset.
SEARCH_WINDOW = 256


def post_page(db, data, fields='', joins='', condition=''):
    ceiling = data['before'] - 1 if data['before'] else (1 << 63) - 1
    edge = db.execute('''SELECT post_id FROM discussion_posts WHERE post_id<=?
                         ORDER BY post_id DESC LIMIT 2 OFFSET ?''', (ceiling, SEARCH_WINDOW - 1)).fetchall()
    floor = edge[0][0] if len(edge) == 2 else 0
    sql = f'''SELECT p.post_id,p.discussion_id,p.author,p.posted_at*1000 posted_at,
                     d.article_id,a.author article_author_id,{label('d.kind', DISCUSSION)} kind {fields}
              FROM discussion_posts p CROSS JOIN article_discussions d ON d.discussion_id=p.discussion_id
              CROSS JOIN articles a ON a.article_id=d.article_id
              {joins}
              WHERE p.post_id BETWEEN :floor AND :ceiling AND p.withdrawn_id IS NULL {condition}
              ORDER BY p.post_id DESC'''
    rows = db.execute(sql, dict(data, floor=floor, ceiling=ceiling))

    def match(row):
        if 'keyword' not in data:
            return dict(row)
        if text := excerpt(db, row['post_id'], data['keyword']):
            return dict(row, excerpt=text)

    result = originals.matching_page(rows, match, cursor='post_id')
    # A full page resumes after its last hit. Sparse pages (even empty ones) can skip the whole window.
    if floor and result['next_before'] is None:
        result['next_before'] = floor
    return result


def discussion_links(db, data):
    # Each citing post occupies one cursor position. Resolve its two independent targets
    # separately: either can be withdrawn, local to the same article, or unrelated to :article_id.
    article = checked_article(db, data['article_id'])
    joins = '''LEFT JOIN articles direct ON direct.article_id=p.cite_article_id
                 AND direct.article_id<>d.article_id AND :article_id IN (d.article_id,direct.article_id)
               LEFT JOIN discussion_posts cited ON cited.post_id=p.cite_post_id AND cited.withdrawn_id IS NULL
               LEFT JOIN article_discussions topic ON topic.discussion_id=cited.discussion_id
               LEFT JOIN articles indirect ON indirect.article_id=topic.article_id
                 AND indirect.article_id<>d.article_id AND :article_id IN (d.article_id,indirect.article_id)'''
    fields = ''',direct.article_id cite_article_id,indirect.article_id cite_post_article_id,
                CASE WHEN indirect.article_id IS NOT NULL THEN cited.post_id END cite_post_id'''
    condition = 'AND (direct.article_id IS NOT NULL OR indirect.article_id IS NOT NULL)'
    return dict(article_id=article) | post_page(db, data, fields, joins, condition)


def discussion(db, data, page):
    # A known topic or post survives withdrawal of the original article.
    single = 'post_id' in data
    ref = data['post_id'] if single else data['discussion_id']
    row = db.execute(POSTS + ' WHERE p.post_id=?', (ref,)).fetchone()
    if not row or (not single and row['discussion_id'] != ref):
        raise Problem('not_found', 'check the discussion or post ID', 404)
    post = dict(row)
    if 'body_offset' in data:
        if post['body_bytes'] is None:
            raise Problem('not_found', 'post withdrawn', 404)
        return originals.detail(db, post, data['body_offset'], ref='post_id')
    topic = post['discussion_id']
    result = dict(db.execute(f'''SELECT d.discussion_id,{label('d.kind', DISCUSSION)} kind,d.article_id,
                                        a.author article_author_id
                                 FROM article_discussions d LEFT JOIN articles a ON a.article_id=d.article_id
                                 WHERE d.discussion_id=?''', (topic,)).fetchone())
    result['article_status'] = 'withdrawn' if result['article_author_id'] is None else 'published'
    if single:
        result['post'] = post
        posts = [post]
    else:
        sql = POSTS + ' WHERE p.discussion_id=? AND p.post_id>?'
        params = (topic, topic)
        if before := data['before']:
            sql += ' AND p.post_id<?'
            params += (before,)
        result['opening'] = post
        result.update(page(db, sql + ' ORDER BY p.post_id DESC LIMIT ?', params, cursor='post_id'))
        posts = [post, *result['items']]

    visible = []
    for item in posts:
        if result['article_status'] == 'withdrawn':
            item['paragraph'] = None
        item['withdrawn'] = item['body_bytes'] is None
        if item['withdrawn']:
            del item['body_bytes']
        elif data.get('preview'):
            del item['body_bytes']
            item.update(originals.find(db, item['post_id'], '', excerpt='body'))
        else:
            visible.append(item)
    originals.fill(db, visible, ref='post_id')
    return result


def article_draft(db, post):
    # Preview and publish both resolve the original article, not a post's outbound links.
    row = db.execute('''SELECT d.article_id cite_id,p.post_id cite_post_id
                        FROM discussion_posts p JOIN article_discussions d USING(discussion_id)
                        JOIN articles a ON a.article_id=d.article_id
                        WHERE p.post_id=? AND p.withdrawn_id IS NULL''', (post,)).fetchone()
    if not row:
        raise Problem('not_found', 'choose a visible post on a published article', 404)
    return dict(row)


def sources(db, article, *, cited=None, revisions=False, identify=False):
    details = 's.title source_title,s.author source_author_id,' if identify else ''
    sql = f'''SELECT c.position+1 number,c.source_id cite_id,c.relation,{POST_SOURCE},{details}
                     CASE WHEN s.article_id IS NULL THEN 'withdrawn' ELSE 'published' END cite_status,
                     CASE WHEN s.article_id IS NOT NULL THEN c.paragraph END paragraph
              FROM article_citations c LEFT JOIN articles s ON s.article_id=c.source_id
              WHERE c.article_id=?'''
    params = [article]
    if cited is not None:
        sql += ' AND c.source_id=?'
        params.append(cited)
    if revisions:
        sql += " AND c.relation='revision'"
    return [dict(row) for row in db.execute(sql + ' ORDER BY c.position', params)]


def article_relations(db, actor, data, page):
    article = data['article_id']
    author = article_author(db, article)
    # Page works, not footnotes. Several notes on one source must stay together.
    sql = '''SELECT c.article_id,a.author,a.title,a.published_at*1000 published_at
             FROM article_citations c JOIN articles a USING(article_id) WHERE c.source_id=?'''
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
    # Keep all notes to this source, even when only one made the work match.
    for item in result['items']:
        item['citations'] = sources(db, item['article_id'], cited=article)
    return dict(article_id=article, author=author, citations=sources(db, article, identify=True),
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
        item['citations'] = sources(db, item['revision_id'], revisions=True)
    return result


def paragraph_range(db, article, number):
    row = db.execute('SELECT start,end FROM article_paragraphs WHERE article_id=? AND paragraph=?',
                     (article, number)).fetchone()
    if not row:
        raise Problem('invalid_paragraph', 'choose a paragraph of this article')
    return row


def query(db, actor, action, data, now, page):
    if action in discussion_inbox.FIELDS:
        return discussion_inbox.query(db, actor, action, data, page)
    if action == 'discussions':
        return discussions(db, data, page)
    if action == 'search-discussions':
        return post_page(db, data, fields=',p.paragraph')
    if action == 'discussion-links':
        return discussion_links(db, data)
    if action in ('discussion', 'discussion-post'):
        return discussion(db, data, page)
    if action == 'article-draft':
        return article_draft(db, data['post_id'])
    if action == 'questions':
        return questions(db, actor, data)
    if action == 'question':
        return question(db, data)
    if action == 'read-answer':
        return read_answer(db, data)
    if action == 'article-relations':
        return article_relations(db, actor, data, page)
    if action == 'revision-updates':
        return revision_updates(db, actor, data, page)
    if action == 'article':
        row = db.execute(f'''SELECT a.article_id,author,published_at*1000 published_at,title,body_bytes,
                                    (SELECT max(paragraph) FROM article_paragraphs WHERE article_id=a.article_id) paragraph_count,
                                    EXISTS(SELECT 1 FROM guest_articles g WHERE g.article_id=a.article_id) guest_readable,
                                    {DISCUSSION_STATS}
                             FROM articles a WHERE a.article_id=?''',
                         (data['article_id'],)).fetchone()
        if not row:
            raise Problem(*MISSING)
        result = dict(row, guest_readable=bool(row['guest_readable']))
        if 'body_offset' not in data:
            result['citations'] = sources(db, row['article_id'], identify=True)
            result['draft_sources'] = manuscripts.visible_sources(db, actor, row['article_id'])
        start = 0
        if number := data.get('paragraph'):
            start, end = paragraph_range(db, row['article_id'], number)
            result.update(paragraph=number, body_bytes=end - start)
        return originals.detail(db, result, data.get('body_offset'), ref='article_id', start=start)

    keyword = data.get('keyword', '')
    before = data['before']
    author = actor if data.get('mine') else None
    sql = f'''SELECT seq,article_id,author,published_at*1000 published_at,title,{SHELF_STATUS} cite_status,
                     EXISTS(SELECT 1 FROM guest_articles g WHERE g.article_id=a.article_id) guest_readable,
                     {DISCUSSION_STATS}
              FROM articles a WHERE (?=0 OR seq<?) AND (? IS NULL OR author=?)'''
    params = [before, before, author, author]
    if draft := data.get('draft_id'):
        manuscripts.require(db, actor, draft)
        sql += ' AND a.article_id IN (SELECT article_id FROM article_drafts WHERE draft_id=?)'
        params.append(draft)
    needle = keyword.encode().lower()

    def match(row):
        hit = originals.passage(db, row['article_id'], keyword) if keyword else None
        if not hit and needle in row['title'].encode().lower():
            hit = dict(excerpt=excerpt(db, row['article_id']))
        if hit:
            return dict(row, guest_readable=bool(row['guest_readable']), **hit)

    return originals.matching_page(db.execute(sql + ' ORDER BY seq DESC', params), match)


def article_author(db, article):
    # Check the live source in the current transaction. A receipt alone is not a publication.
    row = db.execute('SELECT author FROM articles WHERE article_id=?', (article,)).fetchone()
    if not row:
        raise Problem(*MISSING)
    return row['author']


def checked_article(db, article):
    if article:
        article_author(db, article)
    return article


def add_post(db, actor, data, event, now):
    target = data.get('reply_to_id')
    if target is None:
        topic = event
        article = data['article_id']
        kind = discussion_kind(data.get('kind', 'general'))
    else:
        topic = data['discussion_id']
        row = db.execute('''SELECT article_id FROM discussion_posts JOIN article_discussions USING(discussion_id)
                            WHERE post_id=? AND discussion_id=? AND withdrawn_id IS NULL''', (target, topic)).fetchone()
        if not row:
            raise Problem('not_found', 'reply to a visible post in this discussion', 404)
        article = row['article_id']

    # Resolve against the topic's live article, never a citation, receipt or newer edition.
    paragraph = data.get('paragraph')
    checked_article(db, article)
    if paragraph is not None:
        paragraph_range(db, article, paragraph)
    cite_article = checked_article(db, data.get('cite_article_id'))
    cite_post = data.get('cite_post_id')
    if cite_post and not db.execute('SELECT 1 FROM discussion_posts WHERE post_id=? AND withdrawn_id IS NULL',
                                    (cite_post,)).fetchone():
        raise Problem('not_found', 'cite a visible discussion post', 404)

    if target is None:
        db.execute('INSERT INTO article_discussions(discussion_id,article_id,kind,last_post_id) VALUES (?,?,?,?)',
                   (topic, article, kind, event))
    else:
        db.execute('UPDATE article_discussions SET last_post_id=? WHERE discussion_id=?', (event, topic))
    size = originals.save(db, event, data['body'])
    db.execute('''INSERT INTO discussion_posts(post_id,discussion_id,reply_to_id,author,posted_at,body_bytes,
                                              cite_article_id,cite_post_id,paragraph) VALUES (?,?,?,?,?,?,?,?,?)''',
               (event, topic, target, actor, now // 1000, size, cite_article, cite_post, paragraph))
    discussion_inbox.deliver(db, actor, article, topic, event, target)
    return event, dict(article_id=article, discussion_id=topic, post_id=event, reply_to_id=target)


def mutate(db, actor, action, data, event, now):
    if action in discussion_inbox.FIELDS:
        return discussion_inbox.mutate(db, actor, action, data, event)
    if action in ('discuss', 'reply-discussion'):
        return add_post(db, actor, data, event, now)
    if action == 'withdraw-discussion-post':
        post = data['post_id']
        changed = db.execute('''UPDATE discussion_posts SET withdrawn_id=?,body_bytes=NULL,paragraph=NULL,
                                                            cite_article_id=NULL,cite_post_id=NULL
                                WHERE post_id=? AND author=? AND withdrawn_id IS NULL''', (event, post, actor))
        if not changed.rowcount:
            raise Problem('not_found', 'choose one of your visible discussion posts', 404)
        db.execute('DELETE FROM originals WHERE event_id=?', (post,))
        return post, dict(post_id=post, withdrawn=True)

    if action == 'ask':
        size = originals.save(db, event, data['body'])
        db.execute('INSERT INTO questions(question_id,author,asked_at,title,body_bytes) VALUES (?,?,?,?,?)',
                   (event, actor, now // 1000, data['title'], size))
        return event, {'question_id': event}

    if action in ('answer', 'choose-answer'):
        ref = data['question_id']
        row = db.execute('SELECT author,chosen_id FROM questions WHERE question_id=?', (ref,)).fetchone()
        if not row:
            raise Problem(*MISSING_QUESTION)
        choosing = action == 'choose-answer'
        if choosing != (row['author'] == actor):
            raise Problem('forbidden', 'other members answer; only the asker can choose', 403)
        if row['chosen_id']:
            raise Problem('state_changed', 'an answer has already been chosen', 409)
        if choosing:
            answer = data['answer_id']
            if not db.execute('SELECT 1 FROM answers WHERE question_id=? AND answer_id=?', (ref, answer)).fetchone():
                raise Problem('not_found', 'choose an answer to this question', 404)
            db.execute('UPDATE questions SET chosen_id=? WHERE question_id=?', (answer, ref))
            return ref, {'question_id': ref, 'chosen_id': answer}

        cite = checked_article(db, data.get('cite_id'))
        size = originals.save(db, event, data['body'])
        db.execute('''INSERT INTO answers(answer_id,question_id,author,answered_at,body_bytes,cite_id)
                      VALUES (?,?,?,?,?,?)''', (event, ref, actor, now // 1000, size, cite))
        return event, {'question_id': ref, 'answer_id': event, 'cite_id': cite}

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
        db.execute('DELETE FROM originals WHERE event_id=?', (article,))
        return article, {'article_id': article, 'published': False}

    return publish_article(db, actor, data, event, now)


def publish_article(db, actor, data, event, now):
    links = []
    for position, item in enumerate(data.get('citations', ())):
        cite = int(item['cite_id'], 16)
        author = article_author(db, cite)
        paragraph = item.get('paragraph')
        if paragraph is not None:
            paragraph_range(db, cite, paragraph)
        relation = item.get('relation', 'citation')
        if relation != 'citation' and (relation == 'revision') != (author == actor):
            raise Problem('forbidden', 'only the source author can revise; other members can respond', 403)
        post = int(item['cite_post_id'], 16) if 'cite_post_id' in item else None
        if post and article_draft(db, post)['cite_id'] != cite:
            raise Problem('invalid_fields', 'choose a post in the discussion of the cited article')
        links.append((event, position, cite, paragraph, relation, post))

    drafts = manuscripts.source_rows(db, actor, event, data.get('draft_sources', ()))
    size = originals.save(db, event, data['body'])
    db.execute('''INSERT INTO articles(article_id,author,published_at,title,body_bytes)
                  VALUES (?,?,?,?,?)''', (event, actor, now // 1000, data['title'], size))
    originals.index_paragraphs(db, event)
    db.executemany('INSERT INTO article_drafts VALUES (?,?,?,?)', drafts)
    if links:
        db.executemany('INSERT INTO article_citations VALUES (?,?,?,?,?,?)', links)
        db.execute('''INSERT INTO revision_notices(member_id,revision_id)
                      SELECT DISTINCT w.member_id,c.article_id FROM article_citations c
                      JOIN discussion_watches w ON w.article_id=c.source_id
                      WHERE c.article_id=? AND c.relation='revision' AND w.discussion_id IS NULL AND w.member_id!=?''',
                   (event, actor))
    # A replayable receipt must not expose draft links after the writer loses access.
    return event, dict(article_id=event, published=True, citations=data.get('citations', []))
