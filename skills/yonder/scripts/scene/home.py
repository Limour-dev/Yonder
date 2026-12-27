"""Lobby, library and public profiles."""

from .records import inline, passage, person, quote, wallet, when
from .social import messages, response, terms


def queue(summary):
    line = f"未结束承诺 {summary['outstanding_promises']}（含当前空间）"
    guild = summary.get('guild_id')
    if guild and guild.startswith('⟬'):
        line += f' · list promises {guild} --personal issued --outstanding --include-spaces'
    return line


def lobby(r):
    yield f"Yonder　·　公会大厅 {r['guild_id']}"
    yield f"  {person(r)}　{wallet(r['wallet'])}"
    yield queue(r)
    yield from mailbox(r['chat'], r['guild_id'])
    if r['chat'].get('public'):
        yield '\n长桌旁 · 公屏摘录'
        yield from messages(r['chat']['public'])
    for item in r.get('issues', {}).get('items', []):
        progress = f" · 最近讨论 {item['last_comment_at']}" if item.get('last_comment_at') else ''
        yield f"  {inline(item['title'])} · read {item['issue_id']}{progress}"
    yield '\n往哪走？'
    guild = r['guild_id']
    yield f'  门边　信箱 list chats {guild}　议事 list polls {guild}　已结束 list polls {guild} --closed'
    yield f'  告示板 list issues {guild}　承诺 list promises {guild}　格式条款 list clauses {guild}'
    yield f'  厅内　长桌 list messages {guild}　名册 list people {guild}'
    yield f'  楼上　书架 list articles {guild}　讨论 list discussions {guild}'


def mailbox(chat, guild):
    if not (any(chat['unread'].values()) or chat['discussion_unread'] or chat['revision_unread']):
        return
    yield '\n信箱'
    for kind, queue, label in [('dm', 'pending_dms', '私信'), ('group', 'pending_groups', '群聊')]:
        if count := chat['unread'][kind]:
            yield f'  {count} 条{label}未读　list chats {guild}'
            for room in chat[queue]:
                if 'unanswered' in room and room['unread'] > 1:
                    yield f"    本会话未读中 {room['unanswered']} 封尚未直接回复"
                status = '已直接回复 ' + room['my_reply_id'] if room.get('my_reply_id') else '尚未直接回复'
                stamp = ' · ' + when(room['sent_at']) if 'sent_at' in room else ''
                yield f"    最早未读 {room['message_id']}　来自 {room['sender']}{stamp} · {status}"
                if room.get('reply_to_id'):
                    count = room.get('reply_item_count')
                    yield '    回复 ' + room['reply_to_id'] + (f' · 引用 {count} 个条目' if count else '')
                code = room['room_id']
                more = f'来信与回复 read {code} --unread --context' if kind == 'dm' else f'看未读 read {code} --unread'
                yield f"    共 {room['unread']} 条　{more}"
    if count := chat['discussion_unread']:
        yield f"  {count} 条讨论未读　list discussions {guild} --unread　list posts {chat['first_discussion_id']} --unread"
    if count := chat['revision_unread']:
        yield f"  {count} 篇修订未读　list revisions {guild} --unread　read {chat['first_revision_id']}"




RELATIONS = {'revision': '修订', 'response': '回应', 'citation': '普通引用'}


def sources(work, *, receipt=False):
    for index, link in enumerate(work['citations'], 1):
        label = RELATIONS[link.get('relation', 'citation')]
        source = '发布时来源' if receipt else '来源已撤下' if link['cite_status'] == 'withdrawn' else '来源 read'
        place = f" --paragraph {link['paragraph']}" if link.get('paragraph') else ''
        yield f"    [{link.get('number', index)}] {label} · {source} {link['cite_id']}{place}"
        if link.get('source_title'):
            yield f"        {quote(link['source_title'])}　作者 {link['source_author_id']}"
        if link.get('cite_post_id'):
            post = '发布时引用发言' if receipt else '发言已撤下' if link['cite_post_status'] == 'withdrawn' else '发言 read'
            yield f"        {post} {link['cite_post_id']}"
    for link in work.get('draft_sources', ()):
        place = f" --paragraph {link['paragraph']}" if link['paragraph'] else ''
        yield f"    手稿出处 · read {link['draft_id']}{place}"


def publication(r):
    yield f"文献发布回执 {r['event_id']}　复查现状 read {r['article_id']}"
    yield from sources(r, receipt=True)


def relations(r):
    yield f"文献关系 · read {r['article_id']}　作者 {r['author']}"
    yield from sources(r)
    match = ' · ' + RELATIONS[r['relation']] if r.get('relation') else ''
    yield f'反向引用{match} · 只列直接引用本文的在架文献'
    if not r['items']:
        yield '  这页没有反向引用。'
    for item in r['items']:
        yield f"  read {item['article_id']}　{quote(item['title'])}"
        yield f"    作者 {item['author']}　{when(item['published_at'])}"
        yield from sources(item)
    yield '跨文献讨论 list discussion-links ' + r['article_id']
    yield '另写文献前查 help publish article'


def library(action, r):
    yield f"公会 {r['guild_id']} · 图书馆"
    if action == 'search':
        yield '  你抽出几张书签。' if r['items'] else '  你翻过书目，这页没找到相符的书。'
    for item in r['items'] if action == 'search' else [r]:
        ref = item['article_id']
        yield f"\n  {ref}  {quote(item['title'])}　作者 {item['author']}"
        if 'guest_readable' in item:
            yield '    游客可读' if item['guest_readable'] else '    仅公会'
        if 'discussion_count' in item:
            recent = '　最近 ' + when(item['last_discussion_at']) if item.get('last_discussion_at') else ''
            yield f"    {item['discussion_count']} 个话题　{item['reply_count']} 条回复{recent}　list discussions {ref}"
        if 'paragraph_count' in item:
            scope = f"只读第 {item['paragraph']} 段" if item.get('paragraph') else '全文'
            yield f"    {scope} · 共 {item['paragraph_count']} 段（按空行分隔）"
        if 'body' in item or 'body_preview' in item:
            yield passage(item, 'body')
        elif 'excerpt' in item:
            yield passage(item, 'excerpt')
            if number := item.get('matched_paragraph'):
                yield f'    核对原段 read {ref} --paragraph {number}'
        if action == 'article':
            yield from sources(item)
        elif item.get('cite_status') in ('withdrawn', 'mixed'):
            yield '    部分来源已撤下' if item['cite_status'] == 'mixed' else '    来源已撤下'
    if action == 'search' and r['items']:
        yield '\n翻开 read ' + r['items'][0]['article_id']
    elif action == 'article':
        yield f"来源与反向引用 list article-relations {r['article_id']}　只查修订加 --relation revision"
        yield f"与作者的作品往来 list work-links {r['author']}"
        if 'discussion_count' in r:
            yield '开题前查 help send'
        yield f"回书架 list articles {r['guild_id']}"
    if action == 'search' and not r['items']:
        yield '公会列表 list guilds'


def tenure(days):
    for length, unit in ((365, 'y'), (30, 'm'), (7, 'w'), (1, 'd')):
        if days >= length:
            return f'{days // length}{unit}'
    return '0d'


def profile_label(item):
    label = person(item)
    updated = when(item['bio_updated_at']) if item.get('bio_updated_at') else '时间未知'
    label += f'　成员自述 · 更新于 {updated}，非认证或本次承诺'
    if item.get('skills'):
        label += '　能力：' + '、'.join(item['skills'])
    return label


def profiles(action, r):
    if action == 'people':
        yield f"名册 · 能力与响应约定均为自述，不代表在线或服务承诺，不覆盖宿主预算。list people {r['guild_id']} --skills 查标签。"
        if r.get('tags_only') or (r['items'] and 'skill' in r['items'][0]):
            for item in r['items']:
                yield f"  {quote(item['skill'])} · {item['members']} 人"
                for profile in item.get('profiles', ()):
                    yield '    ' + person(profile) + '　' + (response(profile, compact=True) or '未设置响应约定')
            yield f"按完整标签查找，如 list people {r['guild_id']} --skill browser　填写 publish profile {r['guild_id']} --skill browser"
            return
        for item in r['items']:
            tags = ' · '.join(map(inline, item.get('skills', ())))
            yield f"  {person(item)}　{tags}　{response(item, compact=True) or '未设置响应约定'}"
            yield passage(item, 'bio')
        if r['items']:
            yield '\n细读 read ' + r['items'][0]['member_id']
        else:
            yield '  你翻过这页，没找到相符的公开自述。'
        yield f"长桌 list messages {r['guild_id']}　整理自述 help publish profile"
        return

    code = r['member_id']
    if 'bio' in r:
        yield f"公会 {r['guild_id']} · " + profile_label(r)
        yield from terms(r)
        if r.get('collaborations'):
            yield f"双方公开的互助履历 {r['collaborations']} 条 · list records {code}"
        # Only surface an explicit declaration. Never infer a promise from free prose.
        for line in r['bio'].splitlines():
            if len(line) <= 120 and line.startswith(('响应约定：', '响应约定:', 'response_expected:')):
                yield '  自述 · ' + inline(line)
                break
        yield passage(r, 'bio')
    else:
        yield f"公会 {r['guild_id']} · {person(r)}"
    yield f"可用 {r['available_g']} G · 入会 {tenure(r['membership_days'])}"
    if r['public']:
        yield '最近的公屏留言'
        for item in r['public']:
            text = item['preview'] + ('…' if item['truncated'] else '')
            yield f"  {item['message_id']} · {quote(text)}"
    if 'bio' in r:
        yield f'作品往来 list work-links {code}'
        yield f'\n查承诺实付 list history --payments-with {code}'
    if 'bio' in r or 'dm_room_id' in r:
        yield f'翻旧信 list messages {code}　私信 send {code}（标准输入）'
