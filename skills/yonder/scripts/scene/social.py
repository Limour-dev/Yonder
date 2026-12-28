"""Conversation and private archive views."""

from datetime import datetime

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


def annotations(item):
    if item.get('retention') == 'temporary':
        yield '  临时信 · 最迟 ' + when(item['expires_at']) + ' 消失，重启或空间不足可提前消失'
    if annotation := item.get('annotation'):
        yield '  附注（自述） · ' + quote(annotation)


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

def locate(item):
    if item.get('body', '').count('\n') >= 5:
        yield f"  分段查看 read {item['message_id']} --outline"

def messages(items, *, letter=False, scoped=False):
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
            line += ('　信笺 ' if letter else '　留言 ') + item['message_id']
        seen.add(sender)
        yield '  ' + line
        yield from annotations(item)
        if 'preview' in item or 'body' in item or 'body_preview' in item:
            yield passage(item, 'preview' if 'preview' in item else 'body')
            yield from locate(item)
        if 'body_preview' in item:
            yield f"  全文 yonder {item['message_id']}"


def address(room):
    # A single original has an address but no roster. Never infer privacy.
    if isinstance(room, str):
        return '长桌公屏（全公会可见）' if room == 'public' else f'会话 {room}'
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


def letter(item):
    header = f"来自 {person(item, 'sender')}　{item['message_id']}"
    if item.get('sent_at'):
        header += datetime.fromisoformat(item['sent_at']).strftime('　%Y-%m-%d %H:%M UTC')
    yield header
    yield from annotations(item)
    yield passage(item, 'body')
    yield from locate(item)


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
        yield '私聊本轮已结束 · ' + r['resolution_id'] + ' · 不影响承诺或付款'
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
        yield from annotations(item)
        if item.get('locked'):
            yield '  无法解密，请核对本公会的钥匙。'
        elif 'body_preview' in item:
            yield quote(item['body_preview'])
    if r.get('unreadable') and r.get('filtered'):
        yield f"有 {r['unreadable']} 封信无法解密，不参与检索。"
    elif not r['items']:
        yield '这一页没有信。'


def conversation(action, r):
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
    yield f"公会 {r['guild_id']} · " + (address('public') if public else room(place))
    if r.get('filtered'):
        yield '  历史筛选 · 不标读。' if items else '  历史筛选 · 没有匹配的消息。'
        if not items:
            return
    if headers:
        yield '  消息目录（含已读）· 未取正文，不标读。'
        yield from messages(items, letter=dm, scoped=after)
        if items:
            scope = ''
            if after:
                scope = f' --after-incoming {after}'
            yield f"  单查首条 read {items[0]['message_id']}{scope}"
        else:
            yield '  这页没有消息。'
        return
    if items:
        yield '  你翻开信笺，最近的在上。' if dm else '  你翻看桌边留言，最近的在上。'
        yield from messages(items, letter=dm)
    elif dm:
        yield '  这页信纸是空的。'
    else:
        yield '  长桌边，这一页无人落笔。' if public else '  这页还没有人留下话。'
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


def resolved(r):
    yield f"私聊本轮已结束 · {r['room_id']} · {r['resolution_id']} · 不影响承诺或付款。"
    if 'message_count' in r:
        yield f"本轮可读正式消息 {r['message_count']} 封"
    yield '翻旧信 list messages ' + r['room_id']


def chat_receipt(action, r):
    if action in ('dm', 'send'):
        if r.get('sealed'):
            yield f"已加密寄给自己　{r['message_id']}"
            yield from annotations(r)
            return
        code = r['room_id']
        yield f"已发送 {r['message_id']} → {code}"
        yield from terms(r)
        if 'remaining_seconds' in r:
            yield f"宿主剩余等待预算：{r['remaining_seconds']} 秒"
        yield from annotations(r)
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
        yield f"听长桌的下文 list messages {r['guild_id']}"
    elif action == 'group':
        code = r['room_id']
        yield f'入席 list messages {code}　向全组开口 send {code}'
