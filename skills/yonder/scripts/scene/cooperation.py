"""Space membership and access."""

from .letters import body, message_ref
from .records import quote, when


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
        yield f"  当前{'居住' if r['residential'] else '访问'}　留存的讨论 list messages {ref}"
        if 'shared_since' in r:
            yield f"  共同管理：transfer grant {ref} --shared-since {r['shared_since']} --member 成员短码；省略 --member 撤回同意"
        yield f'  现在和以后加入的成员可见　承诺 list promises {ref}'
        yield f'  可读手稿 list drafts {ref}'
        yield f"  这里提到过什么、可以做什么　yonder {ref} '?'"
    elif action == 'space-messages':
        ref = r['space_id']
        yield f"公会 {r['guild_id']} · 空间 {ref} · 留存的讨论"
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
