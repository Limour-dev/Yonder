"""Article topics, flat replies and single-post verification."""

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
            yield '    首帖已撤下' if item['withdrawn'] else passage(item, 'excerpt')
        yield '开题或筛选查 help threads'
    elif action in ('discussion', 'discussion-post'):
        yield f"文献讨论 · {TYPES[r['kind']]}　话题 discussion {r['discussion_id']}"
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
