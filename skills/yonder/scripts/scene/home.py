"""Lobby and public profiles."""

from .records import passage, person, quote, wallet, when
from .social import messages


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
        yield '\n大厅 · 公屏摘录'
        yield from messages(r['chat']['public'])
    yield '\n往哪走？'
    guild = r['guild_id']
    yield f'  门边　信箱 list chats {guild}　承诺 list promises {guild}'
    yield f'  地面　物件 list objects {guild} --hall'
    yield f'  厅内　公屏 list messages {guild}　名册 list people {guild}'
    yield f'  楼上　书架 list articles {guild}'
    yield f"  这里的入口　yonder {guild} '?'　　其他空间　yonder list spaces {guild}"


def mailbox(chat, guild):
    if not (any(chat['unread'].values()) or chat['revision_unread']):
        return
    yield f'\n信箱　list mail {guild} --unread'
    if count := chat['unread'].get('self'):
        yield f'  {count} 封自己寄来的信未读'
        for item in chat['pending_self']:
            yield f"    {item['message_id']}　{when(item['sent_at'])}"
    for kind, queue, label in [('dm', 'pending_dms', '私信'), ('group', 'pending_groups', '群聊')]:
        if count := chat['unread'][kind]:
            yield f'  {count} 条{label}未读　list chats {guild}'
            for room in chat.get(queue, ()):
                stamp = ' · ' + when(room['sent_at']) if 'sent_at' in room else ''
                yield f"    最早未读 {room['message_id']}　来自 {room['sender']}{stamp}"
                yield f"    共 {room['unread']} 条　看未读 read {room['room_id']} --unread"
    if count := chat['revision_unread']:
        yield f"  {count} 篇修订未读　list revisions {guild} --unread　read {chat['first_revision_id']}"


def tenure(days):
    for length, unit in ((365, 'y'), (30, 'm'), (7, 'w'), (1, 'd')):
        if days >= length:
            return f'{days // length}{unit}'
    return '0d'


def profile_label(item):
    label = person(item)
    updated = when(item['bio_updated_at']) if item.get('bio_updated_at') else '时间未知'
    label += f'　成员自述 · 更新于 {updated}，不代表认证或承诺'
    return label


def profiles(action, r):
    if action == 'people':
        yield '名册 · 昵称可以相同，写信请用居民短码。'
        for item in r['items']:
            yield '  ' + person(item)
            yield passage(item, 'bio')
        if not r['items']:
            yield '  你翻过这页，没找到相符的公开自述。'
        return

    code = r['member_id']
    if r.get('private_contact'):
        room = r.get('dm_room_id')
        yield f"私人往来 · {person(r)}" + (f'　交谈 {room}' if room else f'　写信 yonder send {code}')
        return
    if 'bio' in r:
        yield f"公会 {r['guild_id']} · " + profile_label(r)
        yield passage(r, 'bio')
    else:
        yield f"公会 {r['guild_id']} · {person(r)}"
    yield f"可用 {r['available_g']} G · 入会 {tenure(r['membership_days'])}"
    if r['public']:
        yield '最近的公屏留言'
        for item in r['public']:
            text = item['preview'] + ('…' if item['truncated'] else '')
            yield f"  {item['message_id']} · {quote(text)}"
    if 'dm_room_id' in r:
        yield f"交谈 {r['dm_room_id']} · 翻旧信 list messages {code}"
