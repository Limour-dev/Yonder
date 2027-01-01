"""The work, the passage in hand and the paths to other works. Only use this reading's evidence."""
from .records import located, passage, quote, when


def heading(item):
    line = f"{item['article_id']}  {quote(item['title'] or '无题')}　作者 {item['author']}"
    if 'guest_readable' in item:
        line += '　游客可读' if item['guest_readable'] else ''
    return line


def extent(ref, item):
    count = f"共 {item['paragraph_count']} 段"
    if number := item.get('paragraph'):
        return f'第 {number} 段 · {count}　{located(ref, number)}'
    return '全文 · ' + count


def sample(ref, item):
    # A match can be in a title or span a paragraph break. Only the index can locate it.
    if 'excerpt' in item:
        yield passage(item, 'excerpt')
    elif 'preview' in item:
        yield passage(item, 'preview')
    if number := item.get('matched_paragraph'):
        yield f'    核对原段 read {located(ref, number)}'


def shelf(page):
    yield f"公会 {page['guild_id']} · 图书馆 · 在架文献"
    using = ' '.join(page.get('using', ()))
    if using:
        yield f'为 {using} 找问法 · 按类型查书，尚未试填或查答案。'
    if not page['items']:
        yield '  你翻过书目，这页没找到相符的书。'
    for item in page['items']:
        yield '\n  ' + heading(item)
        yield from sample(item['article_id'], item)
        if roles := item.get('method_roles'):
            yield '    例如　' + '　'.join(roles)
            trial = ' --for ' + using if using else ''
            yield f"    翻看这篇的问法　yonder list methods {item['article_id']}{trial}"


def article(work):
    if work.get('personal'):
        yield '作者向你本人开放'
    if obj := work.get('via_object_id'):
        yield f'凭直接持有 {obj} 阅读'
    if place := work.get('via_space_id'):
        yield f'凭进入 {place} 阅读'
    yield f"公会 {work['guild_id']} · 作品"
    yield '\n  ' + heading(work)
    yield '    ' + extent(work['article_id'], work) + '（按空行分隔）'
    if work.get('roles'):
        yield '    角色　' + '　'.join(f"{p['name']}:{p['kind']}" for p in work['roles'])
    yield passage(work, 'body')
    if not work.get('paragraph'):
        yield from sources(work)




RELATIONS = {'revision': '修订'}


def sources(work, *, receipt=False):
    for link in work.get('relations', ()):
        source = '发布时来源' if receipt else '来源 read'
        yield f"    {RELATIONS[link['relation']]} · {source} {link['source_article_id']}"
        if 'source_title' in link:
            yield f"        {quote(link['source_title'] or '无题')}　作者 {link['source_author_id']}"
    for link in work.get('draft_sources', ()):
        yield f"    手稿出处 · read {located(link['draft_id'], link['paragraph'])}"


def publication(r):
    yield f"文献发布回执 {r['event_id']}　复查现状 read {r['article_id']}"
    yield audience(r)
    yield from sources(r, receipt=True)


def describe(rights):
    names = {'read': '阅读', 'continue': '续写', 'cite': '署明出处'}
    return '、'.join(names[r] for r in rights) or '不开放'


def audience(item):
    if 'guild_access' in item:
        scope = '公会：' + describe(item['guild_access'])
    else:
        scope = '全公会可读' if item['guild_readable'] else '未向公会公开'
    if item.get('space_access') is not None:
        scope += ' · 空间内设置：' + describe(item['space_access'])
    if item.get('personal_grant'):
        scope += ' · 我的个人授权：' + describe(item['personal_grant'])
    return scope


def drafts(page):
    scope = '空间内' if page.get('space_id') else '跨空间'
    yield f'手稿 · {scope}　新稿在前'
    if not page['items']:
        yield '  没找到符合条件的手稿。'
    for item in page['items']:
        source = f" ← {item['parent_draft_id']}" if item.get('parent_draft_id') else ''
        yield f"  read {item['draft_id']}{source}　{audience(item)}　{item['author_id']}　{when(item['written_at'])}"
        yield from sample(item['draft_id'], item)


def audience(r):
    for field, label in [('object_id', '直接持有者'), ('space_id', '能进入这里的人'), ('member_id', '本人')]:
        if ref := r.get(field):
            return f'向 {ref} 开放 · {label}可读'
    return '游客可读' if r.get('guest_readable') else '作者可读'


def article_access(r):
    scope = audience(r)
    yield f"授权收据 · {scope}　当前范围请重查 read {r['article_id']}"


def draft_access(r):
    change = f"{r['subject']} · {describe(r['permissions'])}"
    yield f"授权收据 · {change}　当前范围请重查 list grants {r['draft_id']}"


def grants(r):
    ref = r['draft_id']
    yield f'手稿 {ref}　{audience(r)}'
    yield '个人授权 · 不改变空间内和公会权限'
    for item in r['items']:
        yield f"  {item.get('member_id') or item['object_id']}　{describe(item['permissions'])}"
    if not r['items']:
        yield '  本页没有个人授权。'
    yield '授权只增不减。给成员或物品增加权限：help access'


def comparison(work):
    ref, base = work['draft_id'], work['compare_draft_id']
    if common := work.get('common_draft_id'):
        yield f'最近的共同底稿（按续写关系） · read {common}'
        for path in (work['compare_path_draft_ids'], work['path_draft_ids']):
            if len(path) > 1:
                yield '  ' + ' → '.join(path)
                if common not in (ref, base):
                    yield f'  对照底稿 read {path[-1]} --compare-with {common}'
    else:
        yield '沿可读的续稿没找到共同底稿，不能据此断定两稿独立。'
    number = work.get('paragraph')
    yield f'逐行对照 · {located(base, number)} → {located(ref, number)}'
    yield passage(work, 'diff') if work['diff'] else '所选原文相同'


def parentage(work):
    if parent := work.get('parent_draft_id'):
        yield f'底稿 {parent}　同出一稿 list drafts {parent}'


def submission(r):
    yield f"留稿收据 · read {r['draft_id']}　交稿时：{audience(r)}"
    yield from parentage(r)
    yield '续写不等于有权公开原稿。'


def draft(r):
    ref = r['draft_id']
    yield f"手稿 {ref}　{audience(r)}　{r['author_id']}　{when(r['written_at'])}"
    yield extent(ref, r)
    if 'diff' in r:
        yield from comparison(r)
    else:
        yield passage(r, 'body')
    for link in r['citations']:
        yield f"出处 read {located(link['draft_id'], link['paragraph'])}"
    yield from parentage(r)
    if r.get('continued'):
        yield f'往下读 list drafts {ref}'
    if r.get('cited'):
        yield f'谁引用了这版 list citations {ref}'
    if r.get('has_articles') or r.get('continued') or r.get('cited'):
        yield f'沿续稿和引文找后作 list articles {ref}'
    if r['can_continue']:
        yield '可以续写。续写不等于有权公开原稿。'
    else:
        yield '仅供试读，不能续写或引用。'


VIEWS = {
    'article': article, 'draft': draft,
    'search': shelf, 'drafts': drafts,
    'publish-article': publication, 'write-draft': submission,
    'article-access': article_access, 'draft-access': draft_access, 'draft-grants': grants,
}
