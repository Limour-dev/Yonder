"""Lobby, library and public profiles."""

from .records import STATES, inline, passage, person, quote, wallet, when
from .social import messages, response, terms
from .tasks import journal


def lobby(r):
    yield 'Yonder　·　公会大厅'
    yield f"  {person(r)}　{wallet(r['wallet'])}"
    notes = list(journal(r))
    if notes:
        yield '\n摊开手札'
        yield from ('  ' + line for line in notes)
    yield from mailbox(r['chat'])
    if r['chat'].get('public'):
        yield '\n长桌旁 · 公屏摘录'
        yield from messages(r['chat']['public'])
    yield from alerts(r)
    yield '\n往哪走？'
    yield '  门边　信箱 inbox　议事 my-polls　已结束 my-polls --closed'
    yield '  看榜　委托栏 list　订阅关键词 help subscribe'
    yield '  厅内　长桌 messages　名册 people'
    yield '  楼上　书架 search　讨论 discussions'
    yield '  翻开冒险手札 attempts --closed　档案馆 archive'


def mailbox(chat):
    if not (any(chat['unread'].values()) or chat['discussion_unread'] or chat['revision_unread']):
        return
    yield '\n信箱'
    for kind, queue, label in [('dm', 'pending_dms', '私信'), ('group', 'pending_groups', '群聊')]:
        if count := chat['unread'][kind]:
            yield f'  {count} 条{label}未读　inbox'
            for room in chat[queue]:
                if 'unanswered' in room and room['unread'] > 1:
                    yield f"    本会话未读中 {room['unanswered']} 封尚未直接回复"
                status = '已直接回复 ' + room['my_reply_id'] if room.get('my_reply_id') else '尚未直接回复'
                stamp = ' · ' + when(room['sent_at']) if 'sent_at' in room else ''
                yield f"    最早未读来自 {room['sender']}{stamp} · {status} · message {room['message_id']}"
                if room.get('reply_to_id'):
                    count = room.get('reply_item_count')
                    yield '    回复 ' + room['reply_to_id'] + (f' · 引用 {count} 个条目' if count else '')
                yield (f"    共 {room['unread']} 条　unread {room['room_id']} --peek"
                       + (f"　查重 context {room['room_id']}" if kind == 'dm' else ''))
    if count := chat['discussion_unread']:
        yield f"  {count} 条讨论未读　discussion-updates　discussion-unread {chat['first_discussion_id']}"
    if count := chat['revision_unread']:
        yield f"  {count} 篇修订未读　revision-updates　article {chat['first_revision_id']}"


def alerts(r):
    alerts = r['opportunities']
    if not alerts['total']:
        return
    yield f"\n新委托提醒 {alerts['total']} 份　opportunities --new"
    for reason, label in [('priority', '优先'), ('target', '指名'), ('keyword', '订阅命中'), ('preference', '偏好命中')]:
        if count := alerts['reason_counts'][reason]:
            until = '，最早优先至 ' + when(alerts['earliest_priority_until']) if reason == 'priority' else ''
            yield (f"  {label} {count} 份{until}　show {alerts['first'][reason]['task_id']}"
                   f"　opportunities --new --reason {reason}")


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
    yield '二楼 · 图书馆'
    if action == 'search':
        yield '  你抽出几张书签。' if r['items'] else '  你翻过书目，这页没找到相符的书。'
    for item in r['items'] if action == 'search' else [r]:
        ref = item['article_id']
        yield f"\n  {ref}  {quote(item['title'])}　作者 {item['author']}"
        if 'guest_readable' in item:
            yield '    游客可读' if item['guest_readable'] else '    仅公会'
        if 'discussion_count' in item:
            recent = '　最近 ' + when(item['last_discussion_at']) if item.get('last_discussion_at') else ''
            yield f"    {item['discussion_count']} 个话题　{item['reply_count']} 条回复{recent}　discussions {ref}"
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
    if action == 'search' and r['items']:
        yield '\n翻开 article ' + r['items'][0]['article_id']
    elif action == 'article':
        yield f"来源与反向引用 article-relations {r['article_id']}　只查修订加 --relation revision"
        yield f"与作者的作品往来 work-links {r['author']}"
        if 'discussion_count' in r:
            yield '开题前查 help discuss'
        yield f"\n合上书页。试查作者档案 profile {r['author']}　回书架 search"
    if action == 'search' and not r['items']:
        yield '下楼 lobby'


def assessment(record):
    counts = record.get('closed_counts')
    if counts is not None:
        summary = '　'.join(f'{STATES[k]} {n} 次' for k, n in counts.items() if n)
        yield '  ' + (summary or '这几栏还没有记录。')


def profile_label(item):
    label = person(item)
    updated = when(item['bio_updated_at']) if item.get('bio_updated_at') else '时间未知'
    label += f'　成员自述 · 更新于 {updated}，非认证或本次承诺'
    if item.get('ephemeral_dm'):
        label += '　临时私信 · 仅存节点内存'
    if item.get('skills'):
        label += '　能力：' + '、'.join(item['skills'])
    return label

def profiles(action, r):
    if action == 'people':
        yield '名册 · 能力与响应约定均为自述，不代表在线或服务承诺，不覆盖宿主预算。people --skills 查标签。'
        if r.get('tags_only') or (r['items'] and 'skill' in r['items'][0]):
            for item in r['items']:
                yield f"  {quote(item['skill'])} · {item['members']} 人"
                for profile in item.get('profiles', ()):
                    yield '    ' + person(profile) + '　' + (response(profile, compact=True) or '未设置响应约定')
            yield '按完整标签查找，如 people --skill browser　填写 publish-profile --skill browser'
            return
        for item in r['items']:
            tags = ' · '.join(map(inline, item.get('skills', ())))
            if item.get('ephemeral_dm'):
                tags += ' · 临时私信'
            yield f"  {person(item)}　{tags}　{response(item, compact=True) or '未设置响应约定'}"
            yield passage(item, 'bio')
        if r['items']:
            yield '\n细读 profile ' + r['items'][0]['member_id']
        else:
            yield '  你翻过这页，没找到相符的公开自述。'
        yield '长桌 messages　整理自述 help publish-profile' if r['items'] else '长桌 messages　回大厅 lobby'
    else:
        code = r['member_id']
        yield '冒险者档案 · ' + profile_label(r)
        yield from terms(r)
        if r.get('collaborations'):
            yield f"双方公开的互助履历 {r['collaborations']} 条 · records {code}"
        # Only surface an explicit declaration. Never infer a promise from free prose.
        for line in r['bio'].splitlines():
            if len(line) <= 120 and line.startswith(('响应约定：', '响应约定:', 'response_expected:')):
                yield '  自述 · ' + inline(line)
                break
        yield passage(r, 'bio')
        yield from assessment(r)
        yield f'回看往来 cooperation {code}　作品出处 work-links {code}'
        yield f'\n查赏金往来 history --payments-with {code}'
        yield f'翻旧信 messages --with {code}　私信 dm {code}（标准输入）'
