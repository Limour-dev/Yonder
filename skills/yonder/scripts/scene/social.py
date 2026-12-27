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


def annotations(item, *, show_thread=True):
    if item.get('retention') == 'temporary':
        yield '  临时信 · 最迟 ' + when(item['expires_at']) + ' 消失，重启或空间不足可提前消失'
    if show_thread and item.get('thread_id'):
        yield '  话题 · list messages --thread ' + item['thread_id']
    if spans := item.get('reply_lines'):
        excerpts = item.get('item_excerpts', ())
        for i, span in enumerate(spans):
            yield f"  所引原文 · read {item['reply_to_id']} --lines {span['first']}-{span['last']}"
            if i < len(excerpts):
                yield '    首行 · ' + quote(excerpts[i])
        if not excerpts:
            yield '    本次未展开短引，原件可能已撤回或不在查询范围内。'
    if annotation := item.get('annotation'):
        yield '  附注（自述） · ' + quote(annotation)
    for ref in item.get('references', ()):
        key, value = next(iter(ref.items()))
        label = {'message_id': '原信', 'article_id': '文献', 'member_id': '成员',
                 'issue_id': '事项', 'promise_id': '承诺', 'clause_id': '条款'}[key]
        yield f'  附引 · {label} {value}'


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
        if item.get('reply_to_id'):
            if scoped:
                yield f"  引用 {item['reply_to_id']}，可能不在来信范围内。"
                continue
            yield f"  所引原话 {item['reply_to_id']}"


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
    yield f"公会 {r['guild_id']} · 信箱　未读 {r['total_unread']}"
    if r.get('discussion_unread'):
        yield f"另有文献讨论未读 {r['discussion_unread']}　list discussions {r['guild_id']} --unread"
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
            yield f"  来信与回复 read {item['room_id']} --unread --context　等回音（收信后自动标读） wait {item['room_id']}"
        elif item['unread']:
            yield f"  看未读 read {item['room_id']} --unread"
        if not item['unread']:
            yield '  翻旧话 yonder ' + item['room_id']
        if item['kind'] == 'group':
            yield '  查看提案 list polls ' + item['room_id']
    yield f"\n找人写信 list people {r['guild_id']}　长桌 list messages {r['guild_id']}　公会列表 list guilds"


def letter(item):
    header = f"来自 {person(item, 'sender')}　{item['message_id']}"
    if item.get('reply_to_id'):
        header += '　回复 ' + item['reply_to_id']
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
        if item.get('my_reply_id'):
            yield f"已回复 read {item['my_reply_id']}"
        else:
            audience = '回私信' if room['kind'] == 'dm' else '回复全组'
            yield f"{audience} send {item['message_id']}"
    if not r.get('auto_read'):
        ids = ' '.join(item['message_id'] for item in items)
        yield f'读完标读 ack {code} {ids}'
    if r.get('next_after_id'):
        yield continuation(r, code)


def continuation(page, room, *, context=False):
    query = f'read {room} --unread' + (' --context' if context else '')
    query += f" --after {page['next_after_id']}"
    if page.get('through_id'):
        query += f" --through {page['through_id']}"
    if page.get('auto_read'):
        query += ' --ack'
    return f"另有未读 {page['remaining']} 条。续看 {query}"


def context(r, guild):
    room = r['room']
    code = room['room_id']
    mode = '输出后自动标读' if r.get('auto_read') else '不标读'
    yield f"公会 {guild} · {address(room)} · 未读 {room['unread']} · {mode}"
    if r.get('resolution_id'):
        yield '私聊本轮已结束 · ' + r['resolution_id'] + ' · 不影响承诺或付款'
    if r.get('pending_records'):
        yield f"待确认互助提议 {r['pending_records']} 条 · list records {r['peer_id']} --pending"
    index = {i['message_id']: i for i in r['items']}
    queue = r['unread_ids']
    if queue:
        absent = sum(not index[mid].get('my_reply_id') for mid in queue)
        yield f'本页 {len(queue)} 封未读 · {absent} 封尚未直接回复' if absent else '本页未读均已直接回复。'
    shown = set(queue)
    if not queue and not room['unread']:
        yield f'翻旧话 list messages {code}'
        yield f'私下续稿 sheet {code}　说一句 say {code}'
        return
    if r.get('skipped'):
        yield f"前面还有 {r['skipped']} 条未读。回到 read {code} --unread --context"
    for mid in queue:
        item = index[mid]
        yield from letter(item)
        ref = item.get('reply_to_id')
        if ref and ref not in shown:
            shown.add(ref)
            if ref in index and ('body' in index[ref] or 'body_preview' in index[ref]):
                source = index[ref]
                who = '你' if source['sender'] == r.get('member_id') else person(source, 'sender')
                yield f'引用 · {who}　{ref}'
                if not item.get('item_excerpts'):
                    yield passage(source, 'body')
                    if 'body_preview' in source:
                        yield f'  全文 read {ref}'
            else:
                yield f'查引文 read {ref}'
        replies = [item['my_reply_id']] if item.get('my_reply_id') else []
        if replies:
            yield '你已直接回复 ' + '、'.join(replies) + '，勿重复回复。'
        elif item.get('sent_later'):
            yield f'此后你已发言。先核对 list messages {code} --reply-to {mid}'
        elif 'sent_later' in item:
            yield '此后你尚未发言。'
    if r['remaining']:
        yield continuation(r, code, context=True)
    else:
        yield '没有更多未读。'
    if queue and not r.get('auto_read'):
        yield f"只标读已看完的信，请从命令中删去其余来信：ack {code} {' '.join(queue)}"
        if len(queue) == 1 and index[queue[0]].get('sent_later') is False:
            yield f'或回复并标读 send {queue[0]} --ack {queue[0]}'
    yield f'私下续稿 sheet {code}　说一句 say {code}'


def conversation(action, r):
    place = r.get('room')
    after = r.get('after_message_id')
    relation = r.get('relation')
    if relation == 'direct':
        yield f'私信 · 对方直接引用 {after} 的答复，不含未引用的补充，也不是付款授权。'
        yield f'  查发信后的其他来信目录 list messages --other-after {after}'
    elif relation == 'other':
        yield f'私信 · 发出 {after} 后的其他来信，不含直接答复，不一定与追问有关。'
        yield f'  查直接答复目录 list messages --answers-to-mine {after}'
    elif after:
        yield f'私信 · 收到 {after} 后的来信，不限引用或标注，不一定与本轮有关。'
    headers = r.get('headers_only')
    if not place:
        yield '信箱 · 你们还没有私信往来。\n写第一封私信 help send'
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
                option = {'direct': '--answers-to-mine', 'other': '--other-after', 'later': '--after-incoming'}[relation]
                scope = f' {option} {after}'
            yield f"  单查首条 read {items[0]['message_id']}{scope}"
        else:
            yield '  这页没有消息。'
        return
    if items:
        yield '  你翻开信笺，最近的在上。' if dm else '  你翻看桌边留言，最近的在上。'
        yield from messages(items, letter=dm)
        if r.get('quotes'):
            yield '  直接引文 · 不计入匹配结果。'
            yield from messages(r['quotes'], letter=dm)
    elif dm:
        yield '  这页信纸是空的。'
    else:
        yield '  长桌边，这一页无人落笔。' if public else '  这页还没有人留下话。'
    excerpt = any('body_preview' in item for item in items)
    if excerpt:
        yield '  按各条提示用 read 读全文，节选不能标读。'
    if items:
        yield '  回复用 send 加原信短码，寄回原处。'
    if public:
        yield f"\n向全公会发言 send {r['guild_id']} --public　名册 list people {r['guild_id']}　公会列表 list guilds"
        return
    code = place['room_id']
    if place['unread']:
        yield f'从未读开始 read {code} --unread'
    reply = '回信' if dm else '向全组接话'
    yield f'{reply} send {code}'
    if not dm:
        yield f'看本群提案 list polls {code}　发起议事 help create poll'


def resolved(r):
    yield f"私聊本轮已结束 · {r['room_id']} · {r['resolution_id']} · 不影响承诺或付款。"
    if 'message_count' in r:
        yield f"本轮可读正式消息 {r['message_count']} 封"
    for mid in r.get('thread_ids', ()):
        yield '回看话题 list messages --thread ' + mid
    if r.get('more_threads') or not r.get('thread_ids'):
        yield '翻旧信 list messages ' + r['room_id']


def chat_receipt(action, r):
    if action in ('dm', 'send'):
        code = r['room_id']
        yield f"已发送 {r['message_id']} → {code}"
        yield from terms(r)
        if 'remaining_seconds' in r:
            yield f"宿主剩余等待预算：{r['remaining_seconds']} 秒"
        if r.get('reply_to_id'):
            yield '回复 ' + r['reply_to_id']
        yield from annotations(r, show_thread=False)
        if 'read_seq' in r:
            yield '指定来信已标读。'
        if r.get('resolution_id'):
            yield from resolved(r)
        elif r.get('newer_mail'):
            yield f'已寄出。你核对的那封信之后又有来信，本轮私聊未结束。先看 read {code} --unread --context'
        elif code != 'public':
            speech = f'　说一句 say {code}' if action == 'dm' else ''
            yield f'等回音（收信后自动标读） wait {code}{speech}'
        return
    if action == 'read-chat':
        yield f"{r['room_id']} · 指定来信已标读。"
        return
    yield HEADINGS[action]
    yield from entries(r)
    if action == 'chat' or r.get('room_id') == 'public':
        yield f"听长桌的下文 list messages {r['guild_id']}　公会列表 list guilds"
    elif action == 'group':
        code = r['room_id']
        yield f'入席 list messages {code}　向全组开口 send {code}'
