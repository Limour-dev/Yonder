"""A draft has its own audience. Links name exact versions; they never confer access."""
import json
from . import originals, rights, spaces
from .store import Problem

MISSING = ('not_found', 'choose a readable draft', 404)

VISIBLE = '''WITH readable_drafts AS NOT MATERIALIZED (
    SELECT d.draft_id,m.space_id,
           CASE WHEN m.member_id IS NOT NULL THEN (SELECT json_group_array(permission) FROM live_grants
                WHERE resource=d.draft_id AND subject=m.space_id AND via) END space_access,
           EXISTS(SELECT 1 FROM live_grants WHERE resource=d.draft_id AND subject IS NULL AND permission='read') guild_readable,
           (SELECT json_group_array(permission) FROM live_grants WHERE resource=d.draft_id AND subject={actor} AND NOT via) personal_grant,
           (e.actor={actor} OR EXISTS(SELECT 1 FROM effective_rights WHERE resource=d.draft_id AND permission='continue' AND member_id={actor})) can_continue,
           (e.actor={actor} OR EXISTS(SELECT 1 FROM effective_rights WHERE resource=d.draft_id AND permission='cite' AND member_id={actor})) can_cite,
           d.body_bytes,e.actor author_id,e.created_at written_at
    FROM restricted d JOIN events e ON e.id=d.draft_id
    LEFT JOIN accessible m ON m.space_id=d.space_id AND m.member_id={actor}
    WHERE e.actor={actor} OR EXISTS(SELECT 1 FROM effective_rights WHERE resource=d.draft_id AND permission='read' AND member_id={actor})
), listed_drafts AS NOT MATERIALIZED (
    -- A personal grant does not list a draft in the guild (NULL scope).
    SELECT draft_id,author_id,written_at,NULL scope FROM readable_drafts WHERE guild_readable
    UNION ALL
    SELECT draft_id,author_id,written_at,space_id FROM readable_drafts WHERE space_id IS NOT NULL
), continuations AS NOT MATERIALIZED (
    -- Both endpoints must be readable in this snapshot, in either direction.
    SELECT d.draft_id,d.parent_draft_id,child.author_id,parent.author_id parent_author FROM restricted d
    JOIN readable_drafts child ON child.draft_id=d.draft_id
    JOIN readable_drafts parent ON parent.draft_id=d.parent_draft_id
), citations AS NOT MATERIALIZED (
    SELECT c.expression draft_id,c.target source_id,c.position,c.paragraph,citing.author_id,cited.author_id source_author
    FROM expression_links c JOIN readable_drafts citing ON citing.draft_id=c.expression
    JOIN readable_drafts cited ON cited.draft_id=c.target WHERE c.predicate='引用'
), publications AS NOT MATERIALIZED (
    SELECT a.expression article_id,a.target draft_id,a.position,a.paragraph,d.author_id source_author
    FROM expression_links a JOIN readable_drafts d ON d.draft_id=a.target WHERE a.predicate='取材'
        AND a.expression IN (SELECT article_id FROM readable_works WHERE reader={actor})
) '''
FOR_READER = VISIBLE.format(actor='?1')
DRAFT = FOR_READER + '''SELECT d.*,
    (SELECT parent_draft_id FROM continuations WHERE draft_id=d.draft_id) parent_draft_id,
    EXISTS(SELECT 1 FROM continuations WHERE parent_draft_id=d.draft_id) continued,
    EXISTS(SELECT 1 FROM citations WHERE source_id=d.draft_id) cited,
    EXISTS(SELECT 1 FROM publications WHERE draft_id=d.draft_id) has_articles
    FROM readable_drafts d'''


def draft_flags(item):
    for name in ('guild_readable', 'can_continue', 'can_cite', 'continued', 'cited', 'has_articles'):
        item[name] = bool(item[name])
    for name in ('space_access', 'personal_grant'):
        if item[name]:
            item[name] = json.loads(item[name])


def require(db, actor, draft, permission=None):
    row = db.execute(FOR_READER + 'SELECT * FROM readable_drafts WHERE draft_id=?', (actor, draft)).fetchone()
    if not row:
        raise Problem(*MISSING)
    if permission and not row['can_' + permission]:
        raise Problem('forbidden', 'ask the author for ' + permission, 403)


def authored(db, actor, ref):
    row = db.execute('''SELECT space_id FROM restricted JOIN events ON id=draft_id
                        WHERE draft_id=? AND actor=?''', (ref, actor)).fetchone()
    if not row:
        require(db, actor, ref)
        raise Problem('forbidden', 'only the author can manage access', 403)
    return row[0]


def set_rights(db, actor, ref, subject, permissions, event, *, via=False):
    granted = {p for p, in db.execute('SELECT permission FROM live_grants WHERE resource=? AND subject IS ? AND via=?',
                                       (ref, subject, via))}
    wanted = set(permissions)
    for permission in sorted(wanted - granted):
        rights.issue(db, actor, ref, subject, permission, event, via=via)


def change_access(db, actor, data, event):
    ref = data['draft_id']
    space = authored(db, actor, ref)
    subject = data['subject']
    if subject == 'space':
        if not space:
            raise Problem('invalid_fields', 'this draft has no home space')
        subject = space
    elif subject == 'guild':
        subject = None
    elif subject == actor or not db.execute('SELECT 1 FROM members WHERE id=?', (subject,)).fetchone():
        from .interiors import require_held
        require_held(db, actor, subject)
    set_rights(db, actor, ref, subject, data['permissions'], event, via=data['subject'] == 'space')
    return ref, data


def grants(db, actor, data, page):
    ref = data['draft_id']
    row = authored(db, actor, ref)
    sql = '''SELECT subject member_id,subject IN (SELECT id FROM custody) portable,
             json_group_array(permission) permissions FROM live_grants
             WHERE resource=? AND NOT via AND subject IS NOT NULL'''
    params = [ref]
    if before := data['before']:
        sql += ' AND member_id<?'
        params.append(before)
    result = page(db, sql + ' GROUP BY subject ORDER BY subject DESC LIMIT ?', params, cursor='member_id')
    for item in result['items']:
        item['permissions'] = json.loads(item['permissions'])
        if item.pop('portable'):
            item['object_id'] = item.pop('member_id')
    def permissions(subject):
        return [p for p, in db.execute('SELECT permission FROM live_grants WHERE resource=? AND subject IS ? AND via=?',
                                      (ref, subject, subject is not None))]
    return dict(draft_id=ref, guild_access=permissions(None), space_access=permissions(row) if row else None) | result

def source_rows(db, actor, event, items):
    links = []
    for position, item in enumerate(items):
        source, number = int(item['draft_id'], 16), item.get('paragraph')
        require(db, actor, source, 'cite')
        if number is not None:
            originals.DRAFT.select(db, source, number)
        links.append((event, position, source, number))
    return links


# UNION visits each version once even when paths rejoin. Drive publication
# lookups from this lineage, not a scan of all the guild's article sources.
DERIVED = ''', lineage(draft_id) AS (
    SELECT draft_id FROM readable_drafts WHERE draft_id=?
    UNION SELECT c.draft_id FROM lineage l JOIN continuations c ON c.parent_draft_id=l.draft_id
    UNION SELECT c.draft_id FROM lineage l JOIN citations c ON c.source_id=l.draft_id
), derived AS (SELECT article_id FROM lineage CROSS JOIN publications USING(draft_id)) '''


def visible_sources(db, actor, article):
    return [dict(row) for row in db.execute(FOR_READER + '''
        SELECT draft_id,paragraph FROM publications WHERE article_id=? ORDER BY position''', (actor, article))]


def mutate(call, event):
    db, actor, action, data = call.db, call.actor, call.action, call.data
    if action == 'draft-access':
        return change_access(db, actor, data, event)
    space = data.get('space_id')
    if space:
        spaces.current(db, actor, space)
    elif 'space_access' in data:
        raise Problem('invalid_fields', 'choose a space for space access')
    parent = data.get('parent_draft_id')
    if parent:
        require(db, actor, parent, 'continue')
    links = source_rows(db, actor, event, data.get('citations', ()))
    originals.leave(call, event, space or actor, 'grant')
    if parent:
        db.execute("INSERT INTO expression_links VALUES (?,'续写',0,?,NULL)", (event, parent))
    local = data.get('space_access', [])
    guild = data.get('guild_access', [])
    if space:
        set_rights(db, actor, event, space, local, event, via=True)
    set_rights(db, actor, event, None, guild, event)
    db.executemany("INSERT INTO expression_links VALUES (?,'引用',?,?,?)", links)
    return space or actor, dict(space_id=space, draft_id=event, parent_draft_id=parent,
                                guild_access=guild, space_access=local if space else None)


def drafts(db, actor, data, page):
    if space := data.get('space_id'):
        spaces.current(db, actor, space)
    if parent := data.get('parent_draft_id'):
        require(db, actor, parent)
        # Read in continuation index order rather than sorting all children.
        sql = DRAFT + ' JOIN continuations c USING(draft_id) WHERE c.parent_draft_id=?'
        params, order = [actor, parent], 'c.draft_id'
    else:
        sql, params, order = DRAFT + ' WHERE 1', [actor], 'd.draft_id'
    if data.get('shared'):
        sql += " AND EXISTS(SELECT 1 FROM effective_rights WHERE resource=d.draft_id AND NOT via AND subject IS NOT NULL AND member_id=?1 AND permission='read')"
    if author := data.get('author_id'):
        sql += ' AND d.author_id=?'
        params.append(author)
    if space:
        sql += ' AND d.space_id=?'
        params.append(space)
    if source := data.get('cited_draft_id'):
        require(db, actor, source)
        sql += ' AND d.draft_id IN (SELECT draft_id FROM citations WHERE source_id=?)'
        params.append(source)
    if before := data['before']:
        sql += f' AND {order}<?'
        params.append(before)
    sql += f' ORDER BY {order} DESC'
    if keyword := data.get('keyword'):
        # Only inspect originals selected by this reader's live grants, before paging hits.
        def match(row):
            if hit := originals.passage(db, row['draft_id'], keyword, originals.DRAFT):
                item = dict(row)
                del item['body_bytes']
                return item | hit

        result = originals.matching_page(db.execute(sql, params), match, cursor='draft_id', limit=data.get('page_size'))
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
        parent = db.execute(FOR_READER + 'SELECT parent_draft_id FROM continuations WHERE draft_id=?',
                            (actor, newer[-1])).fetchone()
        if not parent:
            return dict(compare_draft_id=other, common_draft_id=None)
        newer.append(parent[0])
    return dict(compare_draft_id=other, common_draft_id=path[-1],
                path_draft_ids=path[::-1], compare_path_draft_ids=comparison[::-1])


def query(call):
    db, actor, action, data, page = call.db, call.actor, call.action, call.data, call.page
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
    originals.DRAFT.detail(db, result, data.get('paragraph'))
    result['paragraph_count'] = 0 if originals.faded(db, ref) else db.execute(
        'SELECT max(paragraph) FROM paragraphs WHERE root_id=?', (originals.root(db, ref),)).fetchone()[0]
    result['citations'] = [dict(link) for link in db.execute(FOR_READER + '''
        SELECT source_id draft_id,paragraph FROM citations WHERE draft_id=? ORDER BY position''', (actor, ref))]
    return result
