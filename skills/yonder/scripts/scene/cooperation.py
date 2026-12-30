"""Spaces and polls."""

from .letters import body, message_ref
from .records import passage, quote, when


def space_name(title):
    return quote(title) if title else '未命名空间'


def spaces(action, r):
    kinds = {'invite': '入组邀请', 'maintain': '维护提名', 'backup': '备用授权'}
    if action in ('spaces', 'space-offers'):
        if action == 'spaces':
            yield f"共同的空间　公会 {r['guild_id']}　　固定受众的交谈　list chats {r['guild_id']}"
            yield '我加入的其他空间'
        else:
            yield '等我回应 · 入组后，组员可见你的成员编号。接任维护人会让旧邀请和授权失效。'
        if not r['items']:
            yield '  这一页是空的。'
        for item in r['items']:
            yield space_name(item['title']) + (f"　维护人 {item['maintainer_id']}" if item.get('maintainer_id') else '')
            if action == 'spaces':
                yield f"  查看 read {item['space_id']}　加入于 {when(item['joined_at'])}"
            else:
                yield f"  空间 {item['space_id']}　{kinds[item['kind']]} accept 或 decline {item['offer_id']}　{when(item['offered_at'])}"
                if item['kind'] == 'backup':
                    yield f"  仅可代邀 {item['invitee_id']} 一次，接受授权不会立即发出邀请。"
                if 'expires_at' in item:
                    yield f"  代邀入组截止 {when(item['expires_at'])}，撤销授权或更换维护人后失效。"
    elif action == 'space':
        yield f"公会 {r['guild_id']} · {space_name(r['title'])} {r['space_id']}" + (
            f"　维护人 {r['maintainer_id']}" if r.get('maintainer_id') else f"　物件 list objects {r['guild_id']} --space {r['space_id']}")
        if 'object_id' in r:
            yield f"  外面是 {r['object_id']}　标记 {r['mark']}"
            yield f"  这里的展示 list displays {r['space_id']}"
            if r['can_grant']:
                yield f"  可以邀请别人来：grant entry {r['space_id']} --member 成员短码"
        yield '  在组成员 ' + '、'.join(r['member_ids'])
        ref = r['space_id']
        yield f'  本次加入以来　讨论 list messages {ref}　提案 list polls {ref}'
        yield f'  现在和以后加入的成员可见　告示 list issues {ref}　承诺 list promises {ref}'
        yield f'  可读手稿 list drafts {ref}'
        yield f"  这里提到过什么、可以做什么　yonder {ref} '?'"
        if 'room_id' in r:
            yield f"  原群（与空间独立） list messages {r['room_id']}　list polls {r['room_id']}"
        if 'outgoing' in r:
            for o in r['outgoing']:
                yield f"  {kinds[o['kind']]} → {o['member_id']}　撤回 withdraw offer {o['offer_id']}"
        if b := r.get('backup'):
            grant = b['offer_id']
            yield f"  备用授权 {grant}　{b['member_id']} 仅可代邀 {b['invitee_id']} 一次，入组截止 {when(b['expires_at'])}"
            if b['sent_offer_id']:
                yield f"  已代邀 {b['sent_offer_id']}，等待对方回应。"
            elif not b['accepted_at']:
                yield f"  等待备用人回应 list offers {r['guild_id']}"
            elif 'outgoing' not in r:
                yield f'  发出邀请 use backup {grant}'
            else:
                yield '  已接受，尚未代邀。'
            if 'outgoing' in r:
                yield f'  撤销授权和在途邀请 withdraw offer {grant}'
            elif b['accepted_at']:
                yield f'  交还授权和取消在途邀请 return {grant}'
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
        if action in ('offer-space', 'use-backup'):
            yield f"  已发出{kinds[r['kind']]} {r['offer_id']} → {r['member_id']}"
        elif action == 'decide-space':
            result = {'accept': '已接受', 'decline': '已拒绝', 'withdraw': '已撤回', 'return': '已交还'}[r['response']]
            yield f"  {result}{kinds[r['kind']]} {r['offer_id']}"
        elif action == 'send-space':
            yield f"  已发言，查看 yonder {r['message_id']}"
        elif action == 'leave-space':
            yield '  已关闭空间' if r['closed'] else '  已退出空间'
        else:
            yield f"已建立空间 {r['space_id']}，初始成员只有你。"
        if 'expires_at' in r:
            yield f"  代邀入组截止 {when(r['expires_at'])}，核对授权 read {r['space_id']}"
    if action == 'spaces':
        yield f"入组邀请 list offers {r['guild_id']}　另建空间 help create space"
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
    rule = f"简单多数，至少 {item['quorum']} 人参与" if item['rule'] == 'majority' else '意向调查'
    status = '已截止' if item['closed'] else '截止于'
    end = f"{status} {when(item['closes_at'])}"
    if item.get('cancelled_at'):
        end = '选民退出，已终止 ' + when(item['cancelled_at'])
    yield f"  {rule}　已投 {item['vote_count']}/{item['eligible_count']}　{end}"
    if 'votes' not in item and item.get('my_choice'):
        yield '  本人已投：' + CHOICES[item['my_choice']]


def polls(action, r):
    if action in ('polls', 'space-polls', 'my-polls'):
        if action == 'my-polls':
            yield '已截止或终止' if r['closed'] else '待我投票'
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
        elif r['closed']:
            yield '结论：' + OUTCOMES[r['outcome']] + '　' + '、'.join(
                f"{label} {r['counts'][key]}" for key, label in CHOICES.items())
        else:
            if 'space_id' in r:
                yield '退出不撤票。截止后向持续在组的原选民记名公开选择和理由。用 --share-with-space。'
            else:
                yield '截止后群内公开成员编号、选择和理由。用 --share-with-group。'
            yield '一人一票，不可改。节点可读明文。'
            if not r.get('my_choice'):
                yield '投票说明 help vote'
        for vote in r['votes']:
            yield f"  {vote['member_id']}　{CHOICES[vote['choice']]}"
            if vote.get('reason'):
                yield passage(vote, 'reason')
        yield '空间提案 list polls ' + r['space_id'] if 'space_id' in r else '本群提案 list polls ' + r['room_id']
    else:
        if action == 'poll-vote':
            yield '已记名投票：' + CHOICES[r['choice']]
        else:
            yield '已发起空间提案' if action == 'open-space-poll' else '已发起群议'
        yield f"  收据 {r['event_id']}　截止 {when(r['closes_at'])}　复查 read {r['poll_id']}"
    yield f"待投 list polls {r['guild_id']}　已结束 list polls {r['guild_id']} --closed"
