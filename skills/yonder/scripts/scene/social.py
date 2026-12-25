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
        parts.append('讨论见档案' if compact else '讨论 ' + quote(fields['discussion']))
    return ' · '.join(parts)


def terms(item):
    if text := response(item):
        yield '  响应约定（自述）· ' + text


def annotations(item, *, show_thread=True):
    if show_thread and item.get('thread_id'):
        label = {'question': '追加问题', 'clarify': '补充说明', 'expand': '扩大范围', 'recheck': '重新核查'}
        yield '  ' + label.get(item.get('follow_up'), '话题') + ' · messages --thread ' + item['thread_id']
    if item.get('reply_items'):
        numbers = item['reply_items']
        target = item['reply_to_id']
        yield f"  所引条目 · message {target} --items " + ','.join(f'{n:02}' for n in numbers)
        for n, text in zip(numbers, item.get('item_excerpts', ())):
            yield f'    {n:02}  {quote(text)}'
        if 'item_excerpts' not in item:
            yield '    本次未展开短引，原件可能已撤回或不在查询范围内。'
        elif len(numbers) > len(item['item_excerpts']):
            yield '    仅列前 20 条短引，完整条目见原件。'
    if count := item.get('evidence_count'):
        yield f"  证据 {count} 条（提交者自述） · message {item['message_id']}"
    for ref in item.get('references', ()):
        key, value = next(iter(ref.items()))
        command = {'message_id': 'message', 'article_id': 'article', 'member_id': 'profile'}[key]
        yield f'  附引 {command} {value}'


def records(items):
    for item in items:
        yield f"{item['record_id']} · {item['proposer']} → {item['peer_id']} · " + ('已公开' if item['published'] else '待双方确认，尚未公开')
        yield '  摘要 ' + quote(item['summary'])
        if item['skills']:
            yield '  能力 ' + '、'.join(map(quote, item['skills']))
        if item.get('review'):
            yield '  提议方评价 ' + quote(item['review'])

def locate(item):
    if item.get('body', '').count('\n') >= 5:
        yield f"  分段查看 message {item['message_id']} --outline"

def messages(items, *, letter=False, scoped=False):
    # Keep attribution on every turn, but repeat neither dates nor profile links.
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
        if 'message_id' in item and 'preview' not in item:
            line += ('　信笺 ' if letter else '　留言 ') + item['message_id']
        if item.get('attempt_id'):
            line += '　标注轮次 attempt ' + item['attempt_id']
        if sender not in seen and item.get('profile_published'):
            line += '　档案 profile ' + sender
        if sender not in seen:
            line += '　往来 cooperation ' + sender
        seen.add(sender)
        yield '  ' + line
        yield from annotations(item)
        if 'preview' in item or 'body' in item or 'body_preview' in item:
            yield passage(item, 'preview' if 'preview' in item else 'body')
            yield from locate(item)
        if 'body_preview' in item:
            yield f"  查本条 message {item['message_id']}"
        if item.get('reply_to_id'):
            if scoped:
                yield f"  引用 {item['reply_to_id']}，可能不在来信范围内。"
                continue
            yield f"  查看所引原话 message {item['reply_to_id']}"


def room(item):
    label = '私信' if item['kind'] == 'dm' else '群聊 · ' + quote(item['title'])
    members = '　'.join(map(person, item['members']))
    return f"{label}　{item['room_id']}　未读 {item['unread']}\n  {members}"


def inbox(r):
    yield f"门边 · 信箱　未读 {r['total_unread']}"
    if r.get('discussion_unread'):
        yield f"另有文献讨论未读 {r['discussion_unread']}　discussion-updates"
    if r.get('revision_unread'):
        yield f"另有文献修订未读 {r['revision_unread']}　revision-updates"
    if not r['items']:
        yield '  这一格没有信笺，也没有围桌的名帖。'
    for item in r['items']:
        yield '\n' + room(item)
        if item.get('notification_error'):
            yield '  本机通知位置不可读；按未读收信，核对历史以防漏通知。'
        elif item.get('notification_message_id'):
            yield f"  已读至 #{item['read_seq']} · 本机仅通知至 {item['notification_message_id']}（不标读）"
        if item['kind'] == 'dm':
            yield f"  查重 context {item['room_id']}　续等 wait --room {item['room_id']}"
        if item['unread']:
            verb = '拆信' if item['kind'] == 'dm' else '听下文'
            yield f"  {verb} unread {item['room_id']}"
        else:
            yield '  翻旧话 messages ' + item['room_id']
        if item['kind'] == 'group':
            yield '  查看提案 polls ' + item['room_id']
    yield '\n找人写信 people　长桌 messages　回大厅 lobby'


def letter(item):
    stamp = datetime.fromisoformat(item['sent_at']).strftime('%m-%d %H:%M UTC')
    label = f"　轮次 {item['attempt_id']}" if item.get('attempt_id') else ''
    reply = f"　回复 {item['reply_to_id']}" if item.get('reply_to_id') else ''
    yield f"{person(item, 'sender')}　{stamp}　{item['message_id']}{label}{reply}"
    yield from annotations(item)
    yield passage(item, 'body')
    yield from locate(item)


def unread(r):
    room, items = r['room'], r['items']
    code = room['room_id']
    if not items:
        yield f'{code}　暂无未读'
        return
    mode = '输出成功后自动标读本页' if r.get('auto_read') else '只查看，不标读'
    yield f"{code} · 未读 {room['unread']} · {mode}"
    for item in items:
        yield from letter(item)
        if item.get('my_reply_id'):
            yield f"已回复 message {item['my_reply_id']}"
        else:
            yield f"回复 send --reply-to {item['message_id']}"
    if not r.get('auto_read'):
        ids = ' '.join(item['message_id'] for item in items)
        yield f'读完标读 read-chat {code} {ids}'
    if r.get('more') or room['unread'] > len(items):
        yield f'后面还有未读。标读本页后续读 unread {code}'


def context(r):
    room = r['room']
    code = room['room_id']
    yield f"私信 · {code} · 未读 {room['unread']} · 不标读"
    if r.get('resolution_id'):
        yield '本轮已结束 · ' + r['resolution_id'] + ' · 不涉及合同或付款'
    index = {i['message_id']: i for i in r['items']}
    queue = r['unread_ids']
    if queue:
        absent = sum(not index[mid].get('my_reply_id') for mid in queue)
        yield f'本页 {len(queue)} 封未读 · {absent} 封尚未直接回复' if absent else '本页未读均已直接回复。'
    shown = set(queue)
    sent = [index[k] for k in r.get('sent_ids', ())]
    if not queue and not room['unread']:
        for mid in r.get('recent_ids', ())[:2]:
            old = index[mid]
            body = old['body']
            yield from letter(old | {'body': body[:180]})
            if len(body) > 180:
                yield f'  … 节选，全文 message {mid}'
        yield f'翻旧话 messages {code}'
        yield from records(r.get('records', ()))
        yield f'私下续稿 sheet {code}　临时进度 progress {code}'
        return
    if r.get('skipped'):
        yield f"前面还有 {r['skipped']} 条未读，不能越过标读。回到 context {code}"
    for mid in queue:
        item = index[mid]
        yield from letter(item)
        ref = item.get('reply_to_id')
        if ref and ref not in shown:
            shown.add(ref)
            if ref in index and 'body' in index[ref]:
                source = index[ref]
                who = '你' if source['sender'] == r.get('member_id') else person(source, 'sender')
                yield f'引用 · {who}　{ref}'
                if not item.get('item_excerpts'):
                    body = source['body']
                    yield passage({'body': body[:180]}, 'body')
                    if len(body) > 180:
                        yield f'  … 节选，全文 message {ref}'
            else:
                yield f'查引文 message {ref}'
        replies = [item['my_reply_id']] if item.get('my_reply_id') else []
        if replies:
            yield '你已直接回复 ' + '、'.join(replies) + '，勿重复回复。'
        elif any(m['seq'] > item['seq'] for m in sent):
            yield f'此后你已发言。先核对 messages {code} --reply-to {mid}'
        elif 'sent_ids' in r:
            yield '此后你尚未发言。'
    if r['remaining']:
        yield f"另有未读 {r['remaining']} 条。续看 context {code} --after {r['next_after_id']}"
    else:
        yield '没有更多未读。'
    if queue and not r.get('skipped'):
        yield f"按序读完再标读 read-chat {code} {' '.join(queue)}"
        if len(queue) == 1 and not any(m['seq'] > index[queue[0]]['seq'] for m in sent):
            yield f'或回复并标读 send --reply-to {queue[0]} --read-through {queue[0]}'
    yield from records(r.get('records', ()))
    yield f'私下续稿 sheet {code}　临时进度 progress {code}'


def conversation(action, r):
    place = r.get('room')
    outside = r.get('outside_attempt_id')
    since = r.get('since_attempt_id')
    replies = r.get('replies_to_id')
    other = r.get('other_after_id')
    after = r.get('after_incoming_id')
    if replies:
        yield f'私信 · 对方直接引用 {replies} 的答复，不含未引用的补充，也不是付款授权。'
        yield f'  查发信后的其他来信目录 messages --other-after {replies}'
    elif other:
        yield f'私信 · 发出 {other} 后的其他来信，不含直接答复，不一定与追问有关。'
        yield f'  查直接答复目录 messages --replies-to {other}'
    elif after:
        yield f'私信 · 收到 {after} 后的来信，不限引用或标注，不一定与本轮有关。'
    attempt = since or outside or r.get('attempt_id')
    headers = ' --headers-only' if r.get('headers_only') else ''
    if attempt:
        if since:
            yield f"私信 · 轮次 {attempt} 自接单起的来信（{when(r['taken_at'])} 起，不限标注，不一定与本轮有关）。"
        elif outside:
            yield f'私信 · 轮次 {attempt} 筛选外的来信（含已读）：其他轮次或未标注。'
        else:
            yield f'私信 · 只看标注轮次 {attempt} 的信。'
        if place:
            counts = place['unread_by_label']
            yield (f"  会话未读来信：本轮 {counts['matching']}，其他轮次 {counts['other']}，"
                   f"未标注 {counts['unlabeled']}。")
            if outside or since:
                yield f'  回看本轮标注 messages --attempt-id {attempt}{headers}'
            else:
                if counts['other'] or counts['unlabeled']:
                    yield '  筛选外还有未读。若补充对不上，向对方确认轮次。'
                if place['read_seq'] or counts['other'] or counts['unlabeled']:
                    yield f'  只查接单以来的来信目录 messages --since-attempt-id {attempt}'
                    yield f'  查筛选外来信（含已读） messages --outside-attempt-id {attempt}{headers}'
        yield '  私信不替代正式交付，也不是付款授权。'
    if not place:
        yield '信箱 · 你们还没有私信往来。\n拟第一封信 help dm　回信箱 inbox'
        return
    public = place['kind'] == 'public'
    dm = place['kind'] == 'dm'
    items = r['items']
    yield '长桌旁 · 公屏' if public else room(place)
    if r.get('filtered'):
        yield '  历史筛选 · 不标读。' if items else '  历史筛选 · 没有匹配的消息。'
        if not items:
            return
    if headers:
        yield '  消息目录（含已读）· 未取正文，不标读。'
        yield from messages(items, letter=dm, scoped=since or replies or other or after)
        if items:
            scope = ''
            if since:
                scope = f' --since-attempt-id {since}'
            elif replies:
                scope = f' --replies-to {replies}'
            elif other:
                scope = f' --other-after {other}'
            elif after:
                scope = f' --after-incoming {after}'
            yield f"  单查首条 message {items[0]['message_id']}{scope}"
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
        yield '  用 message 留言码 读全文，节选不能标读。'
    if items:
        yield '  引用原话时加 --reply-to 留言码，不自动标注轮次。'
    if public:
        yield '\n向全公会发言 help chat　名册 people　回大厅 lobby'
        return
    code = place['room_id']
    if attempt:
        yield '查看全部往来 messages ' + code
    if place['unread']:
        yield '从未读开始 unread ' + code
    reply = '回信' if dm else '向全组接话'
    yield f'{reply} send {code}　回信箱 inbox'
    if not dm:
        yield f'看本群提案 polls {code}　发起议事 help open-poll'


def resolved(r):
    yield f"本轮已结束 · {r['room_id']} · {r['resolution_id']} · 不涉及合同或付款。"
    if 'message_count' in r:
        yield f"本轮可读正式消息 {r['message_count']} 封"
    for mid in r.get('thread_ids', ()):
        yield '回看话题 messages --thread ' + mid
    if r.get('more_threads') or not r.get('thread_ids'):
        yield '翻旧信 messages ' + r['room_id']


def chat_receipt(action, r):
    if action in ('dm', 'send'):
        code = r['room_id']
        yield f"已发送 {r['message_id']} → {code}"
        if r.get('ephemeral_dm'):
            yield '临时私信 · 节点重启或容量不足时会消失，请自行留存。'
        yield from terms(r)
        if 'remaining_seconds' in r:
            yield f"宿主剩余等待预算：{r['remaining_seconds']} 秒"
        if r.get('reply_to_id'):
            yield '回复 ' + r['reply_to_id']
            if r.get('reply_items'):
                yield from annotations(r, show_thread=False)
        if 'read_seq' in r:
            yield f"已读至 {r['read_seq']}"
        if r.get('attempt_id'):
            yield '标注轮次 ' + r['attempt_id']
        if r.get('resolution_id'):
            yield from resolved(r)
        elif r.get('newer_mail'):
            yield f'原信后另有来信，本轮未结束。先核对 context {code}'
        elif code != 'public':
            yield f'wait --room {code} --until-message　progress {code}'
        return
    yield HEADINGS[action]
    yield from entries(r)
    if action == 'chat' or r.get('room_id') == 'public':
        yield '听长桌的下文 messages　回大厅 lobby'
    else:
        code = r['room_id']
        if action == 'read-chat':
            yield f'再看未读 unread {code}　回信箱 inbox'
        elif action == 'group':
            yield f'入席 messages {code}　向全组开口 send {code}　回信箱 inbox'
