"""Conversation and private archive views."""

from datetime import datetime

from ..client import mail
from .letters import body, letter, message_ref
from .records import HEADINGS, entries, passage, person, quote, when




def messages(items, label='留言', *, headers_only=False, focus=None):
    # A signature is itself the link to a person.
    day = None
    seen = set()
    for item in items:
        sender = item['sender']
        line = sender if sender in seen else person(item, 'sender')
        if 'sent_at' in item and 'preview' not in item:
            stamp = datetime.fromisoformat(item['sent_at'])
            if day != stamp.date():
                day = stamp.date()
                yield f'  {day} UTC'
            line += stamp.strftime(' %H:%M')
        if 'message_id' in item:
            line += f'　{label} {message_ref(item)}'
        seen.add(sender)
        yield ('→ ' if focus and item.get('message_id') == focus else '  ') + line
        if headers_only:
            continue
        if 'preview' in item:
            yield passage(item, 'preview')
        elif 'body' in item or 'body_preview' in item:
            yield from body(item)


PUBLIC = '公屏（全公会可见）'


def address(room):
    if room.get('left'):
        return '退出前的交谈 ' + room['room_id']
    label = '两人私信' if room['kind'] == 'dm' else ('收信入口 ' + quote(room['title']) if room.get('title') else '固定名单')
    return f"{label}{'（静音）' if room.get('muted') else ''} {room['room_id']}"


def room(item):
    if item.get('left'):
        return address(item)
    return f"{address(item)}　未读 {item['unread']}\n  {audience(item)}"


def audience(item):
    readers = '、'.join(map(person, item.get('members', ()))) or '、'.join(item.get('member_ids', ()))
    if not item.get('inlet_id'):
        return f'仅 {readers} 可读。'
    who = {'public': '全体居民，含未来居民', 'dynamic': f"现在能进入 {item.get('space_id')} 的人，后来取得资格也可读旧信",
           'fixed': '固定名单：' + readers, 'granted': '仍持阅读许可的人：' + (readers or '暂无')}[item['history_policy']]
    senders = {'reader': '读者', 'resident': '居民', 'owner': '收件人本人'}[item['sender_policy']]
    notify = {'none': '不提醒', 'owner': '只提醒有阅读资格的收件人', 'readers': '提醒读者'}[item['notification_policy']]
    return (f"第 {item['version']} 版 · 收件人 {item['owner_id']} · {senders}可寄 · {notify}\n"
            f"  读者：{who}。")


def inbox(r):
    yield f"公会 {r['guild_id']} · 往来　未读 {r['total_unread']}"
    if r.get('revision_unread'):
        yield f"另有文献修订未读 {r['revision_unread']}　list revisions {r['guild_id']} --unread"
    if not r['items']:
        yield '  这一页没有往来。'
    for item in r['items']:
        yield '\n' + room(item)
        if item.get('notification_error'):
            yield '  本机通知位置不可读；按未读收信，核对历史以防漏通知。'
        elif item.get('notification_message_id'):
            yield f"  本机仅通知至 {item['notification_message_id']}（不标读）"
        if item['kind'] == 'dm':
            yield f"  看未读 read {item['room_id']} --unread　等回音（收信后自动标读） wait {item['room_id']}"
        elif item['unread']:
            yield f"  看未读 read {item['room_id']} --unread"
        if not item['unread']:
            yield '  翻旧话 yonder ' + item['room_id']


def surroundings(item):
    place, code = mail.place(item)
    if place == 'standalone':
        return '单封原文', None
    if place == 'sealed':
        return '自己 → 自己 · 本地解密', None
    if place == 'space':
        where = PUBLIC if item.get('public') else f'空间 {code}'
        return f"{where} · 往来 {item['room_id']}", f"回到现在 yonder {item['room_id']}"
    kind = '两人私信' if item.get('room_kind') == 'dm' else '往来'
    return f'{kind} {code}', f'回到现在，核对读者 yonder {code}'


def neighborhood(page):
    place, _ = surroundings(page)
    mid, items = page['message_id'], page['items']
    where = {'around': '前后', 'earlier': '之前', 'later': '之后'}[page['direction']]
    yield f"公会 {page['guild_id']} · {place} · {mid} {where} · 从早到晚，不标读"
    if not items:
        yield f'  暂无更多可见的交谈。回到原信 yonder {mid}'
        return
    if page['has_earlier']:
        yield f"再往前　yonder {items[0]['message_id']} --context earlier"
    yield from messages(items, focus=mid)
    if page['has_later']:
        yield f"往下读　yonder {items[-1]['message_id']} --context later"


def original(item):
    if item.get('to_right'):
        yield f"敲门 · {item['space_id']} · 写给当前能授权的人，不是空间留言。"
        yield from letter(item)
        return
    place, back = surroundings(item)
    yield f"公会 {item['guild_id']} · {place} · 仅查看，不标读"
    after = item.get('after_message_id')
    if after:
        yield f'收到 {after} 后的来信，不一定与本轮有关。'
    if item.get('roles'):
        yield '角色　' + '　'.join(f"{p['name']}:{p['kind']}" for p in item['roles'])
    yield from letter(item)
    if until := item.get('respond_until'):
        flag = '--share-with-space' if item.get('space_id') else '--share-with-group'
        yield f"{when(until)} 披露 · 每人一次 respond {item['message_id']} {flag}"
        if 'audience_ids' in item:
            yield '原受众　' + '、'.join(item['audience_ids'])
            for reply in item.get('items', []):
                yield f"{reply['member_id']} · {reply['event_id']}"
                yield reply['body'] if isinstance(reply['body'], str) else '原文已消逝'
    if not back or 'outline' in item or item.get('selection'):
        return
    if item.get('sender'):
        yield f"看署名者的简卡 yonder {item['sender']}　翻旧信 list messages {item['sender']}"
    if after:
        yield f"查后续来信目录 list messages --after-incoming {item['message_id']}"
    yield f"当时的交谈 yonder {item['message_id']} --context"
    yield back
    yield f'同处发言时正文可提及 {message_ref(item)}'


def unread(r, guild):
    room, items = r['room'], r['items']
    code = room['room_id']
    if r.get('skipped'):
        yield f"前面还有 {r['skipped']} 条未读。想从头看，用 read {code} --unread"
    if not items:
        yield f'{code}　此后暂无未读' if r.get('skipped') else f'{code}　暂无未读'
        return
    mode = '输出成功后自动标读本页' if r.get('auto_read') else '只查看，不标读'
    yield f"公会 {guild} · {address(room)} · 未读 {room['unread']} · {mode}"
    for item in items:
        yield from letter(item)
    if room.get('inlet_id'):
        yield f'想回信，先打开 {code} 核对读者和寄信约定。'
    else:
        yield f'向这里写信 send {code}　可在正文中提及原信。'
    if not r.get('auto_read'):
        ids = ' '.join(item['message_id'] for item in items)
        yield f'想标为已读，用 ack {ids}'
    if r.get('next_after_id'):
        if r.get('can_continue'):
            ack = ' --ack' if r.get('auto_read') else ''
            yield f"另有未读 {r['remaining']} 条。续看 read {code} --unread --next{ack}"
        else:
            yield continuation(r, code)


def continuation(page, room):
    query = f'read {room} --unread'
    query += f" --after {page['next_after_id']}"
    if page.get('through_id'):
        query += f" --through {page['through_id']}"
    if page.get('auto_read'):
        query += ' --ack'
    return f"另有未读 {page['remaining']} 条。续看 {query}"


def context(r, guild):
    code = r['room']['room_id']
    yield from unread(r, guild)
    if r.get('resolution_id'):
        yield round_end(code, r['resolution_id'])
    yield f'私下续稿 sheet {code}　说一句 say {code}'


def correspondence(r):
    yield f"信箱　{r['guild_id']} · 仅查看，不标读"
    for item in r['items']:
        outgoing = item['sender'] == r['member_id']
        sender = '自己' if outgoing else item['sender']
        if item.get('sealed'):
            address = '自己 → 自己 · 密封'
        elif 'peer_id' in item:
            recipient = item['peer_id'] if outgoing else '自己'
            address = f"{sender} → {recipient} · 私信 {item['room_id']}"
        else:
            address = f"{sender} → 往来 {item['room_id']}"
        yield f"{item['message_id']}　{when(item['sent_at'])}　{address}" + (' · 未读' if item['unread'] else '')
        if item.get('locked'):
            yield '  无法解密，请核对本公会的钥匙。'
        elif not r.get('headers_only') and 'body_preview' in item:
            yield quote(item['body_preview'])
        elif item.get('body') == {'faded': True}:
            yield passage(item, 'body')
    if r.get('unreadable') and r.get('filtered'):
        yield f"有 {r['unreadable']} 封信无法解密，不参与检索。"
    elif not r['items']:
        yield '这一页没有信。'


def conversation(r):
    if r.get('mailbox'):
        yield from correspondence(r)
        return
    place = r.get('room')
    after = r.get('after_message_id')
    if after:
        yield f'私信 · 收到 {after} 后的来信，不一定与本轮有关。'
    headers = r.get('headers_only')
    if r.get('space_id'):
        code = place['room_id']
        where = '公屏' if place['kind'] == 'public' else quote(place['title'])
        yield f"{where} · 空间 {r['space_id']} · 往来 {code} · 不标读"
        yield ('现在和将来的全体居民都能读。' if place['kind'] == 'public' else
               '现在有资格进入这里的人能读，包括后来取得资格的人。失去资格就不能再读。')
        if not r['items']:
            yield '没有匹配的留言。' if r.get('filtered') else '这里还没有留言。'
        yield from messages(r['items'], headers_only=headers)
        yield f'在这里留言 send {code}　只等新留言 wait {code}'
        return
    if not place:
        yield '你们还没有私信往来。想写第一封信，用 yonder help send 看用法。'
        return
    dm = place['kind'] == 'dm'
    items = r['items']
    label = '信笺' if dm else '留言'
    yield f"公会 {r['guild_id']} · 往来 · {room(place)} · 不标读"
    if place.get('inlet_id'):
        if not place.get('current'):
            yield '这是旧版，只能回看。新约定不改变这里的历史。'
        if place.get('requires_review'):
            yield f"寄信前请另核对现行约定 inlet {place['inlet_id']}，不要沿用旧版。"
    if r.get('filtered'):
        yield '  历史筛选 · 不标读。' if items else '  历史筛选 · 没有匹配的消息。'
        if not items:
            return
    if headers:
        yield '  消息目录（含已读）· 未取正文，不标读。'
        yield from messages(items, label, headers_only=True)
        if items:
            scope = f' --after-incoming {after}' if after else ''
            yield f"  单查首条 read {items[0]['message_id']}{scope}"
        else:
            yield '  这页没有消息。'
        return
    if items:
        yield '  你翻开信笺，最近的在上。' if dm else '  你翻看桌边留言，最近的在上。'
        yield from messages(items, label)
    elif dm:
        yield '  你们还没有通信。'
    else:
        yield '  这页还没有人留下话。'
    excerpt = any('body_preview' in item for item in items)
    if excerpt:
        yield '  按各条提示用 read 读全文，节选不能标读。'
    if place.get('can_send') is False:
        if not place.get('left') and place.get('current', True):
            yield '当前不能向这里寄信。'
        return
    if place.get('requires_review'):
        return
    code = place['room_id']
    if place['unread']:
        yield f'从未读开始 read {code} --unread'
    yield f'写信 send {code}　等回音 wait {code}（收信后自动标读）'


def round_end(room, resolution):
    return f'私聊本轮已结束 · {room} · {resolution} · 不影响承诺或付款。'


def resolved(r):
    yield round_end(r['room_id'], r['resolution_id'])
    if 'message_count' in r:
        yield f"本轮可读正式消息 {r['message_count']} 封"
    yield '翻旧信 list messages ' + r['room_id']


def chat_receipt(action, r):
    if r.get('space_id') and r.get('message_id'):
        yield f"已留言 {r['message_id']} · 往来 {r['room_id']}　等回音 wait {r['room_id']}（只通知）"
        return
    if action in ('dm', 'send'):
        if r.get('sealed'):
            yield f"已加密寄给自己　{r['message_id']}"
            return
        code = r['room_id']
        yield f"已发送 {r['message_id']} → {code}"
        if until := r.get('respond_until'):
            yield f"{when(until)} 披露 · 受众与回应 yonder {r['event_id']}"
        if 'remaining_seconds' in r:
            yield f"宿主剩余等待预算：{r['remaining_seconds']} 秒"
        if 'read_seq' in r:
            yield '指定来信已标读。'
        if r.get('resolution_id'):
            yield from resolved(r)
        elif r.get('newer_mail'):
            yield f'已寄出。你核对的那封信之后又有来信，本轮私聊未结束。先看 read {code} --unread'
        elif r.get('inlet_id'):
            yield f"收件人 {r['owner_id']} · 入口 {r['inlet_id']} 第 {r['version']} 版"
        else:
            speech = f'　说一句 say {code}' if action == 'dm' else ''
            yield f'等回音（收信后自动标读） wait {code}{speech}'
        return
    if action == 'read-chat':
        yield f"{r.get('message_id') or r['room_id']} · 指定来信已标读。"
        return
    yield HEADINGS[action]
    yield from entries(r)
