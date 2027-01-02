"""Space membership and access."""

from .letters import body, message_ref
from .records import quote, when


def space_name(place, *, access=False):
    if resident := place.get('resident'):
        if resident['is_self']:
            return '我的内部' if access else '我自己'
        name = resident['name']
        return (quote(name) if name != resident['member_id'] else name) + '的内部'
    return quote(place['title']) if place['title'] else '未命名空间'


def outside(r):
    if place := r.get('outside_space_id'):
        yield f"  外面是 {place}　" + ('可进入' if r['can_enter_outside'] else '尚无进入权')
    elif holder := r.get('holder_id'):
        yield f"  由 {holder} 直接持有"
    elif r.get('in_transit'):
        yield '  递送中 ' + r.get('message_id', '')
    elif key := r.get('attached_to'):
        yield f'  附在 {key}'

def spaces(action, r):
    if action == 'spaces':
        yield f"公会概览 {r['guild_id']}　　固定受众的交谈　list chats {r['guild_id']}"
        yield f"我可进入的空间　探索所有去处：list spaces {r['guild_id']} --explore"
        if not r['items']:
            yield '  这一页是空的。'
        for item in r['items']:
            yield space_name(item) + f"  查看 read {item['space_id']}　往来 {item['room_id']}"
    elif action == 'space':
        yield f"公会 {r['guild_id']} · {space_name(r)} {r['space_id']}"
        if resident := r.get('resident'):
            if resident['is_self']:
                yield '  每位居民生来就有自己的内部。直接放在这里的物件，就是你的随身物。'
            else:
                yield f"  居民 {resident['member_id']} 的随身物就在这里。"
        elif 'object_id' in r:
            yield f"  同一个存在 · {r['object_id']}　标记 {r['mark']}"
            yield from outside(r)
        yield f"  这里的展示 list displays {r['space_id']}　物件 list objects {r['guild_id']} --space {r['space_id']}"
        if r['can_grant']:
            yield f"  给予永久通行权：grant entry {r['space_id']} --member 成员短码"
        yield '  可进入者 ' + '、'.join(r['member_ids'])
        ref = r['space_id']
        yield f"  这里的往来 {r['room_id']}　留言 send {r['room_id']}"
        yield f'  现在能进入的人可读留存的历史，后来取得资格的人也一样。承诺 list promises {ref}'
        yield f'  可读手稿 list drafts {ref}'
        yield f"  这里提到过什么、可以做什么　yonder {ref} '?'"
    elif action == 'space-messages':
        ref = r['space_id']
        yield f"公会 {r['guild_id']} · 空间 {ref} · 这里的往来 {r['room']['room_id']}"
        items = r['items']
        if not items:
            yield '  这一页是空的。'
        for item in items:
            yield f"  {item['sender']}　{when(item['sent_at'])}　留言 {message_ref(item)}"
            yield from body(item)
    else:
        yield f"收据 {r['event_id']}　空间 {r['space_id']}"
        if action == 'send-space':
            yield f"  已留言 {r['message_id']} · 往来 {r['room_id']}"
        elif action == 'leave-space':
            yield '  已放弃个人通行权。其他通路与授权能力不变。'
        else:
            yield f"已建立空间 {r['space_id']}，目前只有你能进入。"
    if action == 'spaces':
        yield f"查看通行权 list passages {r['guild_id']}　另建空间 help create space"
    elif action != 'space':
        yield f"我的空间 list spaces {r['guild_id']}"
