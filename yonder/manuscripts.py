"""A draft has its own audience. Links name exact versions; they never confer access."""
from . import originals, spaces
from .parameters import check_fields, cursor_field
from .store import Problem

FIELDS = {
    'write-draft': {'space_id': 16, 'body': originals.validate, 'share_with_future': bool},
    'drafts': {'before': int}, 'draft': {'draft_id': 16},
    'draft-access': {'draft_id': 16},
    'draft-grants': {'draft_id': 16, 'before': int},
}
MISSING = ('not_found', 'choose a readable draft', 404)
PERSONAL = {'read_member_id': 'read', 'continue_member_id': 'continue', 'revoke_member_id': 'revoke'}


def space_access(value):
    if value not in ('none', 'read', 'continue'):
        raise Problem('invalid_fields', 'choose none, read or continue for space_access')


def citations(items, *, whole=False):
    if not isinstance(items, list) or not items:
        raise Problem('invalid_fields', 'provide draft sources or omit them')
    for item in items:
        if not isinstance(item, dict):
            raise Problem('invalid_fields', 'choose a draft source')
        fields = {'draft_id': 16}
        if not whole or 'paragraph' in item:
            fields['paragraph'] = int
        check_fields(item, fields)


def article_sources(items):
    citations(items, whole=True)


def validate(action, data, key):
    fields = FIELDS[action].copy()
    if action == 'write-draft':
        optional = {'parent_draft_id': 16, 'share_with_guild': bool, 'citations': citations, 'space_access': space_access}
    elif action == 'draft-access':
        optional = {'space_only': bool, 'share_with_guild': bool, 'space_access': space_access,
                    **dict.fromkeys(PERSONAL, 16)}
        if len(data.keys() & optional.keys()) != 1:
            raise Problem('invalid_fields', 'choose one access change')
    elif action == 'draft-grants':
        optional = {}
    elif action == 'drafts':
        optional = {'space_id': 16, 'parent_draft_id': 16, 'cited_draft_id': 16, 'shared': bool, 'keyword': None}
    else:
        optional = {'paragraph': int, 'body_offset': int}
        if 'body_offset' not in data:
            optional['compare_draft_id'] = 16
    fields.update({k: v for k, v in optional.items() if k in data})
    cursor_field(action, data, fields)
    check_fields(data, fields)


# Use the same snapshot and predicate at both ends of every link. Even the space
# identifier belongs to the roster, not to readers outside the space.
VISIBLE = '''WITH visible AS NOT MATERIALIZED (
    SELECT d.*,e.actor author_id,e.created_at written_at,m.space_id home_id,
           CASE WHEN m.member_id IS NOT NULL THEN coalesce(s.permission,'none') END space_access,
           g.grant_id IS NOT NULL guild_readable,p.permission personal_grant,
           (g.grant_id IS NOT NULL OR p.permission IS 'continue' OR
            (m.member_id IS NOT NULL AND (e.actor=?1 OR s.permission IS 'continue'))) can_continue
    FROM drafts d JOIN events e ON e.id=d.draft_id
    LEFT JOIN space_members m ON m.space_id=d.space_id AND m.member_id=?1
    LEFT JOIN space_drafts s USING(draft_id)
    LEFT JOIN guild_drafts g USING(draft_id)
    LEFT JOIN draft_grants p ON p.draft_id=d.draft_id AND p.member_id=?1
    WHERE g.grant_id IS NOT NULL OR p.grant_id IS NOT NULL OR
          (m.member_id IS NOT NULL AND (e.actor=?1 OR s.grant_id IS NOT NULL))
) '''
DRAFT = VISIBLE + '''SELECT d.draft_id,d.home_id space_id,d.space_access,d.guild_readable,d.personal_grant,
    d.can_continue,d.body_bytes,d.author_id,d.written_at,
    (SELECT draft_id FROM visible WHERE draft_id=d.parent_draft_id) parent_draft_id,
    EXISTS(SELECT 1 FROM visible WHERE parent_draft_id=d.draft_id) continued,
    EXISTS(SELECT 1 FROM draft_citations c JOIN visible v USING(draft_id) WHERE c.source_id=d.draft_id) cited,
    EXISTS(SELECT 1 FROM article_drafts a WHERE a.draft_id=d.draft_id) has_articles
    FROM visible d'''


def draft_flags(item):
    for name in ('guild_readable', 'can_continue', 'continued', 'cited', 'has_articles'):
        item[name] = bool(item[name])


def require(db, actor, draft, *, writing=False):
    row = db.execute(VISIBLE + 'SELECT can_continue FROM visible WHERE draft_id=?', (actor, draft)).fetchone()
    if not row:
        raise Problem(*MISSING)
    if writing and not row['can_continue']:
        raise Problem('forbidden', 'this version is read-only; ask the author to allow continuations and citations', 403)


def paragraph_range(db, draft, number):
    row = db.execute('SELECT start,end FROM draft_paragraphs WHERE draft_id=? AND paragraph=?',
                     (draft, number)).fetchone()
    if not row:
        raise Problem('invalid_paragraph', 'choose a paragraph of this draft')
    return row


def share(db, draft, event):
    db.execute('''INSERT INTO guild_drafts VALUES (?,?)
                  ON CONFLICT(draft_id) DO UPDATE SET grant_id=excluded.grant_id''', (draft, event))


def share_in_space(db, draft, permission, event):
    if permission == 'none':
        db.execute('DELETE FROM space_drafts WHERE draft_id=?', (draft,))
    else:
        db.execute('''INSERT INTO space_drafts VALUES (?,?,?) ON CONFLICT(draft_id)
                      DO UPDATE SET permission=excluded.permission,grant_id=excluded.grant_id''',
                   (draft, permission, event))


def authored(db, actor, ref):
    # Leaving the space ends reading, not control of grants already made.
    row = db.execute('''SELECT m.member_id IS NOT NULL in_space,g.grant_id IS NOT NULL guild_readable,
                               coalesce(s.permission,'none') space_access
                        FROM drafts d JOIN events e ON e.id=d.draft_id
                        LEFT JOIN space_members m ON m.space_id=d.space_id AND m.member_id=e.actor
                        LEFT JOIN space_drafts s USING(draft_id)
                        LEFT JOIN guild_drafts g USING(draft_id)
                        WHERE d.draft_id=? AND e.actor=?''', (ref, actor)).fetchone()
    if not row:
        require(db, actor, ref)
        raise Problem('forbidden', 'only the author can manage access', 403)
    return dict(row, in_space=bool(row['in_space']), guild_readable=bool(row['guild_readable']))


def change_access(db, actor, data, event):
    ref = data['draft_id']
    row = authored(db, actor, ref)
    if 'space_only' in data:
        db.execute('DELETE FROM guild_drafts WHERE draft_id=?', (ref,))
        db.execute('DELETE FROM draft_grants WHERE draft_id=?', (ref,))
        return ref, dict(draft_id=ref, guild_readable=False)
    permission = data.get('space_access')
    if not row['in_space'] and 'revoke_member_id' not in data and permission != 'none':
        raise Problem('forbidden', 'only share while in the space', 403)
    if permission:
        share_in_space(db, ref, permission, event)
        return ref, dict(draft_id=ref, space_access=permission, guild_readable=row['guild_readable'])
    if 'share_with_guild' in data:
        share(db, ref, event)
        return ref, dict(draft_id=ref, guild_readable=True)
    field, = data.keys() & PERSONAL.keys()
    member, permission = data[field], PERSONAL[field]
    if member == actor or not db.execute('SELECT 1 FROM members WHERE id=?', (member,)).fetchone():
        raise Problem('invalid_members', 'choose another guild member')
    if permission == 'revoke':
        db.execute('DELETE FROM draft_grants WHERE draft_id=? AND member_id=?', (ref, member))
    else:
        db.execute('''INSERT INTO draft_grants VALUES (?,?,?,?) ON CONFLICT(draft_id,member_id)
                      DO UPDATE SET permission=excluded.permission,grant_id=excluded.grant_id''',
                   (ref, member, permission, event))
    return ref, dict(draft_id=ref, member_id=member, permission=permission, guild_readable=row['guild_readable'])


def grants(db, actor, data, page):
    ref = data['draft_id']
    row = authored(db, actor, ref)
    sql = 'SELECT member_id,permission FROM draft_grants WHERE draft_id=?'
    params = [ref]
    if before := data['before']:
        sql += ' AND member_id<?'
        params.append(before)
    result = page(db, sql + ' ORDER BY member_id DESC LIMIT ?', params, cursor='member_id')
    return dict(draft_id=ref, **row) | result


def source_rows(db, actor, event, items):
    links = []
    for position, item in enumerate(items):
        source, number = int(item['draft_id'], 16), item.get('paragraph')
        require(db, actor, source, writing=True)
        if number is not None:
            paragraph_range(db, source, number)
        links.append((event, position, source, number))
    return links


# Follow both kinds of links through readable drafts only. UNION visits each
# version once even when branches rejoin. Filter works before search and paging.
DERIVED = VISIBLE + ''', lineage(draft_id) AS (
    SELECT ?
    UNION SELECT v.draft_id FROM lineage l JOIN visible v ON v.parent_draft_id=l.draft_id
    UNION SELECT v.draft_id FROM lineage l JOIN draft_citations c ON c.source_id=l.draft_id
          JOIN visible v ON v.draft_id=c.draft_id
), derived AS (SELECT article_id FROM article_drafts JOIN lineage USING(draft_id)) '''


def visible_sources(db, actor, article):
    return [dict(row) for row in db.execute(VISIBLE + '''
        SELECT v.draft_id,c.paragraph FROM article_drafts c JOIN visible v USING(draft_id)
        WHERE c.article_id=? ORDER BY c.position''', (actor, article))]


def mutate(db, actor, action, data, event, now):
    if action == 'draft-access':
        return change_access(db, actor, data, event)
    space = data['space_id']
    spaces.current(db, actor, space)
    parent = data.get('parent_draft_id')
    if parent:
        require(db, actor, parent, writing=True)
    links = source_rows(db, actor, event, data.get('citations', ()))
    guild = data.get('share_with_guild', False)
    size = originals.save(db, event, data['body'])
    db.execute('INSERT INTO drafts VALUES (?,?,?,?)', (event, space, parent, size))
    permission = data.get('space_access', 'continue')
    share_in_space(db, event, permission, event)
    if guild:
        share(db, event, event)
    originals.index_paragraphs(db, event, draft=True)
    db.executemany('INSERT INTO draft_citations VALUES (?,?,?,?)', links)
    return space, dict(space_id=space, draft_id=event, parent_draft_id=parent, guild_readable=guild,
                       space_access=permission)


def drafts(db, actor, data, page):
    sql, params = DRAFT + ' WHERE 1', [actor]
    if data.get('shared'):
        sql += ' AND d.personal_grant IS NOT NULL'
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
    sql += ' ORDER BY d.draft_id DESC'
    if keyword := data.get('keyword'):
        # Only inspect originals selected by this reader's live grants, before paging hits.
        def match(row):
            if hit := originals.passage(db, row['draft_id'], keyword, draft=True):
                item = dict(row)
                del item['body_bytes']
                return item | hit

        result = originals.matching_page(db.execute(sql, params), match, cursor='draft_id')
    else:
        result = page(db, sql + ' LIMIT ?', params, cursor='draft_id')
        for item in result['items']:
            originals.preview(db, item, 100, ref='draft_id')
    for item in result['items']:
        draft_flags(item)
    return dict(space_id=space, parent_draft_id=parent, cited_draft_id=source) | result


def common_source(db, actor, draft, other):
    """Merge two descending chains. A parent is always older than its child."""
    require(db, actor, other)
    path, comparison = [draft], [other]
    while path[-1] != comparison[-1]:
        newer = path if path[-1] > comparison[-1] else comparison
        # A missing grant ends the chain, even if earlier versions are public.
        parent = db.execute(VISIBLE + '''
            SELECT p.draft_id FROM drafts d JOIN visible p ON p.draft_id=d.parent_draft_id
            WHERE d.draft_id=?''', (actor, newer[-1])).fetchone()
        if not parent:
            return dict(compare_draft_id=other, common_draft_id=None)
        newer.append(parent[0])
    return dict(compare_draft_id=other, common_draft_id=path[-1],
                path_draft_ids=path[::-1], compare_path_draft_ids=comparison[::-1])


def query(db, actor, action, data, now, page):
    if action == 'draft-grants':
        return grants(db, actor, data, page)
    if action == 'drafts':
        return drafts(db, actor, data, page)
    ref = data['draft_id']
    row = db.execute(DRAFT + ' WHERE d.draft_id=?', (actor, ref)).fetchone()
    if not row:
        raise Problem(*MISSING)
    result = dict(row)
    draft_flags(result)
    if other := data.get('compare_draft_id'):
        result.update(common_source(db, actor, ref, other))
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
