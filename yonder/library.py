"""Guild library. Only explicitly published text can appear in a search or citation."""

from .store import Problem

FIELDS = {
    'publish-article': {'title': 120, 'body': 8192, 'share_with_guild': bool},
    'withdraw-article': {'article_id': 32}, 'article': {'article_id': 32},
    'search': {'before': int},
}
MISSING = ('not_found', 'check the published article ID in search', 404)


def query(db, actor, action, data, page):
    if action == 'article':
        row = db.execute('''SELECT article_id,author,published_at,title,body,cite_id
                            FROM articles WHERE article_id=?''', (data['article_id'],)).fetchone()
        if not row:
            raise Problem(*MISSING)
        return dict(row)

    keyword = data.get('keyword', '')
    before = data['before']
    author = actor if data.get('mine') else None
    # SQLite lower() folds ASCII, leaving character offsets intact even in mixed text.
    return page(db, '''SELECT seq,article_id,author,published_at,title,
                          substr(body,max(1,instr(lower(body),lower(?))-32),120) excerpt
                       FROM articles WHERE (?=0 OR seq<?) AND (? IS NULL OR author=?)
                         AND (instr(lower(title),lower(?)) OR instr(lower(body),lower(?)))
                       ORDER BY seq DESC LIMIT ?''',
                (keyword, before, before, author, author, keyword, keyword))


def mutate(db, actor, action, data, event, now):
    if action == 'withdraw-article':
        article = data['article_id']
        deleted = db.execute('DELETE FROM articles WHERE article_id=? AND author=?', (article, actor))
        if not deleted.rowcount:
            raise Problem(*MISSING)
        return article, {'article_id': article, 'published': False}

    # Check the live source under the write lock. A receipt alone is not a publication.
    cite = data.get('cite_id')
    if cite and not db.execute('SELECT 1 FROM articles WHERE article_id=?', (cite,)).fetchone():
        raise Problem(*MISSING)
    db.execute('''INSERT INTO articles(article_id,author,published_at,title,body,cite_id)
                  VALUES (?,?,?,?,?,?)''', (event, actor, now, data['title'], data['body'], cite))
    return event, {'article_id': event, 'published': True, 'cite_id': cite}
