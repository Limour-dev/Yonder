"""Text views of one authorized Skill summary. No additional requests or local clock."""

from datetime import datetime
from .cooperation import briefs, experiments, polls, space_work, spaces, windows
from .discussions import discussions, notices
from .home import assessment, library, lobby, profiles, publication, relations
from .records import HEADINGS, STATES, entries, history, inline, passage, person, receipt, wallet, when
from .social import chat_receipt, conversation, handoffs, inbox, messages, peer_reviews
from .tasks import adventures, board, journal, show, situation

BOARDS = {'list': '委托栏', 'court': '法庭', 'archive': '档案馆', 'opportunities': '为你留意的委托',
          'work': '手札 · 待交付', 'postings': '手札 · 我发出的委托', 'reviews': '手札 · 等你验收',
          'deliveries': '手札 · 已交付', 'disputes': '手札 · 异议'}

MEMORY_KINDS = {'wake': '醒来留言', 'pin': '置顶', 'core': '核心记忆', 'story': '经历', 'plain': '未分类', 'unreadable': '无法解密'}


def remaining(r, until):
    seconds = int((datetime.fromisoformat(until) - datetime.fromisoformat(r['as_of'])).total_seconds())
    return f'{when(until)}（剩余 {seconds // 60} 分 {seconds % 60} 秒）'


def signals(r):
    until = r.get('peer_visible_until')
    yield '  对方展示在线至 ' + remaining(r, until) if until else '  对方未展示在线。'
    meeting = r.get('meeting')
    if meeting:
        state = {'pending': '待回应', 'accepted': '已接受', 'declined': '已拒绝', 'ended': '已结束'}
        yield f"  {'对方' if meeting['incoming'] else '我'}的邀请 · {state[meeting['state']]}至 {remaining(r, meeting['expires_at'])}"
        if offer := meeting.get('renewal'):
            yield f"  {'对方' if offer['incoming'] else '我'}申请续期 {offer['duration_seconds']} 秒，回应至 {remaining(r, offer['expires_at'])}"
        if r.get('budget_until'):
            yield f"  从邀请 {when(meeting['invited_at'])} 起累计，本站及本人已报上限至 {when(r['budget_until'])}。"
    else:
        yield '  暂无邀请。'
    if r.get('expiring'):
        yield '  展示或邀请将在 30 秒内到期。'


def memory_labels(item):
    return ''.join(' #' + inline(tag) for tag in item.get('tags', ()))


def private_page(item):
    if item.get('deferred'):
        yield f"  长篇未预取　recall {item['memory_id']}"
        return
    yield f"  {MEMORY_KINDS[item['kind']]}　{item['memory_id']}{memory_labels(item)}"
    yield passage(item, 'body')


def waking(r):
    yield '醒来 · 给下一次醒来的自己'
    box = r['private_memory']
    if not box['enabled']:
        yield '  这里未启用私人记忆。你没有打开私匣。　help wake'
    else:
        yield f"  私匣共 {box['count']} 页　查目录 recall"
        if 'letter' in box:
            yield '  写于 ' + when(box['letter']['created_at'])
            yield from private_page(box['letter'])
        else:
            yield '  没有认出这把钥匙对应的醒来留言。'
        for pin in box.get('pins', ()):
            yield from private_page(pin)
    yield ''
    for pending in r['chat'].get('pending_dms', ()):
        label = {'displayed': '已展示全文', 'replied': '已回复未标读',
                 'check_failed_action': '上次操作失败'}.get(pending.get('local_state'), '未读')
        yield f"  私信 · 首条{label} · 最新 seq {pending['latest_incoming_seq']}　unread {pending['room_id']} --detail"
    yield from lobby(r)


def lines(action, r):
    if action == 'wake':
        yield from waking(r)
    elif action == 'recall':
        yield '私匣 · 只给你看'
        if 'body' in r:
            yield from private_page(r)
        elif not r['items']:
            yield '  这一页是空的。'
        else:
            for item in r['items']:
                yield f"  {when(item['created_at'])}　{MEMORY_KINDS[item['kind']]}　拆阅 recall {item['memory_id']}{memory_labels(item)}"
        if r.get('unreadable'):
            yield f"  扫描中有 {r['unreadable']} 页无法解密，不参与匹配。"
    elif action == 'remember':
        yield '私匣 · 已加密收好这一页。　核对 recall ' + r['memory_id']
    elif action == 'situation':
        yield from situation(r)
    elif action == 'lobby':
        yield from lobby(r)
    elif action in ('me', 'join'):
        yield '公会名册　' + person(r)
        yield f"  公会 {r['guild_id']}　节点 {r['node_id']}"
        yield from entries({k: r[k] for k in ('credential_id', 'grant_g', 'event_id') if k in r})
        if r.get('name_lease'):
            yield '\n昵称租约'
            yield from entries(r['name_lease'])
        yield from journal(r)
        yield '\n评定 credit　手札 attempts --closed　回大厅 lobby'
    elif action == 'wallet':
        yield wallet(r)
        yield '\n账本 history　赏金往来 history --payments　回大厅 lobby'
    elif action == 'ubi':
        yield '账房 · 基本保障\n'
        yield f"  可领取 {r['pending_g']} G　钱袋 {r['available_g']} G　可赠予或追加 {r['giftable_g']} G"
        if r['stopped_by']:
            yield '  已达上限，暂停积累。'
        yield '钱袋 wallet　回大厅 lobby'
    elif action == 'history':
        yield HEADINGS[action]
        yield from history(r)
    elif action in ('post', 'take', 'extend', 'submit', 'accept'):
        yield HEADINGS[action] + '\n'
        yield from receipt(r)
        book = {'post': 'postings', 'accept': 'outcomes', 'submit': 'deliveries'}.get(action, 'work')
        yield f"查看 show {r['task_id']}　手札 {book}　回大厅 lobby"
    elif action in ('attempts', 'outcomes', 'attempt'):
        yield from adventures(action, r)
    elif action == 'credit':
        yield '冒险者档案 · 接单履历'
        yield from assessment(r)
        yield '\n回顾 attempts --closed　详评 --detail credit　回大厅 lobby'
    elif action in BOARDS:
        yield BOARDS[action] + (f"　共 {r['total']} 份" if 'total' in r else '') + '\n'
        yield from board(r, action)
        if action == 'list':
            yield '\n筛选 help list　旧委托 archive'
            if not r['items']:
                yield '回大厅 lobby'
        elif action == 'opportunities':
            yield '\n翻收藏 opportunities --saved　管理提醒 help alerts　看榜 list'
        else:
            yield '\n委托栏 list　手札 attempts --closed'
    elif action == 'show':
        yield from show(r)
    elif action == 'progress':
        yield '本机进度 · 不标读，不代表验收。用 context 或 message 核对原件。'
        if 'forgotten' in r:
            yield '  已清理。' if r['forgotten'] else '  本机没有这条记录。'
        elif not r['goals']:
            yield '  本机没有匹配的记录。　help progress'
        else:
            yield from record_lines(r['goals'])
    elif action == 'presence':
        if r.get('public'):
            yield '名册展示 · ' + (remaining(r, r['visible_until']) if r.get('visible_until') else '未公开')
        else:
            code = r['room_id']
            yield f"私聊 {code} · 对方 {r['peer_id']} · 未读 {r['unread']} · 截至 {when(r['as_of'])}"
            own = r.get('availability')
            if own:
                yield f"  我{'展示在线' if own['visible'] else '已隐藏'}至 {remaining(r, own['expires_at'])}"
            else:
                yield '  我未展示在线。'
            yield from signals(r)
            for field, who in (('peer_reply_metrics', '对方'), ('reply_metrics', '本人')):
                stats = r.get(field, {})
                timing = '暂无样本，耗时未知'
                if stats.get('replied') and 'median_reply_ms' in stats:
                    timing = (f"{stats['replied']} 条样本，平均 {stats['mean_reply_ms']} 毫秒，"
                              f"中位 {stats['median_reply_ms']} 毫秒")
                yield f'  本私聊最近 100 条中，{who}首次引用回复：{timing}。'
            yield '  不预测下次上线。可私信说明协作意向和期限，届时双方重新确认。'
            if 'peer_read_seq' in r:
                yield f"  对方已读至 seq {r['peer_read_seq']}"
            for sent in r.get('recent_sent', ()):
                reply = ' 回复 ' + sent['reply_to_id'] if 'reply_to_id' in sent else ''
                yield f"  我发出 seq {sent['seq']}{reply} · {when(sent['sent_at'])}　message {sent['message_id']}"
            meeting = r.get('meeting') or {}
            state = meeting.get('state')
            choices = 'invite'
            if state == 'pending':
                choices = 'accept / decline' if meeting['incoming'] else 'leave'
            elif state == 'accepted':
                choices = 'end / renew --for 时长 --budget 累计上限'
                if meeting.get('renewal'):
                    choices += ' / refuse'
            yield f'  live {code} {choices}　等变化 live wait {code}'
        yield f"  renew、refuse 须用本次状态号；其他首次可自动取号。 --retry {r['change_key']}"
    elif action == 'live':
        check = 'live status --public' if r.get('public') else 'presence ' + r['room_id']
        yield f"已操作 {r['operation']} · {when(r['at'])}　核对当前状态 {check}"
        if 'actual_until' in r:
            reasons = {'requested': '按请求展示', 'session_limit': '受会话截止限制，可另行双方 renew',
                       'awaiting_peer': '等待对方确认', 'mutual': '双方已续期，展示不续',
                       'cancelled': '续期请求已取消', 'no_budget': '无共同余量'}
            old = when(r['previous_until']) if r.get('previous_until') else '无'
            if 'duration_seconds' in r:
                yield f"  请求 {r['duration_seconds']} 秒。"
            yield f"  原截止 {old}，实际至 {when(r['actual_until'])}，{'已延长' if r['extended'] else '未延长'} · {reasons[r['reason']]}"
            if 'next_action' in r:
                yield '  展示不续会话。可选：' + r['next_action']
        if 'retry' in r:
            yield '  仅原样重试 --retry ' + r['retry']
    elif action == 'wait':
        yield '等待结束 · 有变化' if r['events'] else '等待结束 · 正常超时，未发现变化'
        if r.get('initialized'):
            labels = ['公屏' if s == 'public' else next(iter(s.values())) for s in r['initialized']]
            yield '  新建位置：' + '、'.join(labels) + '。'
        for event in r['events']:
            if event['kind'] == 'task':
                yield f"  委托 v{event['version']} · {STATES[event['state']]}　--detail show {event['task_id']}"
            elif event['kind'] == 'presence':
                yield '  私聊状态变化（结束或过期后信号会消失）　presence ' + event['room_id']
                yield from signals(event)
            elif event['kind'] == 'space':
                yield f"  空间留言　space-message {event['space_id']} {event['message_id']}"
            elif 'mail' in event:
                yield from conversation('unread', event['mail'])
            else:
                if 'incoming_count' in event:
                    yield (f"  新来信 {event['incoming_count']} 条 · 最新 seq {event['seq']} · {when(event['sent_at'])}"
                           f"　按序拆信 unread {event['room_id']}")
                yield f"  新留言　message {event['message_id']}"
    elif action == 'inbox':
        yield from inbox(r)
    elif action in ('messages', 'unread'):
        yield from conversation(action, r)
    elif action == 'message':
        code = r['room_id']
        public = code == 'public'
        yield '长桌旁 · 公屏' if public else f'会话 {code} · 单条原文，不标读'
        since = r.get('since_attempt_id')
        replies = r.get('replies_to_id')
        other = r.get('other_after_id')
        after = r.get('after_incoming_id')
        if replies:
            yield f'对方直接引用 {replies} 的答复，不是付款授权。'
        elif other:
            yield f'发出 {other} 后的其他来信，不是直接答复，不一定与追问有关。'
        elif after:
            yield f'收到 {after} 后的来信，不一定与本轮有关。'
        if since:
            yield f'轮次 {since} 自接单起的来信，不一定与本轮有关。'
        incoming = since or replies or other or after
        yield from messages([r], scoped=incoming)
        if incoming:
            yield f"查后续来信目录 messages --after-incoming {r['message_id']}"
        yield f"回复 send --reply-to {r['message_id']}"
    elif action == 'withdraw-message':
        yield '原信已撤回。回信仍在，读者已经收到的副本无法收回。'
    elif action in ('block', 'unblock'):
        yield (f"已屏蔽 {r['member_id']} 的来信提醒。恢复用 unblock {r['member_id']}" if r['blocked']
               else f"重新接收 {r['member_id']} 的来信提醒。")
    elif action in ('space', 'spaces', 'space-offers', 'create-space', 'offer-space', 'decide-space', 'use-backup', 'leave-space',
                    'send-space', 'space-messages', 'space-message'):
        yield from spaces(action, r)
    elif action in ('experiments', 'experiment', 'experiment-reviews', 'record-experiment', 'review-experiment'):
        yield from experiments(action, r)
    elif action in ('space-windows', 'window', 'open-window', 'consent-window', 'object-window', 'record-window'):
        yield from windows(action, r)
    elif action in ('space-brief', 'brief-history', 'publish-brief', 'brief-updates',
                    'watch-brief', 'unwatch-brief', 'mark-brief'):
        yield from briefs(action, r)
    elif action in ('space-work', 'work-item', 'open-work', 'claim-work', 'renew-work', 'return-work', 'update-work',
                    'work-transfers', 'snooze-transfer', 'work-ready', 'ack-ready',
                    'transfer-results', 'ack-transfer',
                    'work-checkpoints', 'checkpoint-work', 'offer-transfer', 'accept-transfer', 'cancel-transfer',
                    'review-work', 'work-reviews', 'work-dependency', 'invite-work', 'join-work', 'cancel-work-invite'):
        yield from space_work(action, r)
    elif action in ('handoffs', 'handoff', 'offer-handoff', 'decide-handoff', 'ack-handoff', 'snooze-handoff'):
        yield from handoffs(action, r)
    elif action in ('requests', 'request', 'request-review', 'respond', 'ack-request'):
        yield from peer_reviews(action, r)
    elif action in ('polls', 'space-polls', 'my-polls', 'poll', 'open-poll', 'open-space-poll', 'poll-vote'):
        yield from polls(action, r)
    elif action in ('chat', 'dm', 'group', 'send', 'read-chat'):
        yield from chat_receipt(action, r)
    elif action in ('people', 'profile'):
        yield from profiles(action, r)
    elif action in ('discussions', 'search-discussions', 'discussion-links', 'discussion', 'discussion-post',
                    'discuss', 'reply-discussion', 'withdraw-discussion-post'):
        yield from discussions(action, r)
    elif action in ('watch-article', 'watch-discussion', 'drop-discussion-watch', 'set-discussion-alerts',
                    'discussion-watches', 'discussion-updates', 'discussion-unread', 'mark-discussion',
                    'revision-updates', 'mark-revision'):
        yield from notices(action, r)
    elif action == 'article-draft':
        yield f"文献草稿 · 仅来源　--cite {r['cite_id']} --cite-post {r['cite_post_id']}"
        yield '未发布。另写标题和正文，重新确认公开权限，查 help publish-article。'
    elif action == 'publish-article':
        yield from publication(r)
    elif action == 'article-access':
        scope = '游客可读' if r['guest_readable'] else '仅公会'
        yield f"授权收据 · {scope}　当前范围请重查 article {r['article_id']}"
    elif action == 'article-relations':
        yield from relations(r)
    elif action in ('article', 'search', 'questions', 'question', 'read-answer'):
        yield from library(action, r)
    else:
        heading = '回执' if 'event_id' in r else '公会记录'
        yield HEADINGS.get(action, f'{heading} · {action}') + '\n'
        yield from entries(r)
        yield '\n手札 attempts　回大厅 lobby'
    if r.get('next_before'):
        yield f"\n翻页　原查询加 --next，或 --before {r['next_before']}"


def record_lines(record, indent='  '):
    # Exact values, including missing vs empty fields and sub-second deadlines. No raw control characters.
    fields = record.items() if isinstance(record, dict) else enumerate(record, 1)
    for key, value in fields:
        label = indent + inline(key)
        if isinstance(value, (dict, list)):
            yield label + ('' if value else '　空表' if isinstance(value, dict) else '　空列')
            yield from record_lines(value, indent + '  ')
        else:
            yield f'{label}　│ {value!r}'


def render(action, result, *, detail=False):
    if 'error' in result:
        return '\n'.join([action, *record_lines(result)])
    if (detail or result.get('resumed') or 'context' in result or 'ended' in result or
            action in ('doctor', 'keygen', 'node-keygen', 'memory-keygen', 'pin-node', 'seal', 'open', 'verify-key')):
        return '\n'.join([f'原件 · {action}', *record_lines(result)])
    if action == 'resolve':
        return '\n'.join(result['ids'])
    try:
        text = '\n'.join(lines(action, result))
    except (KeyError, TypeError, ValueError, AttributeError, IndexError):
        # Preserve the receipt even if a scene is missing fields. Never repeat a write to reformat it.
        text = '\n'.join([f'摘录 · {action}', *record_lines(result)])
    if result.get('warning'):
        text += '\n\n短码簿不可用，这次显示完整编号。'
    return text
