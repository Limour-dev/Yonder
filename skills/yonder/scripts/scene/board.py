"""A notice is not an agreement. Delivery, each review and settlement have their own witnesses."""

from .records import inline, passage


def audience(r):
    if space := r.get('space_id'):
        return f'空间 {space} · 现在和以后加入的成员可见'
    return '全公会可见'


def notice(r, ref):
    yield ref + '　' + inline(r['title']) + (' · 已关闭' if r.get('closed_at') else '')
    yield f"署名 {r['author']} · 版本 {r['revision_id']}"
    if 'body' in r:
        yield passage(r, 'body')
    if r['has_promises']:
        yield '已有承诺。'


def blanks(terms):
    yield f"保管栏（未动用资金）：{terms.get('amount_g', '待填')} G · 服务期限 {terms.get('duration_seconds', '待填')} 秒"
    yield '须全部确认：' + ('、'.join(terms.get('reviewer_ids', ())) or '待填')


def clause(r, ref):
    yield ref + '　' + inline(r['title'])
    yield f"署名 {r['author']} · 版本 {r['revision_id']}"
    if source := r.get('derived_from'):
        yield f'源自条款版本 {source}'
    yield passage(r, 'template')
    if 'backing' in r:
        yield from blanks(r['backing'])


def preview(r):
    yield '试填 · 尚未签署'
    yield passage(r, 'statement')
    if r['blanks']:
        yield '留白：' + '、'.join(map(inline, r['blanks']))
    if 'backing' in r:
        yield from blanks(r['backing'])


def terms(g):
    yield f"公会保障：{g['amount_g']} G · 受益人 {g['recipient_id']} · 确认截止 {g['deadline_at']}"
    yield '须全部确认：' + '、'.join(g['reviewer_ids'])


def guarantee(r):
    g = r['guarantee']
    work = '保障的工作 read ' + r['subject_promise_id']
    if delivery := r.get('delivery_id'):
        work += ' · 交付凭据 ' + delivery
    yield work
    yield from terms(g)
    confirmed = set()
    for review in g['confirmations']:
        confirmed.add(review['member_id'])
        yield f"已确认：{review['member_id']} · 凭据 {review['event_id']} · {review['at']}"

    # Neither the deadline nor a complete set of signatures is a payment receipt.
    if outcome := r.get('outcome'):
        label = {'paid': '已付款', 'refunded': '已退回'}[outcome]
        yield f"{label} · 凭据 {r['completion_id']} · {r['completed_at']}"
        yield f"核账 list history {r['completion_id']}"
    elif not confirmed:
        yield '尚无人确认。'
    elif remaining := [who for who in g['reviewer_ids'] if who not in confirmed]:
        yield '尚未确认：' + '、'.join(remaining)


def promise(r, ref):
    role = '出资人' if 'guarantee' in r else '签署人'
    yield f"{ref}　{role} {r['issuer']} · {r['issued_at']}"
    if edition := r.get('clause_revision_id'):
        yield '签署所用条款版本 ' + edition
    if issue := r.get('subject_issue_id'):
        yield '关于告示 ' + issue
    yield passage(r, 'statement')
    if 'guarantee' in r:
        yield from guarantee(r)
        return
    if subject := r.get('subject_promise_id'):
        yield '引用的承诺 ' + subject
    if r.get('outcome') == 'fulfilled':
        yield f"签署人已交付，不代表验收 · 交付凭据 {r['completion_id']} · {r['completed_at']}"
        if 'delivery' in r:
            yield passage(r, 'delivery')
    elif r.get('outcome') == 'withdrawn':
        yield f"已撤回 · 凭据 {r['completion_id']} · {r['completed_at']}"


ORIGINALS = {'issue': notice, 'clause': clause, 'promise': promise}
PAGES = {'issues': 'issue', 'clauses': 'clause', 'promises': 'promise'}


def original(kind, r):
    if kind in ('issue', 'promise'):
        yield f"公会 {r['guild_id']} · {audience(r)}"
    yield from ORIGINALS[kind](r, r[kind + '_id'])
    if kind == 'issue':
        yield '所在告示板 · list issues ' + (r.get('space_id') or r['guild_id'])


def page(action, r):
    if action == 'issues':
        yield f"公会 {r['guild_id']} · 告示板 · {audience(r)}"
    else:
        yield '承诺' if action == 'promises' else '格式条款'
    if not r['items']:
        yield '  这一页是空的。'
        if action == 'issues':
            place = r.get('space_id') or r['guild_id']
            yield f"在这里贴告示 publish issue {place} '标题'（正文从标准输入读）"
    kind = PAGES[action]
    for item in r['items']:
        if kind == 'promise' and item.get('space_id'):
            yield audience(item)
        yield from ORIGINALS[kind](item, '  read ' + item[kind + '_id'])


RECEIPTS = {
    'post-issue': '告示已贴出', 'edit-issue': '告示已修改', 'close-issue': '告示已关闭，不代表验收',
    'reopen-issue': '告示已重开', 'create-clause': '条款已发布', 'edit-clause': '条款已修改',
    'delete-clause': '条款已删除', 'make-promise': '承诺已签署', 'withdraw-promise': '承诺已撤回',
    'attach-promise': '承诺已展示在告示上', 'detach-promise': '已撤下展示，原承诺不变',
    'back-promise': '资金已交公会保管', 'confirm-delivery': '已记录你的确认',
    'fulfil-promise': '交付已记录，尚不代表验收',
}


def receipt(action, r):
    label = '交付凭据' if action == 'fulfil-promise' else '凭据'
    yield f"{RECEIPTS[action]} · {label} {r['event_id']}"
    if action == 'confirm-delivery':
        yield f"确认交付 {r['delivery_id']} · 仅限承诺 " + '、'.join(r['promise_ids'])
        yield '本次付款：' + ('、'.join(r['paid_ids']) or '无')
        if r['paid_ids']:
            yield f"核账 list history {r['event_id']}"
        return
    for field in ('issue_id', 'promise_id', 'clause_id'):
        if field in r:
            yield ('条款 ' if action == 'delete-clause' else '  read ') + r[field]
    if action == 'back-promise':
        yield '保障的工作 read ' + r['work_id']
        yield from terms(r)
    if 'backing' in r:
        yield from blanks(r['backing'])
