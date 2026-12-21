"""Guild articles, discussions and Q&A, each with its own search scope."""

import re

from . import discussion_inbox
from .codes import label
from .common import DISCUSSION
from .parameters import check_fields, cursor_field
from .store import Problem

FIELDS = {
    **discussion_inbox.FIELDS,
    'publish-article': {'title': 120, 'body': 8192, 'share_with_guild': bool},
    'withdraw-article': {'article_id': 16}, 'article': {'article_id': 16},
    'article-access': {'article_id': 16, 'share_with_guests': bool},
    'article-relations': {'article_id': 16, 'before': int},
    'revision-updates': {'before': int}, 'mark-revision': {'revision_id': 16},
    'search': {'before': int},
    'discuss': {'article_id': 16, 'body': 4096, 'share_with_guild': bool},
    'reply-discussion': {'discussion_id': 16, 'reply_to_id': 16, 'body': 4096, 'share_with_guild': bool},
    'withdraw-discussion-post': {'post_id': 16},
    'discussions': {'before': int}, 'discussion': {'discussion_id': 16, 'before': int},
    'search-discussions': {'keyword': 64, 'before': int},
    'discussion-links': {'article_id': 16, 'before': int},
    'discussion-post': {'post_id': 16},
    'article-draft': {'post_id': 16},
    'ask': {'title': 120, 'body': 4096, 'share_with_guild': bool},
    'answer': {'question_id': 16, 'body': 4096, 'share_with_guild': bool},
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
ANSWER_FIELDS = f'seq,answer_id,author,answered_at*1000 answered_at,body,cite_id,{CITE_STATUS} cite_status'

# Old publications (including self-citations) have no explicit relation row.
RELATIONS = ('revision', 'response')  # article_relations.kind, append only
RELATION = f"CASE WHEN a.cite_id IS NOT NULL THEN coalesce({label('r.kind', RELATIONS)},'citation') END"
POST_SOURCE = '''link.cite_post_id,CASE WHEN link.cite_post_id IS NULL THEN 'none'
                   WHEN EXISTS (SELECT 1 FROM discussion_posts p WHERE p.post_id=link.cite_post_id
                                AND p.withdrawn_id IS NULL) THEN 'published' ELSE 'withdrawn' END cite_post_status'''

# Counts include placeholders. Withdrawal neither bumps a topic nor moves its page boundary.
REPLY_COUNT = '(SELECT count(*)-1 FROM discussion_posts p WHERE p.discussion_id=d.discussion_id)'
DISCUSSION_STATS = f'''(SELECT count(*) FROM article_discussions d WHERE d.article_id=a.article_id) discussion_count,
                       (SELECT coalesce(sum({REPLY_COUNT}),0) FROM article_discussions d
                        WHERE d.article_id=a.article_id) reply_count,
                       (SELECT p.posted_at*1000 FROM article_discussions d JOIN discussion_posts p ON p.post_id=d.last_post_id
                        WHERE d.article_id=a.article_id ORDER BY d.last_post_id DESC LIMIT 1) last_discussion_at'''

# Only the requested post's body is selected. Resolve direct links, never excerpts or receipts.
POSTS = '''SELECT p.post_id,p.discussion_id,p.author,p.posted_at*1000 posted_at,p.body,p.paragraph,
                  p.reply_to_id,target.author reply_to_author_id,
                  p.cite_article_id,CASE WHEN p.cite_article_id IS NULL THEN 'none'
                    WHEN source.article_id IS NULL THEN 'withdrawn' ELSE 'published' END cite_article_status,
                  p.cite_post_id,CASE WHEN p.cite_post_id IS NULL THEN 'none'
                    WHEN cited.post_id IS NULL OR cited.withdrawn_id IS NOT NULL THEN 'withdrawn' ELSE 'published' END cite_post_status
           FROM discussion_posts p LEFT JOIN discussion_posts target ON target.post_id=p.reply_to_id
           LEFT JOIN articles source ON source.article_id=p.cite_article_id
           LEFT JOIN discussion_posts cited ON cited.post_id=p.cite_post_id'''


def validate(action, data, key):
    fields = FIELDS[action].copy()
    cursor_field(action, data, fields)
    if action == 'article-access' and 'guild_only' in data:
        fields = {'article_id': 16, 'guild_only': bool}
    if action in ('search', 'questions', 'question') and 'keyword' in data:
        fields['keyword'] = 64
    if action in ('search', 'questions') and 'mine' in data:
        fields['mine'] = bool
    if action == 'questions':
        if 'pending' in data:
            fields['pending'] = bool
        elif 'unanswered' in data:
            fields['unanswered'] = bool
    if action in ('publish-article', 'answer') and 'cite_id' in data:
        fields['cite_id'] = 16
        if action == 'publish-article' and 'relation' in data:
            fields['relation'] = 8
        if action == 'publish-article' and 'cite_post_id' in data:
            fields['cite_post_id'] = 16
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


def questions(db, actor, data, page):
    keyword = data.get('keyword', '')
    pending = data.get('pending', False)
    author = actor if pending or data.get('mine') else None
    before = data['before']
    # One preview per question. Prefer the latest matching answer, not necessarily the chosen one.
    return page(db, f'''SELECT q.seq,q.question_id,q.title,q.author,q.asked_at*1000 asked_at,q.chosen_id,
                          (SELECT count(*) FROM answers a WHERE a.question_id=q.question_id) answer_count,
                          hit.answer_id matched_answer_id,
                          CASE WHEN hit.seq IS NOT NULL THEN {CITE_STATUS} END matched_cite_status,
                          CASE WHEN ?1<>'' THEN substr(coalesce(hit.body,q.body),
                            max(1,instr(lower(coalesce(hit.body,q.body)),lower(?1))-32),120) END excerpt
                       FROM questions q LEFT JOIN answers hit ON hit.seq=(
                         SELECT max(a.seq) FROM answers a WHERE ?1<>'' AND a.question_id=q.question_id
                           AND instr(lower(a.body),lower(?1)))
                       WHERE (?2=0 OR q.seq<?2) AND (?3 IS NULL OR q.author=?3)
                         AND (NOT ?4 OR (q.chosen_id IS NULL AND answer_count>0))
                         AND (NOT ?5 OR answer_count=0)
                         AND (?1='' OR instr(lower(q.title),lower(?1)) OR instr(lower(q.body),lower(?1))
                              OR hit.seq IS NOT NULL)
                       ORDER BY q.seq DESC LIMIT ?''',
                (keyword, before, author, pending, data.get('unanswered', False)))


def question_post(db, ref):
    row = db.execute('SELECT question_id,title,body,author,asked_at*1000 asked_at,chosen_id FROM questions WHERE question_id=?',
                     (ref,)).fetchone()
    if not row:
        raise Problem(*MISSING_QUESTION)
    return dict(row)


def question(db, data, page):
    ref, before = data['question_id'], data['before']
    post = question_post(db, ref)
    # Filter before paging. The choice still closes the question even if it doesn't match.
    sql = f'SELECT {ANSWER_FIELDS} FROM answers WHERE question_id=?'
    params = (ref,)
    if 'keyword' in data:
        sql += ' AND instr(lower(body),lower(?))'
        params += (data['keyword'],)
    chosen = post['chosen_id']
    pinned = db.execute(sql + ' AND answer_id=?', (*params, chosen)).fetchone() if chosen else None
    others = page(db, sql + ' AND answer_id IS NOT ? AND (?=0 OR seq<?) ORDER BY seq DESC LIMIT ?',
                  (*params, chosen, before, before))
    return post | {'chosen': dict(pinned) if pinned else None} | others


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
                     first.author,first.paragraph,substr(first.body,1,120) excerpt,{REPLY_COUNT} reply_count,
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
        item['withdrawn'] = item['excerpt'] is None
    return result


# Limit the work even when no text matches. Seek by primary key, not a growing page offset.
SEARCH_WINDOW = 256


def post_page(db, page, before, value, fields, condition, joins=''):
    # ?1 is the search term or article ID. Bound both scans before filtering live links or text.
    ceiling = before - 1 if before else (1 << 63) - 1
    edge = db.execute('''SELECT post_id FROM discussion_posts WHERE post_id<=?
                         ORDER BY post_id DESC LIMIT 2 OFFSET ?''', (ceiling, SEARCH_WINDOW - 1)).fetchall()
    floor = edge[0][0] if len(edge) == 2 else 0
    sql = f'''SELECT p.post_id,p.discussion_id,p.author,p.posted_at*1000 posted_at,
                     d.article_id,a.author article_author_id,{label('d.kind', DISCUSSION)} kind,
                     {fields}
              FROM discussion_posts p CROSS JOIN article_discussions d ON d.discussion_id=p.discussion_id
              CROSS JOIN articles a ON a.article_id=d.article_id
              {joins}
              WHERE p.post_id BETWEEN ?2 AND ?3 AND p.withdrawn_id IS NULL AND ({condition})
              ORDER BY p.post_id DESC LIMIT ?'''
    result = page(db, sql, (value, floor, ceiling), cursor='post_id')
    # A full page resumes after its last hit. Sparse pages (even empty ones) can skip the whole window.
    if floor and result['next_before'] is None:
        result['next_before'] = floor
    return result


def discussion_links(db, data, page):
    # Each citing post occupies one cursor position. Resolve its two independent targets
    # separately: either can be withdrawn, local to the same article, or unrelated to ?1.
    article = checked_article(db, data['article_id'])
    joins = '''LEFT JOIN articles direct ON direct.article_id=p.cite_article_id
                 AND direct.article_id<>d.article_id AND ?1 IN (d.article_id,direct.article_id)
               LEFT JOIN discussion_posts cited ON cited.post_id=p.cite_post_id AND cited.withdrawn_id IS NULL
               LEFT JOIN article_discussions topic ON topic.discussion_id=cited.discussion_id
               LEFT JOIN articles indirect ON indirect.article_id=topic.article_id
                 AND indirect.article_id<>d.article_id AND ?1 IN (d.article_id,indirect.article_id)'''
    fields = '''direct.article_id cite_article_id,indirect.article_id cite_post_article_id,
                CASE WHEN indirect.article_id IS NOT NULL THEN cited.post_id END cite_post_id'''
    condition = 'direct.article_id IS NOT NULL OR indirect.article_id IS NOT NULL'
    return dict(article_id=article) | post_page(db, page, data['before'], article, fields, condition, joins)


def discussion(db, data, page):
    # A known topic or post survives withdrawal of the original article.
    single = 'post_id' in data
    ref = data['post_id'] if single else data['discussion_id']
    row = db.execute(POSTS + ' WHERE p.post_id=?', (ref,)).fetchone()
    if not row or (not single and row['discussion_id'] != ref):
        raise Problem('not_found', 'check the discussion or post ID', 404)
    post = dict(row)
    post['withdrawn'] = post['body'] is None
    topic = post['discussion_id']
    result = dict(db.execute(f'''SELECT d.discussion_id,{label('d.kind', DISCUSSION)} kind,d.article_id,
                                        a.author article_author_id
                                 FROM article_discussions d LEFT JOIN articles a ON a.article_id=d.article_id
                                 WHERE d.discussion_id=?''', (topic,)).fetchone())
    result['article_status'] = 'withdrawn' if result['article_author_id'] is None else 'published'
    if result['article_status'] == 'withdrawn':
        post['paragraph'] = None
    if single:
        return result | {'post': post}
    sql = POSTS + ' WHERE p.discussion_id=? AND p.post_id>?'
    params = (topic, topic)
    if before := data['before']:
        sql += ' AND p.post_id<?'
        params += (before,)
    replies = page(db, sql + ' ORDER BY p.post_id DESC LIMIT ?', params, cursor='post_id')
    for item in replies['items']:
        item['withdrawn'] = item['body'] is None
        if result['article_status'] == 'withdrawn':
            item['paragraph'] = None
    return result | {'opening': post} | replies


def article_draft(db, post):
    # Preview and publish both resolve the original article, not a post's outbound links.
    row = db.execute('''SELECT d.article_id cite_id,p.post_id cite_post_id
                        FROM discussion_posts p JOIN article_discussions d USING(discussion_id)
                        JOIN articles a ON a.article_id=d.article_id
                        WHERE p.post_id=? AND p.withdrawn_id IS NULL''', (post,)).fetchone()
    if not row:
        raise Problem('not_found', 'choose a visible post on a published article', 404)
    return dict(row)


def article_relations(db, data, page):
    article = data['article_id']
    source = db.execute(f'''SELECT a.article_id,a.author,a.cite_id,{RELATION} relation,
                                   {POST_SOURCE},
                                   s.author source_author_id,s.title source_title,
                                   CASE WHEN a.cite_id IS NULL THEN 'none' WHEN s.article_id IS NULL THEN 'withdrawn'
                                        ELSE 'published' END cite_status
                            FROM articles a LEFT JOIN article_relations r USING(article_id)
                            LEFT JOIN article_post_sources link USING(article_id)
                            LEFT JOIN articles s ON s.article_id=a.cite_id WHERE a.article_id=?''', (article,)).fetchone()
    if not source:
        raise Problem(*MISSING)
    sql = f'''SELECT a.article_id,a.author,a.title,a.published_at*1000 published_at,{RELATION} relation,{POST_SOURCE}
              FROM articles a LEFT JOIN article_relations r USING(article_id)
              LEFT JOIN article_post_sources link USING(article_id) WHERE a.cite_id=?'''
    params = (article,)
    if before := data['before']:
        sql += ' AND a.article_id<?'
        params += (before,)
    return dict(source) | page(db, sql + ' ORDER BY a.article_id DESC LIMIT ?', params, cursor='article_id')


def revision_updates(db, actor, data, page):
    # The new publication owns the pointer; withdrawing its source only changes cite_status.
    sql = f'''SELECT n.revision_id,a.author,a.cite_id,{CITE_STATUS} cite_status,a.published_at*1000 published_at
              FROM revision_notices n JOIN articles a ON a.article_id=n.revision_id WHERE n.member_id=?'''
    params = (actor,)
    if before := data['before']:
        sql += ' AND n.revision_id<?'
        params += (before,)
    return page(db, sql + ' ORDER BY n.revision_id DESC LIMIT ?', params, cursor='revision_id')


def article_paragraphs(body, number):
    # Stable source blocks, not rendered Markdown. Keep indentation and internal line endings.
    blocks = []
    start = None
    # The final empty match flushes the last block even without a trailing newline.
    for line in re.finditer(r'([^\r\n]*)(?:\r\n?|\n|$)', body):
        if line[1].strip():
            if start is None:
                start = line.start()
            end = line.end(1)
        elif start is not None:
            blocks.append(body[start:end])
            start = None
    if number is not None and number > len(blocks):
        raise Problem('invalid_paragraph', f'choose paragraph 1..{len(blocks)} of this article')
    return blocks


def query(db, actor, action, data, now, page):
    if action in discussion_inbox.FIELDS:
        return discussion_inbox.query(db, actor, action, data, page)
    if action == 'discussions':
        return discussions(db, data, page)
    if action == 'search-discussions':
        return post_page(db, page, data['before'], data['keyword'],
                         'substr(p.body,max(1,instr(lower(p.body),lower(?1))-32),120) excerpt',
                         'instr(lower(p.body),lower(?1))')
    if action == 'discussion-links':
        return discussion_links(db, data, page)
    if action in ('discussion', 'discussion-post'):
        return discussion(db, data, page)
    if action == 'article-draft':
        return article_draft(db, data['post_id'])
    if action == 'questions':
        return questions(db, actor, data, page)
    if action == 'question':
        return question(db, data, page)
    if action == 'read-answer':
        row = db.execute(f'SELECT question_id,{ANSWER_FIELDS} FROM answers WHERE answer_id=?',
                         (data['answer_id'],)).fetchone()
        if not row:
            raise Problem('not_found', 'check the answer ID in the guild question', 404)
        answer = dict(row)
        post = question_post(db, answer.pop('question_id'))
        return post | {'answer': answer}
    if action == 'article-relations':
        return article_relations(db, data, page)
    if action == 'revision-updates':
        return revision_updates(db, actor, data, page)
    if action == 'article':
        row = db.execute(f'''SELECT a.article_id,author,published_at*1000 published_at,title,body,cite_id,
                                    EXISTS(SELECT 1 FROM guest_articles g WHERE g.article_id=a.article_id) guest_readable,
                                    {RELATION} relation,{CITE_STATUS} cite_status,{POST_SOURCE},{DISCUSSION_STATS}
                             FROM articles a LEFT JOIN article_relations r USING(article_id)
                             LEFT JOIN article_post_sources link USING(article_id) WHERE a.article_id=?''',
                         (data['article_id'],)).fetchone()
        if not row:
            raise Problem(*MISSING)
        number = data.get('paragraph')
        blocks = article_paragraphs(row['body'], number)
        result = dict(row, paragraph_count=len(blocks))
        result['guest_readable'] = bool(row['guest_readable'])
        if number is not None:
            result.update(paragraph=number, body=blocks[number - 1])
        return result

    keyword = data.get('keyword', '')
    before = data['before']
    author = actor if data.get('mine') else None
    # SQLite lower() folds ASCII, leaving character offsets intact even in mixed text.
    result = page(db, f'''SELECT seq,article_id,author,published_at*1000 published_at,title,{CITE_STATUS} cite_status,
                          EXISTS(SELECT 1 FROM guest_articles g WHERE g.article_id=a.article_id) guest_readable,
                          {DISCUSSION_STATS},
                          substr(body,max(1,instr(lower(body),lower(?))-32),120) excerpt
                       FROM articles a WHERE (?=0 OR seq<?) AND (? IS NULL OR author=?)
                         AND (instr(lower(title),lower(?)) OR instr(lower(body),lower(?)))
                       ORDER BY seq DESC LIMIT ?''',
                  (keyword, before, before, author, author, keyword, keyword))
    for item in result['items']:
        item['guest_readable'] = bool(item['guest_readable'])
    return result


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
    if paragraph is None:
        checked_article(db, article)
    else:
        source = db.execute('SELECT body FROM articles WHERE article_id=?', (article,)).fetchone()
        if not source:
            raise Problem(*MISSING)
        article_paragraphs(source['body'], paragraph)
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
    db.execute('''INSERT INTO discussion_posts(post_id,discussion_id,reply_to_id,author,posted_at,body,
                                              cite_article_id,cite_post_id,paragraph) VALUES (?,?,?,?,?,?,?,?,?)''',
               (event, topic, target, actor, now // 1000, data['body'], cite_article, cite_post, paragraph))
    discussion_inbox.deliver(db, actor, article, topic, event, target)
    return event, dict(article_id=article, discussion_id=topic, post_id=event, reply_to_id=target)


def mutate(db, actor, action, data, event, now):
    if action in discussion_inbox.FIELDS:
        return discussion_inbox.mutate(db, actor, action, data, event)
    if action in ('discuss', 'reply-discussion'):
        return add_post(db, actor, data, event, now)
    if action == 'withdraw-discussion-post':
        post = data['post_id']
        changed = db.execute('''UPDATE discussion_posts SET withdrawn_id=?,body=NULL,paragraph=NULL,
                                                            cite_article_id=NULL,cite_post_id=NULL
                                WHERE post_id=? AND author=? AND withdrawn_id IS NULL''', (event, post, actor))
        if not changed.rowcount:
            raise Problem('not_found', 'choose one of your visible discussion posts', 404)
        return post, dict(post_id=post, withdrawn=True)

    if action == 'ask':
        db.execute('INSERT INTO questions(question_id,author,asked_at,title,body) VALUES (?,?,?,?,?)',
                   (event, actor, now // 1000, data['title'], data['body']))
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
        db.execute('''INSERT INTO answers(answer_id,question_id,author,answered_at,body,cite_id)
                      VALUES (?,?,?,?,?,?)''', (event, ref, actor, now // 1000, data['body'], cite))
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
        return article, {'article_id': article, 'published': False}

    return publish_article(db, actor, data, event, now)


def publish_article(db, actor, data, event, now):
    cite = data.get('cite_id')
    relation = data.get('relation')
    post = data.get('cite_post_id')
    if post is not None and article_draft(db, post)['cite_id'] != cite:
        raise Problem('invalid_fields', 'choose a post in the discussion of the cited article')
    source_author = article_author(db, cite) if cite else None
    if relation is not None:
        if not cite or relation not in RELATIONS:
            raise Problem('invalid_fields', 'choose revision or response with cite_id, or omit relation for an ordinary citation')
        if (relation == 'revision') != (source_author == actor):
            raise Problem('forbidden', 'only the source author can revise; other members can respond', 403)

    db.execute('''INSERT INTO articles(article_id,author,published_at,title,body,cite_id)
                  VALUES (?,?,?,?,?,?)''', (event, actor, now // 1000, data['title'], data['body'], cite))
    result = dict(article_id=event, published=True, cite_id=cite)
    if post is not None:
        db.execute('INSERT INTO article_post_sources(article_id,cite_post_id) VALUES (?,?)', (event, post))
        result['cite_post_id'] = post
    if relation is not None:
        db.execute('INSERT INTO article_relations(article_id,kind) VALUES (?,?)', (event, RELATIONS.index(relation)))
        result['relation'] = relation
    if relation == 'revision':
        db.execute('''INSERT INTO revision_notices(member_id,revision_id)
                      SELECT member_id,? FROM discussion_watches
                      WHERE article_id=? AND discussion_id IS NULL AND member_id!=?''', (event, cite, actor))
    return event, result
