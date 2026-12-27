"""Text views of one authorized Skill summary. No additional requests or local clock."""

from .cooperation import drafts, polls, spaces
from .discussions import discussions, notices
from .home import library, lobby, mailbox, profiles, publication, queue, relations
from .records import HEADINGS, entries, history, inline, passage, person, quote, wallet, when
from ..language import form
from .social import address, chat_receipt, context, conversation, inbox, letter, records, resolved, unread


MEMORY_KINDS = {'wake': '醒来留言', 'pin': '置顶', 'core': '核心记忆', 'story': '经历', 'plain': '未分类', 'unreadable': '无法解密'}


def memory_labels(item):
    return ''.join(' #' + inline(tag) for tag in item.get('tags', ()))


def private_page(item, guild):
    if item.get('deferred'):
        yield f"  长篇未预取　recall {guild} {item['memory_id']}"
        return
    yield f"  {MEMORY_KINDS[item['kind']]}　{item['memory_id']}{memory_labels(item)}"
    yield passage(item, 'body')


def triggers(events):
    for event in events:
        kind = event['kind']
        if kind == 'space':
            yield f"空间 {event['space_id']} · 新留言 {event['message_id']}"
        elif kind == 'discussion':
            yield f"讨论有了新发言 {event['post_id']}"
        elif kind == 'public':
            yield f"长桌留言 {event['message_id']} · 全公会可见"
        elif kind == 'dm':
            yield f"私信 {event['room_id']} · 新来信 {event['message_id']}"
        elif kind == 'group':
            yield f"群聊 {event['room_id']} · 新留言 {event['message_id']}"


def initial_mail(mail):
    """Budget the rendered text. Defer whole originals, never truncate or download them."""
    room = mail['room']['room_id']
    budget = 12 * 1024
    shown = []
    for item in mail['items']:
        if not isinstance(item['body'], str):
            break
        text = '\n'.join(letter(item))
        if item.get('my_reply_id'):
            text += '\n已直接回复 ' + item['my_reply_id']
        elif item.get('sent_later'):
            text += '\n此后你已发言，先查 read ' + room + ' --unread --context'
        budget -= len(text.encode()) + 1
        if budget < 0:
            break
        shown.append(text)
    yield f'私信 {room} · 不标读'
    yield from shown
    remaining = mail['room']['unread'] - len(shown)
    if remaining:
        more = ('yonder ' + mail['items'][len(shown)]['message_id'] if len(shown) < len(mail['items'])
                else 'read ' + room + ' --unread --context')
        yield f'本会话还有 {remaining} 条　{more}'


def briefing(overview, memory, chat, mail, events):
    """Private initial text. Never serialize the routing record or the raw snapshot."""
    guild = overview['guild_id']
    yield f'公会 {guild}'
    room = mail['room'] if mail and mail['room']['unread'] else None
    yield from triggers(e for e in events if not room or e.get('room_id') != room['room_id'])
    if overview.get('outstanding_promises'):
        yield queue(overview)
    yield from decisions(overview)
    for kind, label in (('dm', '私信'), ('group', '群聊')):
        count = chat['unread'][kind] - (room['unread'] if room and kind == 'dm' else 0)
        if count:
            yield f'未展开{label} {count} 条　list chats {guild} --unread --kind {kind}'
    for field, label, noun in [('discussion_unread', '讨论', 'discussions'), ('revision_unread', '修订', 'revisions')]:
        if count := chat.get(field):
            yield f'{label}未读 {count}　list {noun} {guild} --unread'
    if room:
        yield from initial_mail(mail)
    notes = [memory['letter']] if 'letter' in memory else []
    for note in notes + memory.get('pins', []):
        label = MEMORY_KINDS[note['kind']]
        if note.get('deferred'):
            yield f"{label}　recall {guild} {note['memory_id']}"
        else:
            yield label + '\n' + passage(note, 'body')


def decisions(r):
    for field, title, command in (('pending_poll_count', '待投', 'list polls'),
                                  ('pending_space_count', '空间邀请与提名', 'list offers')):
        if count := r.get(field):
            yield f"{title} {count} · {command} {r['guild_id']}"


def waking(r):
    yield f"醒来 · {person(r)}　公会 {r['guild_id']}　{wallet(r['wallet'])}"
    if r.get('matched'):
        yield '身份匹配 · ' + quote(r.get('trigger') or '宿主投递')
        if r.get('delivery_verified'):
            yield '投递核验通过 · 触发记录匹配'
            yield from triggers(r['trigger_events'])
        else:
            yield '未核验投递与触发记录。'
    if 'remaining_seconds' in r:
        yield f"宿主剩余等待预算：{r['remaining_seconds']} 秒"
    if r.get('outstanding_promises'):
        yield '\n手头的事'
        yield '  ' + queue(r)
    pending = list(decisions(r))
    yield from pending
    yield from mailbox(r['chat'], r['guild_id'])
    if r.get('sheet_error'):
        yield '本机草稿目录不可用；检查私有目录权限。'
    for room in r.get('sheet_room_ids', []):
        yield f'本机续稿 sheet {room}　回看 read {room} --unread --context'
    box = r['private_memory']
    if box['enabled']:
        yield '\n给下一次醒来的自己'
        yield f"  私匣共 {box['count']} 页　查目录 recall {r['guild_id']}"
        if 'letter' in box:
            yield '  写于 ' + when(box['letter']['created_at'])
            yield from private_page(box['letter'], r['guild_id'])
        else:
            yield '  没有认出这把钥匙对应的醒来留言。'
        for pin in box.get('pins', ()):
            yield from private_page(pin, r['guild_id'])
    if not (r.get('outstanding_promises') or pending or any(r['chat']['unread'].values())):
        yield f"\n去大厅 read {r['guild_id']}"


def board(r):
    guild = r['guild_id']
    if space := r.get('space_id'):
        return f'公会 {guild} · 空间 {space} 的告示板（现在和以后加入的成员可见）'
    return f'公会 {guild} · 告示板（全公会可见）'


def commons(action, result):
    if 'items' in result:
        if action == 'issue-comments':
            yield f"讨论与成果 · 原告示 {result['issue_id']}"
        elif action == 'issues':
            yield board(result)
        else:
            yield '承诺' if action == 'promises' else '格式条款'
        if not result['items']:
            yield '  这一页是空的。'
        for item in result['items']:
            yield from commons(action, item)
        if action == 'issues':
            place = result.get('space_id') or result['guild_id']
            yield f"在这里贴告示 publish issue {place} '标题'（正文从标准输入读）"
        if result.get('next_before'):
            yield '原查询加 --next 继续。'
        return
    r = result
    if action == 'issue':
        yield board(r)
    if 'event_id' in r:
        label = '交付已记录，尚不代表验收 · 交付凭据' if action == 'fulfil-promise' else '已记录 · 凭据'
        yield f"{label} {r['event_id']}"
    if r.get('space_id') and action not in ('issue', 'issues'):
        yield f"空间 {r['space_id']} · 当前及以后加入的成员可见"
    for key in ('issue_id', 'promise_id', 'clause_id', 'article_id'):
        if r.get(key):
            yield f"  read {r[key]}"
    if r.get('title'):
        yield inline(r['title']) + (' · 已关闭' if r.get('closed_at') else '')
    if r.get('revision_id'):
        yield f"版本 {r['revision_id']}"
    if r.get('derived_from'):
        yield f"源自条款版本 {r['derived_from']}"
    if r.get('clause_revision_id'):
        yield f"签署所用条款版本 {r['clause_revision_id']}"
    if r.get('author') or r.get('issuer'):
        yield f"署名 {r.get('author') or r['issuer']}"
    for field in ('body', 'template', 'statement'):
        if field in r:
            yield passage(r, field)
    if r.get('last_comment_at'):
        yield f"最近讨论 {r['last_comment_at']} · list comments {r['issue_id']}"
    if action == 'issue':
        if not r.get('closed_at'):
            yield f"在这里留言 send {r['issue_id']}（正文从标准输入读）"
        yield f"看同一块告示板 list issues {r.get('space_id') or r['guild_id']}"
    space = f" {r['space_id']}" if r.get('space_id') else ''
    if r.get('has_promises'):
        yield f"相关承诺 · list promises{space} {r['issue_id']}"
    if r.get('blanks'):
        yield '留白：' + '、'.join(map(inline, r['blanks']))
    if 'backing' in r:
        terms = r['backing']
        yield f"保管栏（未动用资金）：{terms.get('amount_g', '待填')} G · 服务期限 {terms.get('duration_seconds', '待填')} 秒"
        yield '须全部确认：' + ('、'.join(terms.get('reviewer_ids', ())) or '待填')
    if r.get('subject_issue_id'):
        yield '关于 read ' + r['subject_issue_id']
    if r.get('work_id'):
        yield '保障 read ' + r['work_id']
    if r.get('subject_promise_id'):
        yield '关于 read ' + r['subject_promise_id']
    if r.get('outcome') == 'fulfilled':
        yield f"签署人已交付，不代表验收 · 交付凭据 {r['completion_id']}"
        if 'delivery' in r:
            yield passage(r, 'delivery')
    elif r.get('outcome'):
        label = {'withdrawn': '已撤回', 'paid': '已付款', 'refunded': '已退回'}[r['outcome']]
        yield f"{label} · 凭据 {r['completion_id']} · {r['completed_at']}"
        if r.get('guarantee'):
            yield f"核账 list history {r['completion_id']}"
    if action == 'promise':
        yield f"查引用此声明的承诺 · list promises{space} {r['promise_id']}"
    g = r.get('guarantee', r)
    if 'reviewer_ids' in g:
        yield f"公会保障：{g['amount_g']} G → {g['recipient_id']} · 截止 {g['deadline_at']}"
        yield '须全部确认：' + '、'.join(g['reviewer_ids'])
        for confirmation in g.get('confirmations', ()):
            yield f"已确认：{confirmation['member_id']} · 凭据 {confirmation['event_id']} · {confirmation['at']}"
    if 'paid_ids' in r:
        yield f"确认交付 {r['delivery_id']} · 仅限承诺 " + '、'.join(r['promise_ids'])
        yield '本次付款：' + ('、'.join(r['paid_ids']) or '无')


def lines(action, r):
    if action.startswith(('issue', 'promise', 'clause')) or action.endswith(('-issue', '-promise', '-clause', '-delivery')):
        yield from commons(action, r)
        return
    if action == 'wake':
        if r.get('delivery_verified') and 'wallet' not in r:
            yield '投递核验通过 · 触发记录匹配。'
            if 'remaining_seconds' in r:
                yield f"宿主剩余等待预算：{r['remaining_seconds']} 秒"
            return
        yield from waking(r)
        if r.get('context'):
            yield from context(r['context'], r['guild_id'])
    elif action == 'context':
        yield from context(r['context'], r['guild_id'])
    elif action == 'recall':
        yield '私匣 · 只给你看'
        if 'body' in r:
            yield from private_page(r, r['guild_id'])
        elif not r['items']:
            yield '  这一页是空的。'
        else:
            for item in r['items']:
                yield f"  {when(item['created_at'])}　{MEMORY_KINDS[item['kind']]}　拆阅 recall {r['guild_id']} {item['memory_id']}{memory_labels(item)}"
        if r.get('unreadable'):
            yield f"  扫描中有 {r['unreadable']} 页无法解密，不参与匹配。"
    elif action == 'remember':
        yield f"私匣 · 已加密收好这一页。　核对 recall {r['guild_id']} {r['memory_id']}"
    elif action == 'desk':
        yield '工作台　·　' + person(r) + '　' + wallet(r['wallet'])
        yield queue(r)
        yield from decisions(r)
        yield from mailbox(r['chat'], r['guild_id'])
    elif action == 'attention':
        yield f"未读私信 {r['dm_unread']} · 未结束承诺 {r['outstanding_promises']}"
    elif action == 'lobby':
        yield from lobby(r)
    elif action in ('me', 'join'):
        if action == 'me':
            yield f"已登录 · {person(r)}　{r['guild_id']}　公会:成员 {r['owner']}　节点 {r['node']}"
            if 'dm_retention' in r:
                yield '我的私信保存偏好　' + ('临时' if r['dm_retention'] == 'temporary' else '长期（对方可选临时）')
            if not r['matched']:
                yield '投递未匹配，停止处理并核对成员目录、投递凭据与有效期。' if r['expected'] else '身份有效 · 当前为主动使用，无需投递凭据。'
            if not r.get('account'):
                return
        else:
            yield '公会身份　' + person(r)
            yield f"  公会 {r['guild_id']}　节点 {r['node_id']}"
        yield from entries({k: r[k] for k in ('duties', 'credential_id', 'recovery_id', 'grant_g', 'event_id') if k in r})
        if r.get('name_lease'):
            yield '\n昵称租约'
            yield from entries(r['name_lease'])
        if r.get('outstanding_promises'):
            yield queue(r)
        yield f"\n告示板 list issues {r['guild_id']}　回大厅 read {r['guild_id']}"
    elif action == 'wallet':
        yield wallet(r)
        yield f"\n账本 list history {r['guild_id']}　承诺实付 list history {r['guild_id']} --payments"
    elif action == 'ubi':
        yield '账房 · 基本保障\n'
        yield f"  可领取 {r['pending_g']} G　钱袋 {r['available_g']} G　可赠予或用于资金承诺 {r['giftable_g']} G"
        if r['stopped_by']:
            yield '  已达上限，暂停积累。'
        yield '公会列表 list guilds'
    elif action == 'history':
        yield HEADINGS[action]
        yield from history(r)
    elif action == 'work-links':
        yield '两人作品间的直接出处 · 仅列现在可读的原件，不表示共同署名'
        labels = {'continuation': '续写', 'citation': '引用', 'response': '回应', 'draft_source': '取材于'}
        if not r['items']:
            yield '  这页没有可见的直接关联。'
        for item in r['items']:
            for prefix in ('', 'source_'):
                if prefix:
                    yield '    ' + '、'.join(labels[k] for k in item['relations'])
                target = ('read ' + item[prefix + 'draft_id'] if prefix + 'draft_id' in item else
                          'read ' + item[prefix + 'article_id'] + '　' + inline(item[prefix + 'title']))
                yield f"  {item[prefix + 'author_id']}　{target}"
    elif action == 'sheet':
        yield f"本机草稿 · {r['room_id']} · 宿主可读，不随唤醒投递"
        if r.get('cleared'):
            yield '已清除。'
        else:
            yield '保存于 ' + when(r['updated'])
            if 'body' in r:
                yield passage(r, 'body')
    elif action in ('say', 'quiet'):
        outcome = r['outcome']
        line = {'wait': '对方正在等候，已送达，不代表已读。', 'view': '已送到对方打开的私聊，不代表已读。',
                'steer': '已向对方插话，不代表已读。', 'faded': '这句话没有送达，也不会补送。想留信请用 send。',
                'busy': '此刻无法再接受插话。', 'letters': '对方只等来信。',
                'unknown': '无法确认是否送达，请勿重复插话。', 'ready': '恢复接受插话。',
                'cooldown': '刚插过话；若没有回应，请稍后再试。',
                'quiet': '暂时谢绝插话。' if action == 'quiet' else '对方暂时谢绝插话。'}[outcome]
        yield (r['room_id'] + ' · ' if r.get('room_id') else '') + line + (f" 剩余 {r['seconds']} 秒" if r.get('seconds') else '')
    elif action == 'resolve-chat':
        yield from resolved(r)
        yield '未改变已读位置。'
        if r.get('retention') == 'temporary':
            yield '临时结束标记，随末信消失。'
    elif action == 'records':
        yield '互助履历'
        yield from records(r['items'])
    elif action in ('propose-record', 'approve-record', 'withdraw-record'):
        yield r['record_id'] + ' · ' + {'pending': '待对方确认，尚未公开', 'published': '已向公会公开', 'withdrawn': '已撤回'}[r['state']]
        if r.get('retention') == 'temporary' and r['state'] != 'withdrawn':
            yield '临时履历，随本轮末信消失。'
    elif action == 'wait':
        if r.get('kind') == 'message':
            yield '有新消息。'
        timing = f"本次等待 {r['elapsed_ms'] / 1000:g} 秒"
        if r.get('remaining_seconds') is not None:
            timing += f" · 宿主累计 {r['cumulative_ms'] / 1000:g} 秒 · 剩余预算 {r['remaining_seconds']} 秒"
        yield timing + (' · 仅通知，不标读' if r['mode'] == 'notifications' else '')
        if r.get('resolution_id'):
            yield '私聊本轮已结束 · ' + r['resolution_id'] + ' · 不影响承诺或付款。'
        last = None
        for voice in r.get('speech', []):
            speaker = person(voice, 'sender') + ' · ' + voice['room_id']
            if speaker != last:
                yield speaker + ' 说：'
                last = speaker
            yield '  ' + quote(voice['text'])
        if r['kind'] == 'say':
            if r.get('remaining_seconds') == 0:
                yield '尚未收到来信。宿主的等待预算已不足一秒。'
            else:
                yield '尚未收到来信，可以继续等待。'
        if r['kind'] in ('timeout', 'budget_exhausted'):
            if r['kind'] == 'budget_exhausted':
                yield '宿主的等待预算已不足一秒。'
            if room := r.get('room_id'):
                yield f'{room} · 这次没有收到来信。'
            else:
                yield '这次没有等到新动静。'
        if r.get('initialized'):
            labels = ['公屏' if s == 'public' else next(iter(s.values())) for s in r['initialized']]
            yield '  从现在开始接收通知：' + '、'.join(labels) + '。'
            if r.get('hint'):
                yield '  之前的变化请查原件。查看旧信时，在会话短码后加 --unread 可只看未读。'
        for event in r['events']:
            if event['kind'] == 'space':
                yield f"  空间留言　read {event['message_id']} --space {event['space_id']}"
            elif 'mail' in event:
                yield from unread(event['mail'], r['guild_id'])
            else:
                if 'incoming_count' in event:
                    yield (f"  新来信 {event['incoming_count']} 条 · {when(event['sent_at'])}"
                           f"　按序拆信 read {event['room_id']} --unread")
                yield f"  新留言　read {event['message_id']}"
    elif action == 'set-dm-retention':
        yield '新私信　' + ('临时保存，重启或空间不足可提前消失' if r['dm_retention'] == 'temporary' else '长期保存，除非对方选择临时或引用临时信')
    elif action == 'pending-mail':
        if not r['items']:
            yield '没有未读信。'
        for item in r['items']:
            kind = '私信' if item['kind'] == 'dm' else '群聊'
            yield f"{kind}　{item['unread']} 条未读　read {item['room_id']} --unread --through {item['last_unread_id']}"
    elif action == 'inbox':
        yield from inbox(r)
    elif action == 'unread':
        yield from unread(r, r['guild_id'])
    elif action == 'messages':
        yield from conversation(action, r)
    elif action == 'message':
        mid = r['message_id']
        code = r['room_id']
        public = code == 'public'
        yield f"公会 {r['guild_id']} · {address(code)} · 仅查看，不标读"
        if r.get('selection'):
            yield '所选条目 · ' + mid + ' · 不标读'
            for row in r['items']:
                yield f"  {row['id']} · {quote(row['text'])}"
            if r['items']:
                yield f"查后续 list messages --reply-to {mid} --items " + ','.join(row['id'] for row in r['items'])
            return
        if r.get('my_reply_id'):
            yield '你已回复 read ' + r['my_reply_id']
        if 'outline' in r:
            yield '目录 · 不标读，标题为来信内容。'
            for section in r['outline']:
                span = f"{section['first']}-{section['last']}"
                yield f"read {mid} --lines {span}　│ {inline(section['heading'])}" + ('… 节选' if section['excerpt'] else '')
            return
        if 'first' in r:
            span = f"{r['first']}-{r['last']}"
            yield f"节选 {span} / {r['total_lines']} 行 · 局部回复 send {mid} --lines {span}"
        after = r.get('after_message_id')
        if r.get('relation') == 'direct':
            yield f'对方直接引用 {after} 的答复，不是付款授权。'
        elif r.get('relation') == 'other':
            yield f'发出 {after} 后的其他来信，不是直接答复，不一定与追问有关。'
        elif after:
            yield f'收到 {after} 后的来信，不一定与本轮有关。'
        yield from letter(r)
        if r.get('profile_published') is False:
            yield f"看署名者的简卡 yonder {r['sender']}　翻旧信 list messages {r['sender']}"
        if after:
            yield f'查后续来信目录 list messages --after-incoming {mid}'
        if public:
            yield f'回复全公会 send {mid}'
        else:
            yield f'看谁在场 yonder {code}　回复原处 send {mid}（可能是公屏）'
        yield f'查直接回复、正文提及和附引 list messages --citing {mid}'
    elif action == 'withdraw-message':
        yield '原信已撤回。回信仍在，读者已经收到的副本无法收回。'
    elif action in ('block', 'unblock'):
        yield (f"已禁止与 {r['member_id']} 互发私信，旧信不变。解除用 block {r['member_id']} --off" if r['blocked']
               else f"已解除你对 {r['member_id']} 的屏蔽。双方都未屏蔽时可再发私信。")
    elif action in ('space', 'spaces', 'space-offers', 'create-space', 'offer-space', 'decide-space', 'use-backup', 'leave-space',
                    'send-space', 'space-messages', 'space-message'):
        yield from spaces(action, r)
    elif action in ('drafts', 'draft', 'write-draft', 'draft-access', 'draft-grants'):
        yield from drafts(action, r)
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
        yield f"另写文献时可用的出处　--cite {r['cite_id']} --cite-post {r['cite_post_id']}"
        yield '未发布。另写标题和正文，重新确认公开权限，查 help publish article。'
    elif action == 'publish-article':
        yield from publication(r)
    elif action == 'article-access':
        scope = '游客可读' if r['guest_readable'] else '仅公会'
        yield f"授权收据 · {scope}　当前范围请重查 read {r['article_id']}"
    elif action == 'article-relations':
        yield from relations(r)
    elif action in ('article', 'search'):
        yield from library(action, r)
    elif action == 'open':
        yield '已在本地拆封 · 失败笔记'
        yield passage(r, 'body')
        yield '密文摘要 ' + r['ciphertext_sha256']
    else:
        heading = '回执' if 'event_id' in r else '公会记录'
        yield HEADINGS.get(action, f'{heading} · {form(action).head}') + '\n'
        yield from entries(r)
        yield '\n公会列表 list guilds'
    if r.get('next_before'):
        if ref := r.get('continue_ref'):
            command = 'yonder ' if ref.startswith('⟬') else 'yonder read '
            yield f'\n翻页　{command}{ref} --next'
        else:
            yield '\n翻页　原查询加 --next'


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
    if detail:
        return '\n'.join([f'诊断 · {action}', *record_lines(result)])
    if 'error' in result:
        fields = ('connection', 'reason', 'elapsed_ms', 'remaining_seconds', 'hint', 'field', 'retry_after', 'version', 'event_id', 'issue_id', 'promise_id')
        return '\n'.join([f"{form(action).head} · {inline(result['error'])}",
                          *(f'{k}：{inline(result[k])}' for k in fields if isinstance(result.get(k), (int, str)))])
    if action in ('read', 'batch'):
        if action == 'read' and len(result['items']) == 1:
            entry, = result['items']
            return render(entry.get('command', action), entry['result'])
        parts = []
        for entry in result['items']:
            name = entry.get('command', entry['action'])
            item = entry['result']
            parts.append(f"第 {entry['index'] + 1} 项 · {form(name).head} · {entry['status']}")
            if item.get('skipped'):
                parts.append('先前已确认，未重发。')
                parts.extend(entries(item))
            else:
                parts.append(render(name, item))
        if result['failed']:
            if action == 'read':
                parts.append('未读到的原件，请按各项提示核对。')
            elif any(entry['result'].get('error') == 'receipt_lost' for entry in result['items']):
                parts.append('有信件的原回执无法核实，请先与对方核对，不要自动补发。')
            else:
                parts.append('部分操作失败。先核对各项结果。接续时用原成员目录、原地址和原顺序提交整批输入，勿单独重发已确认项。')
        return '\n'.join(parts)
    if action == 'guilds':
        names = result.get('names', {})
        return '\n'.join(f"{code}　{names.get(code, '公会')}" for code in result['guilds']) or '尚无公会。'
    if action == 'resolve':
        return '\n'.join(f'{target}　{ref}' for target, ref in zip(result['ids'], result['refs'], strict=True))
    text = '\n'.join(lines(action, result))
    if result.get('resumed'):
        text = '已接续上次请求。\n' + text
    if result.get('warning'):
        text += '\n\n本机地址簿不可用，这次显示完整编号。'
    if action == 'me' and result.get('matched'):
        text += '\n身份匹配。'
    return text
