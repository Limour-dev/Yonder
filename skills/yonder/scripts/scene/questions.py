"""Follow a question from its wording to a role, an answer, or the originals behind it."""
from ..client.answers import SELECTIONS
from .records import inline, passage, when


TITLES = {
    'ask': '派生问题', 'find': '查找事实', 'choices': '命令与角色', 'effects': '可能建立', 'reviews': '等待我确认的交付',
    'directions': '按关系和角色接着问',
    'bridges': '按两边的角色挑一种关系', 'common': '只在本机寻找共同项',
    'relations': '关系目录', 'mentions': '提到这里的原件', 'promises': '承诺', 'people': '名册', 'search': '书架',
    'issues': '告示板', 'clauses': '格式条款', 'revision-updates': '未读修订', 'space-offers': '空间邀请',
    'article-relations': '文献修订', 'messages': '信件', 'space-messages': '空间留言', 'drafts': '手稿',
    'story': '说明的故事', 'movements': '我经手的迁移',
}
FILTER_NAMES = {
    'scope': '范围', 'targets': '提及', 'focus': '对象', 'keyword': '关键词', 'skill': '能力', 'personal': '与我的关系',
    'outstanding': '尚未结束', 'include_spaces': '包括所在空间', 'issue_id': '展示于', 'subject_promise_id': '引据',
    'relation_id': '依据关系',
    'object_id': '唯一物', 'event_id': '用过同一份原文', 'oldest': '从最早开始',
    'kind': '类型',
    'reuse': '复用自己的整份原文',
    'inputs': '同时出现于', 'other': '另一列', 'other_kind': '另一列类型',
    'space_id': '空间', 'room_id': '会话', 'article_id': '文献', 'member_id': '居民', 'mailbox': '信箱', 'unread_only': '未读',
}


def bindings(pairs):
    def display(value):
        return ('是' if value else '否') if isinstance(value, bool) else inline(value)
    return '　'.join(f"{inline(p['name'])}={display(p['value'])}" for p in pairs)


def wording(question):
    labels = FILTER_NAMES | SELECTIONS.get(question['expression'], {})
    for name, value in question['filters'].items():
        if name == 'relation_id' and question.get('paths'):
            continue  # The definition already links to K.
        if name == 'bindings':
            if value:
                yield '  ' + bindings(value)
        elif name == 'sql':
            yield '  ' + inline(value)
        else:
            if isinstance(value, list):
                value = '、'.join(map(str, value))
            elif isinstance(value, dict):
                value = '、'.join(map(str, value.values()))
            elif isinstance(value, bool):
                value = '是' if value else '否'
            elif name == 'scope' and value == 'guild':
                value = '公会'
            elif name == 'personal':
                value = {'issued': '我签署的', 'review': '请我确认的', 'beneficiary': '由我受益的'}.get(value, value)
            yield f'  {labels.get(name, name)}　{inline(value)}'


def answer(row, *, author=None):
    source = row['source']
    if 'value' in row:
        value = row['value']
        yield '  ' + inline(value) + ('　出处 ' + source if source != value else '')
    else:
        yield '  ' + bindings(row['bindings'])
        credit = f" · {author} {row['author_id']} · {when(row['written_at'])}" if author else ''
        yield '    出处 ' + source + credit
    others = [ref for ref in dict.fromkeys(row.get('witnesses', ())) if ref != source]
    if others:
        yield '    依此找到　' + '　'.join(others)


def fitting(roles, values):
    if isinstance(roles, str):
        return f'{roles} ← {values}'
    return '　'.join(f'{r} ← {v}' for r, v in zip(roles, values, strict=True))


def methods(page):
    work = page['work']
    using = page.get('using')
    inputs = '、'.join(using) if 'pairs' in page else using
    if 'scope' in page:
        yield f"{work}　原文 · 未在原件或所选地点报到"
        yield passage(page, 'body')
        yield f"\n这里　{page['scope']} · 未查答案，未实施行动"
        if mentions := page.get('mentions'):
            yield f'  这里哪些原件提到了它？　{mentions}'
            if page.get('cross_guild'):
                yield '  查找时会把文献地址交给所选地点的公会。'
    else:
        yield work + '　文中的方法 · ' + (f'试填 {inputs}，尚未查找' if inputs else '按首次出现排列，尚未核对')
    if not page['items'] and 'scope' not in page:
        yield '这里没有写明角色的问法。把问题的角色短码写进正文，就能从这里问起。'
        return
    reasons = {'other_guild': '不同公会', 'unavailable': '无法核对原件', 'not_open': '不是可填的角色',
               'wrong_scope': '不适用此范围',
               'type_mismatch': '类型不合', 'unpaired': '文中没有可搭配的另一角色'}
    for item in page['items']:
        label = item['via']
        if 'ref' in item:
            label += ' → ' + item['ref']
        elif 'role' in item:
            label = f"{item['title']} · {item['effect']}　yonder {label} {item['role']}={page['scope']} '?'"
        elif 'reason' in item:
            label += ' · ' + reasons[item['reason']]
        yield f"  {label}　出处 {item['source']}"
        for target in item.get('targets', ()):
            yield f"    从这一列选　yonder {using} --then {item['via']} --into {target} '?'"
        if 'scope' not in page:
            yield '    │ ' + inline(item['excerpt']) + ('… 节选' if item['clipped'] else '')
    if 'scope' in page:
        if first := next((i['ref'] for i in page['items'] if 'ref' in i), page.get('mentions')):
            yield f"核对范围　yonder {first} '?'"
        yield f"收藏入口　yonder pin {work} 称呼 --in {page['scope']}"
        return
    if 'pairs' in page:
        for pair in page['pairs']:
            yield f"  {fitting(pair['via'], using)} → {pair['ref']}"
        if not page['pairs']:
            yield '这里没有能同时填入两者的问法。也可以只带一件来试。'
            return
        example = page['pairs'][0]
        a, b = example['via']
        yield f"核对原题　yonder {a} '?'　　核对试填　yonder {example['ref']} '?'"
        yield f'分别收藏　yonder pin {a} 称呼　　yonder pin {b} 称呼'
        return
    example = next((i for i in page['items'] if 'ref' in i), page['items'][0])
    yield f"核对原件　yonder {example['via']} '?'"
    if not using:
        yield f'试填　yonder list methods {work} --for 原件或答案列 [另一件或另一列]'
    elif 'ref' in example:
        yield f"核对试填　yonder {example['ref']} '?'　　收藏问法　yonder pin {example['via']} 称呼"


def page(view, result):
    q = result['question_id']
    roles = result.get('answer_roles', ())
    if view == 'definition':
        yield q + '　' + TITLES.get(result['expression'], '问题')
        yield from wording(result)
        if not result.get('evidence'):
            if columns := result.get('columns'):
                yield '可填写　' + '　'.join(f"{c['name']}:{c['kind']}" for c in columns)
            return
        yield '　'.join(['逐份依据', *roles])
        more = q + ' --evidence'
    else:
        conditions = bindings(result.get('conditions', ()))
        if view == 'projection':
            more = result['projection']
            yield '　'.join(filter(None, [more, conditions, '完整记录 ' + q]))
            yield f"沿这一列接着问　yonder {more} '?'"
        else:
            more = q
            yield '　'.join(filter(None, [q, conditions, *roles]))
            if view == 'page':
                return  # The bookshelf, mailbox, relation, etc. have their own views.
    if view == 'table' and result.get('search_action') in ('directions', 'bridges'):
        yield '以下是问法，不表示已有答案。'
        for row in result['items']:
            relation, title, *roles, query = (p['value'] for p in row['bindings'])
            name = title[1:-1].replace("''", "'")
            parts = [inline(r[1:-1]) for r in roles]
            label = '作为' + parts[0] if len(parts) == 1 else f'左作{parts[0]}，右作{parts[1]}'
            yield f'  {relation} {inline(name)} · {label}　{query}'
        if not result['items']:
            yield '  暂未找到接得上的角色。'
        if result.get('next_before'):
            yield f'翻页　yonder {q} --next'
        return
    if view != 'projection' and result.get('columns'):
        yield '　'.join(f"{c['name']}:{c['kind']}" for c in result['columns'])
    for row in result['items']:
        yield from answer(row)
    if result.get('saved_only'):
        yield '  已保存问题，尚未求值。'
    elif not result['items']:
        yield '  暂未找到符合条件的记录。'
    if result.get('next_before'):
        yield f'翻页　yonder {more} --next'


def relations(action, result):
    if action == 'relations' and 'focus' in result:
        yield f"{result['focus']} · 查找范围 {result['scope']}"
    for info in result['items'] if action == 'relations' else [result.get('relation', result)]:
        who = '公会记录' if not info.get('creator_id') else '定义者 ' + info['creator_id']
        roles = '，'.join(f"{v['name']}:{v['kind']}" for v in info['roles'])
        yield f"{info['relation_id']} {inline(info['title'])}（{roles}） · {who}"
        for path in info.get('paths', ()):
            yield f"  作为{inline(path['name'])}　{path['question_id']}"
    if action == 'relation':
        yield f"查找：yonder {result['relation_id']} {result['roles'][0]['name']}=短码　任意角色均可留空。"
    if action == 'find':
        yield f"范围 {result['scope']}"
        author = '声明者' if result['relation']['creator_id'] else '作者'
        for row in result['items']:
            yield from answer(row, author=author)
    if not result.get('items', [result]):
        yield '  未找到可见的记录。'
