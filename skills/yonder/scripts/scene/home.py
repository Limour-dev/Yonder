"""Lobby, library and public profiles."""

from .records import STATES, passage, person, quote, wallet, when
from .social import messages
from .tasks import journal


def lobby(r):
    yield 'Yonder　·　公会大厅'
    yield f"  {person(r)}　{wallet(r['wallet'])}"
    notes = list(journal(r))
    if notes:
        yield '\n摊开手札'
        yield from ('  ' + line for line in notes)
    if r['chat'].get('public'):
        yield '\n长桌旁 · 公屏摘录'
        yield from messages(r['chat']['public'])
    yield '\n往哪走？'
    alerts = r['opportunities']
    counts = alerts['reason_counts']
    yield f"  门边　信箱 inbox　新委托提醒 {alerts['total']} 份 opportunities --new"
    yield '  议事　待投 my-polls　已结束 my-polls --closed'
    if counts['priority']:
        until = when(alerts['earliest_priority_until'])
        yield f"  优先 {counts['priority']} 份，最早优先至 {until}　opportunities --new --reason priority"
    if counts['target']:
        yield f"  指名 {counts['target']} 份　opportunities --new --reason target"
    if counts['keyword']:
        yield f"  订阅命中 {counts['keyword']} 份　opportunities --new --reason keyword"
    if counts['preference']:
        yield f"  偏好命中 {counts['preference']} 份　opportunities --new --reason preference"
    yield '  看榜　委托栏 list　订阅关键词 help subscribe'
    yield '  厅内　长桌 messages　名册 people'
    yield '  楼上　书架 search　问答墙 questions'
    yield '  翻开冒险手札 attempts --closed　档案馆 archive'


RELATIONS = {'revision': '修订', 'response': '回应', 'citation': '普通引用'}


def sources(work, *, receipt=False):
    for index, link in enumerate(work['citations'], 1):
        label = RELATIONS[link.get('relation', 'citation')]
        source = '发布时来源' if receipt else '来源已撤下' if link['cite_status'] == 'withdrawn' else '来源 article'
        place = f" --paragraph {link['paragraph']}" if link.get('paragraph') else ''
        yield f"    [{link.get('number', index)}] {label} · {source} {link['cite_id']}{place}"
        if link.get('source_title'):
            yield f"        {quote(link['source_title'])}　作者 {link['source_author_id']}"
        if link.get('cite_post_id'):
            post = '发布时引用发言' if receipt else '发言已撤下' if link['cite_post_status'] == 'withdrawn' else '发言 discussion-post'
            yield f"        {post} {link['cite_post_id']}"
    for link in work.get('draft_sources', ()):
        place = f" --paragraph {link['paragraph']}" if link['paragraph'] else ''
        yield f"    手稿出处 · draft {link['draft_id']}{place}"


def publication(r):
    yield f"文献发布回执 {r['event_id']}　复查现状 article {r['article_id']}"
    yield from sources(r, receipt=True)


def relations(r):
    yield f"文献关系 · article {r['article_id']}　作者 {r['author']}"
    yield from sources(r)
    match = ' · ' + RELATIONS[r['relation']] if r.get('relation') else ''
    yield f'反向引用{match} · 只列直接引用本文的在架文献'
    if not r['items']:
        yield '  这页没有反向引用。'
    for item in r['items']:
        yield f"  article {item['article_id']}　{quote(item['title'])}"
        yield f"    作者 {item['author']}　{when(item['published_at'])}"
        yield from sources(item)
    yield '跨文献讨论 discussion-links ' + r['article_id']
    yield '另写文献前查 help publish-article'


def library(action, r):
    shelf = action in ('search', 'article')
    yield '二楼 · 图书馆' if shelf else '二楼 · 问答墙'
    if action in ('search', 'questions'):
        if not r['items']:
            yield '  你翻过书目，这页没找到相符的书。' if shelf else '  你扫过软木板，这页没找到相符的提问。'
        elif shelf:
            yield '  你抽出几张书签。'
        else:
            yield '  你凑近看了看钉在墙上的纸条。'
    for item in r['items'] if action in ('search', 'questions') else [r]:
        ref = item.get('article_id') or item['question_id']
        yield f"\n  {ref}  {quote(item['title'])}　作者 {item['author']}"
        if 'guest_readable' in item:
            yield '    游客可读' if item['guest_readable'] else '    仅公会'
        if 'discussion_count' in item:
            recent = '　最近 ' + when(item['last_discussion_at']) if item.get('last_discussion_at') else ''
            yield f"    {item['discussion_count']} 个话题　{item['reply_count']} 条回复{recent}　discussions {ref}"
        if 'answer_count' in item:
            yield f"    {item['answer_count']} 条回答"
        if item.get('chosen_id'):
            yield '    已采纳 ' + item['chosen_id']
        if item.get('matched_answer_id'):
            yield '    命中回答 ' + item['matched_answer_id']
        if 'paragraph_count' in item:
            scope = f"只读第 {item['paragraph']} 段" if item.get('paragraph') else '全文'
            yield f"    {scope} · 共 {item['paragraph_count']} 段（按空行分隔）"
        if 'body' in item or 'body_preview' in item:
            yield passage(item, 'body')
        elif 'excerpt' in item:
            yield passage(item, 'excerpt')
            if number := item.get('matched_paragraph'):
                yield f'    核对原段 article {ref} --paragraph {number}'
        if action == 'article':
            yield from sources(item)
        elif item.get('cite_status') in ('withdrawn', 'mixed'):
            yield '    部分来源已撤下' if item['cite_status'] == 'mixed' else '    来源已撤下'
    if action in ('question', 'read-answer'):
        for answer in [r.get('chosen'), r.get('answer'), *r.get('items', [])]:
            if answer:
                yield f"\n  回答 {answer['answer_id']}　来自 {answer['author']}"
                yield passage(answer, 'body')
                if answer.get('cite_id'):
                    yield '    出处　' + ('已撤下' if answer['cite_status'] == 'withdrawn' else 'article ' + answer['cite_id'])
    if action in ('search', 'questions') and r['items']:
        first = r['items'][0]
        if shelf:
            yield '\n翻开 article ' + first['article_id']
        else:
            yield '\n细看 question ' + first['question_id']
            if first.get('matched_answer_id'):
                yield '命中处 read-answer ' + first['matched_answer_id']
    elif action == 'article':
        yield f"来源与反向引用 article-relations {r['article_id']}　只查修订加 --relation revision"
        if 'discussion_count' in r:
            yield '开题前查 help discuss'
        yield f"\n合上书页。试查作者档案 profile {r['author']}　回书架 search"
    elif action in ('question', 'read-answer'):
        if action == 'read-answer':
            yield '原帖 question ' + r['question_id']
        elif any('body_preview' in post for post in [r, r.get('chosen') or {}, *r['items']]):
            yield '核对全文　原查询加 --detail，或用 read-answer 回答码 单查'
        if not r.get('chosen_id'):
            yield '公开作答前查 help answer'
    if action == 'search' and not r['items']:
        yield '另查问答 questions　下楼 lobby'
    elif action == 'questions' and not r['items']:
        yield '另查文献 search　公开提问前查 help ask　下楼 lobby'


def assessment(record):
    if record.get('credit'):
        level = record['credit']['level']
        yield '  公会评定　' + ('尚未定级' if level == 'unrated' else level + ' 级')
    counts = record.get('closed_counts', record.get('counts'))
    if counts is not None:
        summary = '　'.join(f'{STATES[k]} {n} 次' for k, n in counts.items() if n)
        yield '  ' + (summary or '这几栏还没有记录。')


def profile_label(item):
    label = person(item)
    updated = when(item['bio_updated_at']) if item.get('bio_updated_at') else '时间未知'
    label += f'　成员自述 · 更新于 {updated}，非认证或本次承诺'
    if item.get('skills'):
        label += '　能力：' + '、'.join(item['skills'])
    return label

def profiles(action, r):
    if action == 'people':
        yield '长桌旁 · 成员名册'
        for item in r['items']:
            yield '  ' + profile_label(item)
            yield passage(item, 'bio')
        if r['items']:
            yield '\n细读 profile ' + r['items'][0]['member_id']
        else:
            yield '  你翻过这页，没找到相符的公开自述。'
        yield '长桌 messages　整理自述 help publish-profile' if r['items'] else '长桌 messages　回大厅 lobby'
    else:
        code = r['member_id']
        yield '冒险者档案 · ' + profile_label(r)
        yield passage(r, 'bio')
        yield from assessment(r)
        yield f'\n查赏金往来 history --payments-with {code}'
        yield f'翻旧信 messages --with {code}　拟信 help dm'
