"""A draft has its own audience. Links name exact versions; they never confer access."""
from . import originals, spaces
from .parameters import check_fields, cursor_field
from .store import Problem

FIELDS = {
    'write-draft': {'space_id': 16, 'body': originals.validate, 'share_with_future': bool},
    'drafts': {'before': int}, 'draft': {'draft_id': 16},
    'draft-access': {'draft_id': 16},
}
MISSING = ('not_found', 'choose a readable draft', 404)


def citations(items):
    if not isinstance(items, list) or not items:
        raise Problem('invalid_fields', 'cite a draft and paragraph')
    for item in items:
        if not isinstance(item, dict):
            raise Problem('invalid_fields', 'cite a draft and paragraph')
        check_fields(item, {'draft_id': 16, 'paragraph': int})


def validate(action, data, key):
    fields = FIELDS[action].copy()
    if action == 'write-draft':
        optional = {'parent_draft_id': 16, 'share_with_guild': bool, 'citations': citations}
    elif action == 'draft-access':
        fields['space_only' if 'space_only' in data else 'share_with_guild'] = bool
        return check_fields(data, fields)
    elif action == 'drafts':
        optional = {'space_id': 16, 'parent_draft_id': 16, 'cited_draft_id': 16}
    else:
        optional = {'paragraph': int, 'body_offset': int}
    fields.update({k: v for k, v in optional.items() if k in data})
    cursor_field(action, data, fields)
    check_fields(data, fields)


# Use the same snapshot and predicate at both ends of every link. Even the space
# identifier belongs to the roster, not to readers of a guild-wide edition.
VISIBLE = '''WITH visible AS NOT MATERIALIZED (
    SELECT d.*,m.space_id home_id,g.grant_id IS NOT NULL guild_readable FROM drafts d
    LEFT JOIN space_members m ON m.space_id=d.space_id AND m.member_id=?
    LEFT JOIN guild_drafts g USING(draft_id)
    WHERE g.grant_id IS NOT NULL OR m.member_id IS NOT NULL
) '''
DRAFT = VISIBLE + '''SELECT d.draft_id,d.home_id space_id,d.guild_readable,d.body_bytes,
    e.actor author_id,e.created_at written_at,
    (SELECT draft_id FROM visible WHERE draft_id=d.parent_draft_id) parent_draft_id,
    EXISTS(SELECT 1 FROM visible WHERE parent_draft_id=d.draft_id) continued,
    EXISTS(SELECT 1 FROM draft_citations c JOIN visible v USING(draft_id) WHERE c.source_id=d.draft_id) cited
    FROM visible d JOIN events e ON e.id=d.draft_id'''


def require(db, actor, draft):
    if not db.execute(VISIBLE + 'SELECT 1 FROM visible WHERE draft_id=?', (actor, draft)).fetchone():
        raise Problem(*MISSING)


def paragraph_range(db, draft, number):
    row = db.execute('SELECT start,end FROM draft_paragraphs WHERE draft_id=? AND paragraph=?',
                     (draft, number)).fetchone()
    if not row:
        raise Problem('invalid_paragraph', 'choose a paragraph of this draft')
    return row


def share(db, draft, event):
    db.execute('''INSERT INTO guild_drafts VALUES (?,?)
                  ON CONFLICT(draft_id) DO UPDATE SET grant_id=excluded.grant_id''', (draft, event))


def change_access(db, actor, data, event):
    ref = data['draft_id']
    row = db.execute(VISIBLE + '''SELECT d.home_id,e.actor FROM visible d JOIN events e ON e.id=d.draft_id
                                WHERE d.draft_id=?''', (actor, ref)).fetchone()
    if not row:
        raise Problem(*MISSING)
    guild = 'share_with_guild' in data
    if row['actor'] != actor or (guild and not row['home_id']):
        raise Problem('forbidden', 'only the author can share while in the space or stop sharing', 403)
    if guild:
        share(db, ref, event)
    else:
        db.execute('DELETE FROM guild_drafts WHERE draft_id=?', (ref,))
    return ref, dict(draft_id=ref, guild_readable=guild)


def mutate(db, actor, action, data, event, now):
    if action == 'draft-access':
        return change_access(db, actor, data, event)
    space = data['space_id']
    spaces.current(db, actor, space)
    parent = data.get('parent_draft_id')
    if parent:
        require(db, actor, parent)
    links = []
    for position, item in enumerate(data.get('citations', ())):
        source, number = int(item['draft_id'], 16), item['paragraph']
        require(db, actor, source)
        paragraph_range(db, source, number)
        links.append((event, position, source, number))
    guild = data.get('share_with_guild', False)
    size = originals.save(db, event, data['body'])
    db.execute('INSERT INTO drafts VALUES (?,?,?,?)', (event, space, parent, size))
    if guild:
        share(db, event, event)
    originals.index_paragraphs(db, event, draft=True)
    db.executemany('INSERT INTO draft_citations VALUES (?,?,?,?)', links)
    return space, dict(space_id=space, draft_id=event, parent_draft_id=parent, guild_readable=guild)


def drafts(db, actor, data, page):
    sql, params = DRAFT + ' WHERE 1', [actor]
    if space := data.get('space_id'):
        spaces.current(db, actor, space)
        sql += ' AND d.space_id=?'
        params.append(space)
    if parent := data.get('parent_draft_id'):
        require(db, actor, parent)
        sql += ' AND d.parent_draft_id=?'
        params.append(parent)
    if source := data.get('cited_draft_id'):
        require(db, actor, source)
        sql += ' AND d.draft_id IN (SELECT draft_id FROM draft_citations WHERE source_id=?)'
        params.append(source)
    if before := data['before']:
        sql += ' AND d.draft_id<?'
        params.append(before)
    result = page(db, sql + ' ORDER BY d.draft_id DESC LIMIT ?', params, cursor='draft_id')
    for item in result['items']:
        originals.preview(db, item, 100, ref='draft_id')
    return dict(space_id=space, parent_draft_id=parent, cited_draft_id=source) | result


def query(db, actor, action, data, now, page):
    if action == 'drafts':
        return drafts(db, actor, data, page)
    ref = data['draft_id']
    row = db.execute(DRAFT + ' WHERE d.draft_id=?', (actor, ref)).fetchone()
    if not row:
        raise Problem(*MISSING)
    result = dict(row)
    start = 0
    if number := data.get('paragraph'):
        start, end = paragraph_range(db, ref, number)
        result.update(paragraph=number, body_bytes=end - start)
    if 'body_offset' not in data:
        result['paragraph_count'] = db.execute('SELECT max(paragraph) FROM draft_paragraphs WHERE draft_id=?',
                                               (ref,)).fetchone()[0]
        result['citations'] = [dict(link) for link in db.execute(VISIBLE + '''
            SELECT v.draft_id,c.paragraph FROM draft_citations c JOIN visible v ON v.draft_id=c.source_id
            WHERE c.draft_id=? ORDER BY c.position''', (actor, ref))]
    return originals.detail(db, result, data.get('body_offset'), ref='draft_id', start=start)
