"""Read-only public projections. No member RPC, account header, source links or activity."""

from .common import hex_id, valid_id, wire_ids
from .parameters import PAGE_SIZE
from .store import connect

# Seek in the active grants, not the guild catalogue. Even a sparse text search
# scans at most one window and never derives a cursor from an internal article.
SEARCH_WINDOW = 256
PUBLIC = '''FROM guest_articles g CROSS JOIN articles a ON a.article_id=g.article_id'''
FIELDS = 'a.article_id,a.published_at*1000 published_at,a.title'


def article(directory, article_id):
    if not valid_id(article_id):
        return None
    with connect(directory, readonly=True) as db:
        row = db.execute(f'SELECT {FIELDS},a.body {PUBLIC} WHERE g.article_id=?', (int(article_id, 16),)).fetchone()
        return wire_ids(dict(row)) if row else None


def catalogue(directory, keyword='', before=None):
    if type(keyword) is not str or len(keyword) > 64 or '\x00' in keyword or (before is not None and not valid_id(before)):
        raise ValueError('invalid catalogue query')
    ceiling = int(before, 16) - 1 if before else (1 << 63) - 1
    with connect(directory, readonly=True) as db:
        db.execute('BEGIN')
        edge = db.execute('''SELECT article_id FROM guest_articles WHERE article_id<=?
                             ORDER BY article_id DESC LIMIT 2 OFFSET ?''', (ceiling, SEARCH_WINDOW - 1)).fetchall()
        floor = edge[0][0] if len(edge) == 2 else 0
        rows = db.execute(f'''SELECT {FIELDS} {PUBLIC} WHERE g.article_id BETWEEN ? AND ?
                              AND (?='' OR instr(lower(a.title),lower(?)) OR instr(lower(a.body),lower(?)))
                              ORDER BY g.article_id DESC LIMIT ?''',
                          (floor, ceiling, keyword, keyword, keyword, PAGE_SIZE + 1)).fetchall()
        cursor = rows[PAGE_SIZE - 1]['article_id'] if len(rows) > PAGE_SIZE else floor
        return wire_ids(dict(items=[dict(row) for row in rows[:PAGE_SIZE]], next_before=hex_id(cursor) if cursor else None))
