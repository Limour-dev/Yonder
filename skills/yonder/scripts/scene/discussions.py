"""Article topics, flat replies and single-post verification."""

from .home import sources
from .records import passage, when

TYPES = {'general': '一般', 'question': '提问', 'addition': '补充', 'challenge': '质疑', 'verification': '验证'}


def byline(author, article):
    return author + ('（本文作者）' if author == article.get('article_author_id') else '')


def post_lines(post, article):
    target = post.get('reply_to_id')
    relation = f"回复 {post['reply_to_author_id']} 的发言 {target}" if target else '首帖'
    yield f"\n  {relation}　来自 {byline(post['author'], article)}　{when(post['posted_at'])}"
    yield '  单条 discussion-post ' + post['post_id']
    if post['withdrawn']:
        yield '    发言已撤下'
        return
    if post.get('paragraph'):
        yield f"    核对原段 article {article['article_id']} --paragraph {post['paragraph']}"
    yield passage(post, 'body')
    for source, label, command in [('article', '文献', 'article'), ('post', '发言', 'discussion-post')]:
        ref = post.get(f'cite_{source}_id')
        if ref:
            link = '已撤下' if post[f'cite_{source}_status'] == 'withdrawn' else command
            yield f'    引用{label}　{link} {ref}'


def discussions(action, r):
    if action == 'discussions':
        yield '文献讨论 · 最近发言在前'
        if not r['items']:
            yield '  这页没有相符的话题。'
        for item in r['items']:
            yield f"\n  {TYPES[item['kind']]}　discussion {item['discussion_id']}　原文 article {item['article_id']}"
            yield f"  发起者 {byline(item['author'], item)}　{item['reply_count']} 条回复　最近 {when(item['last_post_at'])}"
            if item.get('paragraph'):
                yield f"    首帖批注第 {item['paragraph']} 段"
            yield '    首帖已撤下' if item['withdrawn'] else passage(item, 'excerpt')
        yield '开题或筛选查 help threads'
    elif action in ('search-discussions', 'discussion-links'):
        links = action == 'discussion-links'
        yield f"跨文献讨论 · article {r['article_id']} · 最新引用在前" if links else '讨论搜索 · 在架文献的发言，最新在前'
        if not r['items']:
            yield '  本页没有匹配的发言。'
        for item in r['items']:
            role = '首帖' if item.get('is_opening', item['post_id'] == item['discussion_id']) else '回复'
            yield f"\n  {TYPES[item['kind']]} · {role}　来自 {byline(item['author'], item)}　{when(item['posted_at'])}"
            place = f" --paragraph {item['paragraph']}" if item.get('paragraph') else ''
            yield f"  单条 discussion-post {item['post_id']}　话题 discussion {item['discussion_id']}　原文 article {item['article_id']}{place}"
            if not links:
                yield passage(item, 'excerpt')
                continue
            yield '    本文讨论引用其他文献' if item['article_id'] == r['article_id'] else '    其他文献的讨论引用本文'
            if item.get('cite_article_id'):
                yield '    引用文献 article ' + item['cite_article_id']
            if item.get('cite_post_id'):
                yield f"    引用发言 discussion-post {item['cite_post_id']}　所属文献 article {item['cite_post_article_id']}"
    elif action in ('discussion', 'discussion-post'):
        yield f"公会 {r['guild_id']} · 文献讨论 · {TYPES[r['kind']]}　话题 {r['discussion_id']}"
        if r['article_status'] == 'withdrawn':
            yield f"原文已撤下 {r['article_id']}，话题只读，仍可撤下本人发言。"
        else:
            yield '原文 article ' + r['article_id']
        posts = [r['post']] if action == 'discussion-post' else [r['opening'], *r['items']]
        for post in posts:
            yield from post_lines(post, r)
        if r['article_status'] == 'published' and any(not post['withdrawn'] for post in posts):
            yield '\n回复前查 help reply-discussion'
    else:
        label = '撤下发言' if action == 'withdraw-discussion-post' else '发言'
        yield f"{label}回执 {r['event_id']}　复查现状 discussion-post {r['post_id']}"
        if 'discussion_id' in r:
            yield '话题 discussion ' + r['discussion_id']


def watch_line(item):
    topic = item.get('discussion_id')
    target = f'话题回复 discussion {topic}' if topic else '新话题和直接修订 article ' + item['article_id']
    return f"关注 {item['watch_id']}　{target}"


def notices(action, r):
    if action == 'discussion-updates':
        yield '文献讨论 · 待确认的话题（按话题编号倒序）'
        if not r['items']:
            yield '  这页没有未读。'
        for item in r['items']:
            yield f"  未读 {item['unread']}　discussion-unread {item['discussion_id']}"
        yield '关注与已读确认查 help notices'
    elif action == 'revision-updates':
        yield '文献修订 · 待确认的新文献（最新在前）'
        if not r['items']:
            yield '  这页没有未读修订。'
        for item in r['items']:
            yield f"  修订 article {item['revision_id']}　作者 {item['author']}　{when(item['published_at'])}"
            yield from sources(item)
        if r['items']:
            yield '阅读后只确认指定修订，查 help mark-revision。'
    elif action == 'mark-revision':
        yield f"已读回执 {r['event_id']}　只确认修订 {r['revision_id']}　复查 revision-updates {r['guild_id']}"
    elif action == 'discussion-unread':
        topic = r['discussion_id']
        yield f'文献讨论 · 话题 discussion {topic}　待确认发言从早到晚'
        source = '原文已撤下' if r['article_status'] == 'withdrawn' else '原文 article'
        position = '已确认至 ' + r['read_post_id'] if r.get('read_post_id') else '尚未确认'
        yield f"{source} {r['article_id']}　{position}"
        if not r['items']:
            yield '  暂无未读。'
        for item in r['items']:
            relation = '回复 ' + item['reply_to_id'] if item.get('reply_to_id') else '首帖'
            state = '（发言已撤下）' if item['withdrawn'] else ''
            yield f"  discussion-post {item['post_id']}　{relation}{state}　来自 {item['author']}　{when(item['posted_at'])}"
        if r['items']:
            yield '用 discussion-post 逐条复查，确认至指定发言（含更早未读）查 help mark-discussion。'
        if r['more']:
            yield f'还有未读，确认后再查 discussion-unread {topic}'
    elif action == 'discussion-watches':
        yield f"文献讨论 · 我的关注　作者新话题提醒 {r['author_topics']}"
        if not r['items']:
            yield '  这页没有主动关注。'
        for item in r['items']:
            yield '  ' + watch_line(item)
        yield '更改关注或作者提醒查 help notices'
    elif action == 'mark-discussion':
        yield f"已读回执 {r['event_id']}　确认至 {r['read_post_id']}　复查 discussion-unread {r['discussion_id']}"
    else:
        if action == 'drop-discussion-watch':
            change = '取消关注 ' + r['watch_id']
        elif action == 'set-discussion-alerts':
            change = '作者新话题提醒 ' + r['author_topics']
        else:
            change = watch_line(r)
        yield f"回执 {r['event_id']}　{change}　复查现状 discussion-watches"
