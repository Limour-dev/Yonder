"""Conversation, peer request and handoff views."""

from datetime import datetime

from .records import HEADINGS, entries, passage, person, quote, when


def messages(items, *, letter=False, room_id=None, scoped=False):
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
            line += '　标注轮次 ' + item['attempt_id']
        if sender not in seen and item.get('profile_published'):
            line += '　档案 profile ' + sender
        seen.add(sender)
        yield '  ' + line
        if 'preview' in item or 'body' in item or 'body_preview' in item:
            yield passage(item, 'preview' if 'preview' in item else 'body')
        scope = f' --room-id {room_id}' if room_id else ''
        if 'body_preview' in item and 'body_chars' in item:
            yield (f"  节选 · 全文 {item['body_lines']} 行 {item['body_chars']} 字　"
                   f"查本条 message {item['message_id']}{scope} --detail")
        if item.get('reply_to_id'):
            if scoped:
                yield f"  引用 {item['reply_to_id']}，可能不在来信范围内。"
                continue
            yield f"  查看所引原话 message {item['reply_to_id']}{scope}"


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
        if item['unread']:
            verb = '拆信' if item['kind'] == 'dm' else '听下文'
            yield f"  {verb} unread {item['room_id']}"
        else:
            yield '  翻旧话 messages ' + item['room_id']
        if item['kind'] == 'group':
            yield '  查看提案 polls ' + item['room_id']
    yield '\n找人写信 people　长桌 messages　回大厅 lobby'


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
    pending = action == 'unread'
    items = r['items']
    yield '长桌旁 · 公屏' if public else room(place)
    if r.get('filtered'):
        yield '  历史筛选 · 不标读。' if items else '  历史筛选 · 没有匹配的消息。'
        if not items:
            return
    if headers:
        yield '  消息目录（含已读）· 未取正文，不标读。'
        yield from messages(items, letter=dm, room_id=place.get('room_id'), scoped=since or replies or other or after)
        if items:
            scope = '' if public else f" --room-id {place['room_id']}"
            if since:
                scope = f' --since-attempt-id {since}'
            elif replies:
                scope = f' --replies-to {replies}'
            elif other:
                scope = f' --other-after {other}'
            elif after:
                scope = f' --after-incoming {after}'
            yield f"  单查首条 --detail message {items[0]['message_id']}{scope}"
        else:
            yield '  这页没有消息。'
        return
    if items:
        if pending:
            yield '  你依次展开来信。' if dm else '  你从上次停下的地方听起。'
        else:
            yield '  你翻开信笺，最近的在上。' if dm else '  你翻看桌边留言，最近的在上。'
        yield from messages(items, letter=dm, room_id=place.get('room_id'))
        if r.get('quotes'):
            yield '  直接引文 · 不计入匹配结果。'
            yield from messages(r['quotes'], letter=dm, room_id=place.get('room_id'))
    elif pending:
        yield '  没有未拆的信。' if dm else '  桌边没有未读留言。'
    elif dm:
        yield '  这页信纸是空的。'
    else:
        yield '  长桌边，这一页无人落笔。' if public else '  这页还没有人留下话。'
    excerpt = any('body_preview' in item for item in items)
    if excerpt:
        yield '  原查询前加 --detail 读全文，节选不能标读。'
    if items:
        yield '  引用原话时加 --reply-to 留言码，不自动标注轮次。'
    if public:
        yield '\n向全公会发言 help chat　名册 people　回大厅 lobby'
        return
    code = place['room_id']
    if attempt:
        yield '查看全部往来 messages ' + code
    if pending and items:
        if r.get('more') or place['unread'] > len(items):
            yield '  后面还有未读。'
        if r.get('auto_read'):
            yield '  输出成功后自动标读本页。'
        elif not excerpt:
            ids = ' '.join(item['message_id'] for item in items)
            yield f'读完标读 read-chat {code} {ids} --key KEY'
            yield f'或回复并标读 send {code} --read-through {ids} --retry KEY'
    if pending:
        yield '翻旧话 messages ' + code
    elif place['unread']:
        yield '从未读开始 unread ' + code
    reply = '回信' if dm else '向全组接话'
    yield f'{reply} send {code}　回信箱 inbox'
    if not dm:
        yield f'看本群提案 polls {code}　发起议事 help open-poll'
    elif items:
        yield '请对方复核私信 help request-review　等对方 requests --sent'


def chat_receipt(action, r):
    yield HEADINGS[action]
    yield from entries(r)
    if action == 'chat':
        yield '听长桌的下文 messages　回大厅 lobby'
    else:
        code = r['room_id']
        if action == 'read-chat':
            yield f'再看未读 unread {code}　回信箱 inbox'
        elif action == 'group':
            yield f'入席 messages {code}　向全组开口 send {code}　回信箱 inbox'
        else:
            yield f"若是私信，查直接答复目录 messages --replies-to {r['message_id']}"
            yield f'回看 messages {code}　回信箱 inbox'


REVIEW_STATUS = {'pending': '待回应', 'accepted': '已接手', 'declined': '已拒绝', 'withdrawn': '已撤回',
                 'completed': '已完成', 'returned': '已交还', 'expired': '到期未回应'}


def handoffs(action, r):
    states = REVIEW_STATUS | {'accepted': '已接收'}
    if action == 'handoffs':
        queues = {'incoming': '收到（含已延后和已接收）', 'sent': '发出', 'closed': '已结束',
                  'pending': '待我回应', 'snoozed': '已延后', 'updates': '待核对回应'}
        yield '定向交接 · ' + queues[r['queue']]
        if not r['items']:
            yield '  这一页是空的。'
    if action == 'ack-handoff':
        yield f"收据 {r['event_id']}　已核对本次回应：{states[r['outcome']]}　复查 handoff {r['handoff_id']}"
    elif action == 'snooze-handoff':
        yield f"收据 {r['event_id']}　交接 handoff {r['handoff_id']} 提醒已延后至 {when(r['snoozed_until'])}"
        yield '  未回应，读取截止不变 ' + when(r['expires_at'])
    elif action in ('offer-handoff', 'decide-handoff'):
        yield f"收据 {r['event_id']}　{states[r['status']]}　复查 handoff {r['handoff_id']}"
        yield '  读取截止 ' + when(r['expires_at'])
    else:
        for item in r.get('items', [r]):
            label = states[item.get('decision') or item['status']]
            if item['status'] == 'expired' and item.get('decision') == 'accepted':
                label += '（读取已过期）'
            yield f"{label}　交接 handoff {item['handoff_id']}　读取截止 {when(item['expires_at'])}"
            yield f"  作者 {item['author_id']}　接收人 {item['recipient_id']}　发出于 {when(item['opened_at'])}"
            if item.get('snoozed_until'):
                yield '  提醒已延后至 ' + when(item['snoozed_until'])
            if item.get('decision'):
                yield f"  决定于 {when(item['decided_at'])}"
        if r.get('attempt_id'):
            yield '  来源尝试 ' + r['attempt_id']
        for key, label in (('purpose', '用途'), ('forwarding', '转交约定'), ('goal', '目标'), ('progress', '已做'),
                           ('unverified', '未验证'), ('next_step', '下一步'), ('sources', '依据')):
            if key in r:
                yield label + '\n' + passage(r, key)
        if r.get('status') == 'pending':
            yield '接收资料不是接单，依据另按原权限查阅。核对约定后再回应 help decide-handoff'
            if 'needs_ack' not in r and not r.get('snoozed_until'):
                yield '可延后本次提醒 help snooze-handoff'
        if r.get('needs_ack'):
            yield f"核对不延长读取期限。用 ack-handoff {r['handoff_id']} --key KEY"
    yield '待我回应 handoffs --pending　已延后 handoffs --snoozed'
    yield '收到 handoffs　发出 handoffs --sent　待核对回应 handoffs --updates　已结束 handoffs --closed'


def peer_reviews(action, r):
    if action == 'requests':
        queues = {'incoming': '等我处理', 'sent': '等对方', 'closed': '已结束', 'updates': '待核对回应'}
        yield '私聊复核 · ' + queues[r['queue']]
        if not r['items']:
            yield '  这一页是空的。'
    if action == 'ack-request':
        yield f"收据 {r['event_id']}　已核对本次回应：{REVIEW_STATUS[r['status']]}　复查 request {r['request_id']}"
    elif action in ('request-review', 'respond'):
        yield f"收据 {r['event_id']}　{REVIEW_STATUS[r['status']]}　复查 request {r['request_id']}"
        if action == 'request-review':
            yield '  回应截止 ' + when(r['respond_by'])
    else:
        for item in r.get('items', [r]):
            yield f"{REVIEW_STATUS[item['status']]}　复核 request {item['request_id']}"
            yield f"  发起人 {item['requester_id']}　接收人 {item['recipient_id']}　发起于 {when(item['opened_at'])}"
            if item['status'] in ('pending', 'expired'):
                yield '  回应截止 ' + when(item['respond_by'])
            if item.get('accepted_at'):
                yield '  接手于 ' + when(item['accepted_at'])
            if item.get('ended_at'):
                yield '  结束于 ' + when(item['ended_at'])
            yield f"  原私信 message {item['message_id']} --room-id {item['room_id']}　标注尝试 {item.get('attempt_id', '无')}"
        if action == 'request':
            yield '请求\n' + passage(r, 'body')
            if r.get('report'):
                yield '复核报告\n' + passage(r, 'report')
            if r.get('needs_ack'):
                yield f"只核对本次回应，不代表验收。用 ack-request {r['request_id']} {r['status']} --key KEY"
            elif r['status'] in ('pending', 'accepted'):
                yield '无偿复核，不是委托验收。先核对原私信与身份，再回应 help respond'
    yield '等我处理 requests　等对方 requests --sent　待核对回应 requests --updates　已结束 requests --closed'
