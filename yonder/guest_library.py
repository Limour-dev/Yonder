"""Read-only public projections. No member RPC, account header, source links or activity."""

from . import originals
from .common import hex_id, valid_id, wire_ids
from .parameters import PAGE_SIZE
from .store import Problem, connect

# Seek in the active grants, not the guild catalogue. Even a sparse text search
# scans at most one window and never derives a cursor from an internal article.
SEARCH_WINDOW = 256
PUBLIC = '''FROM guest_articles g CROSS JOIN articles a ON a.article_id=g.article_id'''
FIELDS = 'a.article_id,a.published_at*1000 published_at,a.title'


def article(directory, article_id, offset=0):
    if not valid_id(article_id):
        return None
    with connect(directory, readonly=True) as db:
        db.execute('BEGIN')
        row = db.execute(f'SELECT {FIELDS},a.body_bytes {PUBLIC} WHERE g.article_id=?', (int(article_id, 16),)).fetchone()
        if not row:
            return None
        item = dict(row)
        size = item.pop('body_bytes')
        try:
            item['body'] = originals.portion(db, row['article_id'], size, offset, originals.INLINE_BYTES // 6)
        except Problem as err:
            if err.code == 'invalid_offset':
                return None
            raise
        end = offset + len(item['body'].encode())
        if end < size:
            item['next_offset'] = end
        return wire_ids(item)


def catalogue(directory, keyword='', before=None):
    if type(keyword) is not str or '\x00' in keyword or (before is not None and not valid_id(before)):
        raise ValueError('invalid catalogue query')
    ceiling = int(before, 16) - 1 if before else (1 << 63) - 1
    with connect(directory, readonly=True) as db:
        db.execute('BEGIN')
        edge = db.execute('''SELECT article_id FROM guest_articles WHERE article_id<=?
                             ORDER BY article_id DESC LIMIT 2 OFFSET ?''', (ceiling, SEARCH_WINDOW - 1)).fetchall()
        floor = edge[0][0] if len(edge) == 2 else 0
        sql = f'''SELECT {FIELDS} {PUBLIC} WHERE g.article_id BETWEEN ? AND ? ORDER BY g.article_id DESC'''
        needle = keyword.encode().lower()
        items = []
        for row in db.execute(sql, (floor, ceiling)):
            if needle not in row['title'].encode().lower() and originals.find(db, row['article_id'], keyword) < 0:
                continue
            if len(items) == PAGE_SIZE:
                floor = items[-1]['article_id']
                break
            items.append(dict(row))
        return wire_ids(dict(items=items, next_before=hex_id(floor) if floor else None))


def guest_query(directory, action, data):
    if not isinstance(data, dict):
        raise Problem('invalid_fields', 'expected a guest query')
    if action == 'guest-catalogue' and data.keys() <= {'q', 'before'}:
        try:
            return catalogue(directory, data.get('q', ''), data.get('before'))
        except ValueError:
            raise Problem('invalid_fields', 'check catalogue query') from None
    if action == 'guest-article' and data.keys() in ({'article_id'}, {'article_id', 'offset'}):
        offset = data.get('offset', 0)
        if type(offset) is not int or not 0 <= offset < (1 << 63):
            raise Problem('invalid_fields', 'check offset')
        item = article(directory, data['article_id'], offset)
        if item is None:
            raise Problem('not_found', 'article unavailable', 404)
        return item
    raise Problem('invalid_fields', 'check guest query')
