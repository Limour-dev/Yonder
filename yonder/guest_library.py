"""Read-only public projections. No member RPC, account header, source links or activity."""

from . import originals
from .common import epoch_ms, hex_id, valid_id, iso_time
from .parameters import QUERY_PAGE_SIZE, page_size
from .store import Problem, connect, utc_now

# Seek in the active grants, not the guild catalogue. Even a sparse text search
# scans at most one window and never derives a cursor from an internal article.
SEARCH_WINDOW = 256
PUBLIC = '''FROM guest_articles g CROSS JOIN articles a ON a.article_id=g.article_id'''
FIELDS = 'a.article_id,a.published_at*1000 published_at,a.title'


def article(directory, article_id, *, clock=utc_now, protection=None):
    if not valid_id(article_id):
        return None
    with connect(directory, readonly=True, protection=protection) as db:
        db.execute('BEGIN')
        row = db.execute(f'SELECT {FIELDS},a.body_bytes {PUBLIC} WHERE g.article_id=?', (int(article_id, 16),)).fetchone()
        if not row or not originals.available(db, row['article_id'], epoch_ms(clock())):
            return None
        span = originals.Span(row['article_id'], 0, row['body_bytes'])
        return originals.Source(span, span.size, clock=clock, protection=protection)


def catalogue(directory, keyword='', before=None, limit=QUERY_PAGE_SIZE, *, clock=utc_now, protection=None):
    if type(keyword) is not str or '\x00' in keyword or (before is not None and not valid_id(before)):
        raise ValueError('invalid catalogue query')
    ceiling = int(before, 16) - 1 if before else (1 << 63) - 1
    with connect(directory, readonly=True, protection=protection) as db:
        db.execute('BEGIN')
        now = epoch_ms(clock())
        edge = db.execute('''SELECT article_id FROM guest_articles WHERE article_id<=?
                             ORDER BY article_id DESC LIMIT 2 OFFSET ?''', (ceiling, SEARCH_WINDOW - 1)).fetchall()
        floor = edge[0][0] if len(edge) == 2 else 0
        sql = f'''SELECT {FIELDS} {PUBLIC} WHERE g.article_id BETWEEN ? AND ? ORDER BY g.article_id DESC'''
        needle = keyword.encode().lower()
        items = []
        for row in db.execute(sql, (floor, ceiling)):
            if not originals.available(db, row['article_id'], now):
                continue
            if needle not in row['title'].encode().lower() and originals.find(db, row['article_id'], keyword) < 0:
                continue
            if len(items) == limit:
                floor = items[-1]['article_id']
                break
            items.append(dict(article_id=hex_id(row['article_id']), published_at=iso_time(row['published_at']), title=row['title']))
        return dict(items=items, next_before=floor or None)


def guest_query(directory, action, data):
    # The HTTP boundary has validated the complete, closed query model.
    if action == 'guest-catalogue':
        return catalogue(directory, data.get('q', ''), hex_id(data['before']) if 'before' in data else None,
                         page_size(data))
    item = article(directory, **data)
    if item is None:
        raise Problem('not_found', 'article unavailable', 404)
    return item
