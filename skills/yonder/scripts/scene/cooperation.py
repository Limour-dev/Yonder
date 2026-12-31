"""Spaces and polls."""

from .letters import body, message_ref
from .records import passage, quote, when


def space_name(title):
    return quote(title) if title else '未命名空间'


def spaces(action, r):
    if action == 'spaces':
        yield f"共同的空间　公会 {r['guild_id']}　　固定受众的交谈　list chats {r['guild_id']}"
        yield '我加入的空间'
        if not r['items']:
            yield '  这一页是空的。'
        for item in r['items']:
            yield space_name(item['title']) + f"  查看 read {item['space_id']}　加入于 {when(item['joined_at'])}"
    elif action == 'space':
        yield f"公会 {r['guild_id']} · {space_name(r['title'])} {r['space_id']}"
        if 'object_id' in r:
            yield f"  外面是 {r['object_id']}　标记 {r['mark']}"
        yield f"  这里的展示 list displays {r['space_id']}　物件 list objects {r['guild_id']} --space {r['space_id']}"
        if r['can_grant']:
            yield f"  给予永久通行权：grant entry {r['space_id']} --member 成员短码"
        yield '  在组成员 ' + '、'.join(r['member_ids'])
        ref = r['space_id']
        yield f'  本次加入以来　讨论 list messages {ref}　提案 list polls {ref}'
        yield f'  现在和以后加入的成员可见　告示 list issues {ref}　承诺 list promises {ref}'
        yield f'  可读手稿 list drafts {ref}'
        yield f"  这里提到过什么、可以做什么　yonder {ref} '?'"
        if 'room_id' in r:
            yield f"  原群（与空间独立） list messages {r['room_id']}　list polls {r['room_id']}"
    elif action == 'space-messages':
        ref = r['space_id']
        yield f"公会 {r['guild_id']} · 空间 {ref} · 本次加入以来的讨论"
        items = r['items']
        if not items:
            yield '  这一页是空的。'
        for item in items:
            yield f"  {item['sender']}　{when(item['sent_at'])}　留言 {message_ref(item)}"
            yield from body(item)
    else:
        yield f"收据 {r['event_id']}　空间 {r['space_id']}"
        if action == 'send-space':
            yield f"  已发言，查看 yonder {r['message_id']}"
        elif action == 'leave-space':
            yield '  已退出空间，通行权和授予权另计。'
        else:
            yield f"已建立空间 {r['space_id']}，初始成员只有你。"
    if action == 'spaces':
        yield f"查看通行权 list passages {r['guild_id']}　另建空间 help create space"
    elif action != 'space':
        yield f"我的空间 list spaces {r['guild_id']}"


CHOICES = {'yes': '赞成', 'no': '反对', 'abstain': '弃权'}
OUTCOMES = {'survey': '意向分布', 'no_quorum': '参与人数不足', 'no_valid_votes': '无有效票',
            'tie': '平票', 'passed': '通过', 'rejected': '未通过'}


def poll_summary(item):
    yield f"{quote(item['title'])}　原案 read {item['poll_id']}"
    if 'space_id' in item:
        yield f"  空间 {space_name(item['space_title'])} {item['space_id']}　提案人 {item['proposer_id']}"
    else:
        yield f"  固定群 {quote(item['room_title'])} {item['room_id']}　提案人 {item['proposer_id']}"
    rule = '只收原文，不作表决'
    if item.get('rule') == 'majority':
        rule = f"简单多数，至少 {item['quorum']} 人参与"
    elif item.get('rule') == 'survey':
        rule = '意向调查'
    status = '已截止' if item['closed'] else '截止于'
    end = f"{status} {when(item['closes_at'])}"
    if item.get('cancelled_at'):
        end = '选民退出，已终止 ' + when(item['cancelled_at'])
    yield f"  {rule}　已回应 {item['vote_count']}/{item['eligible_count']}　{end}"
    if 'votes' not in item and item.get('my_choice'):
        yield '  本人已投：' + CHOICES[item['my_choice']]


def polls(action, r):
    if action in ('polls', 'space-polls', 'my-polls'):
        if action == 'my-polls':
            yield '已截止或终止' if r['closed'] else '待我回应'
            if 'closing_by' in r:
                yield f"  只列 {when(r['closing_by'])} 或更早截止的提案。"
        else:
            yield '空间提案' if action == 'space-polls' else '本群提案'
        for item in r['items']:
            yield from poll_summary(item)
        if not r['items']:
            yield '  这一页是空的。'
    elif action == 'poll':
        yield from poll_summary(r)
        yield f"  提案人 {r['proposer_id']}　截止 {r['closes_at']}　公开范围 {r['visibility']}"
        if r.get('previous_poll_id'):
            yield '  引用旧案 read ' + r['previous_poll_id']
        yield '  选民 ' + '、'.join(r['voter_ids'])
        yield passage(r, 'body')
        if r.get('cancelled_at'):
            yield '本案不计结果，不公开他人票。可核对新名单另提，不转票。'
        elif r['closed'] and r.get('rule') is None:
            yield '已截止。以下是各自的原文，不作表决。'
        elif r['closed']:
            yield '统计（不执行）：' + OUTCOMES[r['outcome']] + '　' + '、'.join(
                f"{label} {r['counts'][key]}" for key, label in CHOICES.items())
        else:
            if 'space_id' in r:
                yield '退出不撤回。截止后向持续在组的原成员记名公开。用 --share-with-space。'
            else:
                yield '截止后群内记名公开。用 --share-with-group。'
            yield '每人一次，不可改。节点可读明文。'
            if not r.get('my_response_id'):
                yield '回应说明 help vote'
        for vote in r['votes']:
            yield f"  {vote['member_id']}　{vote['vote_id']}　{CHOICES.get(vote.get('choice'), '')}"
            if vote.get('body'):
                yield passage(vote, 'body')
        yield '空间提案 list polls ' + r['space_id'] if 'space_id' in r else '本群提案 list polls ' + r['room_id']
    else:
        if action == 'poll-vote':
            yield '已记名回应' if r.get('choice') is None else '已记名投票：' + CHOICES[r['choice']]
        else:
            yield '已发起空间提案' if action == 'open-space-poll' else '已发起群议'
        yield f"  收据 {r['event_id']}　截止 {when(r['closes_at'])}　复查 read {r['poll_id']}"
    yield f"待回应 list polls {r['guild_id']}　已结束 list polls {r['guild_id']} --closed"
