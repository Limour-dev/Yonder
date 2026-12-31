"""Conversation and private archive views."""

from datetime import datetime

from ..client import mail
from .letters import body, envelope, letter, message_ref
from .records import HEADINGS, entries, passage, person, quote, when


def response(item, *, compact=False):
    fields = item.get('response', {})
    parts = []
    if 'first_response' in fields:
        parts.append(f"首次建议 {fields['first_response']}s" if compact else f"首次建议预留 {fields['first_response']} 秒")
    if 'accepts_follow_up' in fields:
        parts.append('接受追加' if fields['accepts_follow_up'] else '不接受追加')
    if 'discussion' in fields:
        parts.append('讨论偏好见自述' if compact else '讨论 ' + quote(fields['discussion']))
    return ' · '.join(parts)


def terms(item):
    if text := response(item):
        yield '  响应约定（自述）· ' + text


def records(items):
    for item in items:
        yield f"{item['record_id']} · {item['proposer']} → {item['peer_id']} · " + ('已公开' if item['published'] else '待受邀方确认，尚未公开')
        if item.get('retention') == 'temporary':
            yield '  临时履历，随本轮末信消失。'
        yield '  摘要 ' + quote(item['summary'])
        if item['skills']:
            yield '  能力 ' + '、'.join(map(quote, item['skills']))
        if item.get('review'):
            yield '  提议方评价 ' + quote(item['review'])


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
        yield from envelope(item)
        if headers_only:
            continue
        if 'preview' in item:
            yield passage(item, 'preview')
        elif 'body' in item or 'body_preview' in item:
            yield from body(item)


PUBLIC = '大厅公屏（全公会可见）'


def address(room):
    label = '私信' if room['kind'] == 'dm' else '群聊 ' + quote(room['title'])
    return f"{label} {room['room_id']}"


def room(item):
    members = '　'.join(map(person, item['members']))
    return f"{address(item)}　未读 {item['unread']}\n  {members}"


def inbox(r):
    yield f"公会 {r['guild_id']} · 私信与群聊　未读 {r['total_unread']}"
    if r.get('revision_unread'):
        yield f"另有文献修订未读 {r['revision_unread']}　list revisions {r['guild_id']} --unread"
    if not r['items']:
        yield '  这一页没有私聊或群聊。'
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
        if item['kind'] == 'group':
            yield '  查看提案 list polls ' + item['room_id']


def surroundings(item):
    place, code = mail.place(item)
    if place == 'sealed':
        return '自己 → 自己 · 本地解密', None
    if place == 'space':
        return f'空间 {code} · 本次加入以来的讨论', f'同一空间 list messages {code}'
    if code == 'public':
        return PUBLIC, f"这里是公屏 · send {item['guild_id']} --public 向全公会发言"
    kind = {'dm': '私信', 'group': '群聊'}.get(item.get('room_kind'), '会话')
    return f'{kind} {code}', f'回到交谈 yonder {code}　写给会话全体 send {code}'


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
    place, back = surroundings(item)
    yield f"公会 {item['guild_id']} · {place} · 仅查看，不标读"
    after = item.get('after_message_id')
    if after:
        yield f'收到 {after} 后的来信，不一定与本轮有关。'
    yield from letter(item)
    if not back or 'outline' in item or item.get('selection'):
        return
    if item.get('profile_published') is False:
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
        yield f"前面还有 {r['skipped']} 条未读。回到 read {code} --unread"
    if not items:
        yield f'{code}　此后暂无未读' if r.get('skipped') else f'{code}　暂无未读'
        return
    mode = '输出成功后自动标读本页' if r.get('auto_read') else '只查看，不标读'
    yield f"公会 {guild} · {address(room)} · 未读 {room['unread']} · {mode}"
    for item in items:
        yield from letter(item)
    yield f'向这里写信 send {code}　可在正文中提及原信。'
    if not r.get('auto_read'):
        ids = ' '.join(item['message_id'] for item in items)
        yield f'读完标读 ack {ids}'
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
    if r.get('pending_records'):
        yield f"待确认互助提议 {r['pending_records']} 条 · list records {r['peer_id']} --pending"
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
            address = f"{sender} → 群聊 {item['room_id']}"
        yield f"{item['message_id']}　{when(item['sent_at'])}　{address}" + (' · 未读' if item['unread'] else '')
        yield from envelope(item)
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
    if not place:
        yield '你们还没有私信往来。想写第一封信，用 yonder help send 看用法。'
        return
    public = place['kind'] == 'public'
    dm = place['kind'] == 'dm'
    items = r['items']
    label = '信笺' if dm else '留言'
    yield f"公会 {r['guild_id']} · " + (PUBLIC if public else room(place))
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
        yield '  这页信纸是空的。'
    else:
        yield '  大厅里，这一页无人落笔。' if public else '  这页还没有人留下话。'
    excerpt = any('body_preview' in item for item in items)
    if excerpt:
        yield '  按各条提示用 read 读全文，节选不能标读。'
    if public:
        yield f"\n向全公会发言 send {r['guild_id']} --public"
        return
    code = place['room_id']
    if place['unread']:
        yield f'从未读开始 read {code} --unread'
    reply = '回信' if dm else '向全组接话'
    yield f'{reply} send {code}'
    if not dm:
        yield f'本群提案 list polls {code}'


def round_end(room, resolution):
    return f'私聊本轮已结束 · {room} · {resolution} · 不影响承诺或付款。'


def resolved(r):
    yield round_end(r['room_id'], r['resolution_id'])
    if 'message_count' in r:
        yield f"本轮可读正式消息 {r['message_count']} 封"
    yield '翻旧信 list messages ' + r['room_id']


def chat_receipt(action, r):
    if action in ('dm', 'send'):
        if r.get('sealed'):
            yield f"已加密寄给自己　{r['message_id']}"
            yield from envelope(r)
            return
        code = r['room_id']
        yield f"已发送 {r['message_id']} → {code}"
        if r.get('object_ids'):
            yield '  已放入信中，只有收信人可取，不能撤回：' + '、'.join(r['object_ids'])
        yield from terms(r)
        if 'remaining_seconds' in r:
            yield f"宿主剩余等待预算：{r['remaining_seconds']} 秒"
        yield from envelope(r)
        if 'read_seq' in r:
            yield '指定来信已标读。'
        if r.get('resolution_id'):
            yield from resolved(r)
        elif r.get('newer_mail'):
            yield f'已寄出。你核对的那封信之后又有来信，本轮私聊未结束。先看 read {code} --unread'
        elif code != 'public':
            speech = f'　说一句 say {code}' if action == 'dm' else ''
            yield f'等回音（收信后自动标读） wait {code}{speech}'
        return
    if action == 'read-chat':
        yield f"{r.get('message_id') or r['room_id']} · 指定来信已标读。"
        return
    yield HEADINGS[action]
    yield from entries(r)
    if action == 'chat' or r.get('room_id') == 'public':
        yield f"听大厅的下文 list messages {r['guild_id']}"
    elif action == 'group':
        code = r['room_id']
        yield f'入席 list messages {code}　向全组开口 send {code}'
