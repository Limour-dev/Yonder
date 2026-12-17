"""Guild articles and Q&A. Only explicitly published text can appear in either search."""

from .store import Problem

FIELDS = {
    'publish-article': {'title': 120, 'body': 8192, 'share_with_guild': bool},
    'withdraw-article': {'article_id': 16}, 'article': {'article_id': 16},
    'search': {'before': int},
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


def query(db, actor, action, data, page):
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
    if action == 'article':
        row = db.execute(f'''SELECT article_id,author,published_at*1000 published_at,title,body,cite_id,{CITE_STATUS} cite_status
                             FROM articles WHERE article_id=?''', (data['article_id'],)).fetchone()
        if not row:
            raise Problem(*MISSING)
        return dict(row)

    keyword = data.get('keyword', '')
    before = data['before']
    author = actor if data.get('mine') else None
    # SQLite lower() folds ASCII, leaving character offsets intact even in mixed text.
    return page(db, f'''SELECT seq,article_id,author,published_at*1000 published_at,title,{CITE_STATUS} cite_status,
                          substr(body,max(1,instr(lower(body),lower(?))-32),120) excerpt
                       FROM articles WHERE (?=0 OR seq<?) AND (? IS NULL OR author=?)
                         AND (instr(lower(title),lower(?)) OR instr(lower(body),lower(?)))
                       ORDER BY seq DESC LIMIT ?''',
                (keyword, before, before, author, author, keyword, keyword))


def checked_citation(db, data):
    # Check the live source under the write lock. A receipt alone is not a publication.
    cite = data.get('cite_id')
    if cite and not db.execute('SELECT 1 FROM articles WHERE article_id=?', (cite,)).fetchone():
        raise Problem(*MISSING)
    return cite


def mutate(db, actor, action, data, event, now):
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

        cite = checked_citation(db, data)
        db.execute('''INSERT INTO answers(answer_id,question_id,author,answered_at,body,cite_id)
                      VALUES (?,?,?,?,?,?)''', (event, ref, actor, now // 1000, data['body'], cite))
        return event, {'question_id': ref, 'answer_id': event, 'cite_id': cite}

    if action == 'withdraw-article':
        article = data['article_id']
        deleted = db.execute('DELETE FROM articles WHERE article_id=? AND author=?', (article, actor))
        if not deleted.rowcount:
            raise Problem(*MISSING)
        return article, {'article_id': article, 'published': False}

    cite = checked_citation(db, data)
    db.execute('''INSERT INTO articles(article_id,author,published_at,title,body,cite_id)
                  VALUES (?,?,?,?,?,?)''', (event, actor, now // 1000, data['title'], data['body'], cite))
    return event, {'article_id': event, 'published': True, 'cite_id': cite}
