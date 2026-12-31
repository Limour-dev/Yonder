"""Delivery, each review and settlement have their own witnesses."""
from .records import passage


def audience(r):
    if space := r.get('space_id'):
        return f'空间 {space} · 现在和以后加入的成员可见'
    return '全公会可见'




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


def original(r):
    yield f"公会 {r['guild_id']} · {audience(r)}"
    yield from promise(r, r['promise_id'])


def page(r):
    yield '承诺'
    if not r['items']:
        yield '  这一页是空的。'
    for item in r['items']:
        if item.get('space_id'):
            yield audience(item)
        yield from promise(item, '  read ' + item['promise_id'])


RECEIPTS = {
    'make-promise': '承诺已签署', 'withdraw-promise': '承诺已撤回',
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
    if 'promise_id' in r:
        yield '  read ' + r['promise_id']
    if action == 'back-promise':
        yield '保障的工作 read ' + r['work_id']
        yield from terms(r)
