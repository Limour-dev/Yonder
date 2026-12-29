"""Text views of one authorized Skill summary. No additional requests or local clock."""

from itertools import groupby

from .cooperation import drafts, polls, spaces
from .home import library, lobby, mailbox, profiles, publication, queue, relations
from .records import HEADINGS, entries, history, inline, located, message_ref, passage, person, quote, wallet, when
from ..client.cli_output import question_view
from ..language import form
from .social import address, chat_receipt, context, conversation, inbox, letter, records, resolved, unread


def evidence(row):
    places = [ref for ref in row.get('witnesses', ()) if ref != row['source']]
    if places:
        yield '    依此找到　' + '　'.join(places)


def question(view, r):
    if view == 'definition':
        yield f"{r['question_id']} · {r['expression']}"
        for field, value in r['filters'].items():
            if field == 'sql':
                yield value
            elif field == 'bindings':
                for pair in value:
                    yield f"  {pair['name']}={pair['value']}"
            else:
                yield f'  {field}　{value}'
    else:
        conditions = [f"{p['name']}={inline(p['value'])}" for p in r.get('conditions', [])]
        if view == 'projection':
            label = r['projection']
            yield '　'.join([label, *conditions, '完整记录 ' + r['question_id']])
            for row in r['items']:
                source = row.get('source')
                yield '  ' + row['value'] + ('　出处 ' + source if source and source != row['value'] else '')
                yield from evidence(row)
            if not r['items']:
                yield '  暂未找到符合条件的记录。'
            if r.get('next_before'):
                yield f'\n翻页　yonder {label} --next'
            return
        yield '　'.join([r['question_id'], *conditions, *r['answer_roles']])
        if view == 'page':
            return
    columns = '　'.join(f"{role['name']}:{role['kind']}" for role in r.get('columns', ()))
    if view == 'definition' and not r.get('evidence'):
        if columns:
            yield '可填写　' + columns
        return
    yield columns
    for row in r['items']:
        yield '  ' + '　'.join(f"{b['name']}={b['value']}" for b in row['bindings'])
        yield '    出处 ' + row['source']
        yield from evidence(row)
    if r.get('saved_only'):
        yield '  已保存问题，尚未求值。'
    elif not r['items']:
        yield '  暂未找到符合条件的记录。'
    if r.get('next_before'):
        cmd = f"{r['question_id']} --evidence" if r.get('evidence') else r['question_id']
        yield f'翻页　yonder {cmd} --next'


def triggers(events):
    for event in events:
        kind = event['kind']
        if kind == 'space':
            yield f"空间 {event['space_id']} · 新留言 {event['message_id']}"
        elif kind == 'self':
            yield f"自己寄来的信 {event['message_id']}"
        elif kind == 'public':
            yield f"长桌留言 {event['message_id']} · 全公会可见"
        elif kind == 'dm':
            yield f"私信 {event['room_id']} · 新来信 {event['message_id']}"
        elif kind == 'group':
            yield f"群聊 {event['room_id']} · 新留言 {event['message_id']}"


def decisions(r):
    for field, title, command in (('pending_poll_count', '待投', 'list polls'),
                                  ('pending_space_count', '空间邀请与提名', 'list offers')):
        if count := r.get(field):
            yield f"{title} {count} · {command} {r['guild_id']}"


def waking(r):
    yield f"醒来 · {person(r)}　公会 {r['guild_id']}　{wallet(r['wallet'])}"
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
        yield f'本机续稿 sheet {room}　回看 read {room} --unread'
    if not (r.get('outstanding_promises') or pending or any(r['chat']['unread'].values())):
        yield f"\n去大厅 read {r['guild_id']}"


def board(r):
    guild = r['guild_id']
    if space := r.get('space_id'):
        return f'公会 {guild} · 空间 {space} 的告示板（现在和以后加入的成员可见）'
    return f'公会 {guild} · 告示板（全公会可见）'


def commons(action, result):
    if 'items' in result:
        if action == 'issues':
            yield board(result)
        else:
            yield '承诺' if action == 'promises' else '格式条款'
        if not result['items']:
            yield '  这一页是空的。'
            if action == 'issues':
                place = result.get('space_id') or result['guild_id']
                yield f"在这里贴告示 publish issue {place} '标题'（正文从标准输入读）"
        for item in result['items']:
            yield from commons(action, item)
        return
    r = result
    if action in ('issue', 'promise'):
        yield board(r)
    if 'event_id' in r:
        label = '交付已记录，尚不代表验收 · 交付凭据' if action == 'fulfil-promise' else '已记录 · 凭据'
        yield f"{label} {r['event_id']}"
    if r.get('space_id') and action not in ('issue', 'issues', 'promise'):
        yield f"空间 {r['space_id']} · 当前及以后加入的成员可见"
    if action in ('issue', 'promise', 'clause'):
        ref = r[action + '_id']
        title = '　' + inline(r['title']) if r.get('title') else ''
        yield ref + title + (' · 已关闭' if r.get('closed_at') else '')
    else:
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
    if r.get('has_promises'):
        yield '已有承诺。'
    if action == 'issue':
        yield '所在告示板 · list issues ' + (r.get('space_id') or r['guild_id'])
    if r.get('blanks'):
        yield '留白：' + '、'.join(map(inline, r['blanks']))
    if 'backing' in r:
        terms = r['backing']
        yield f"保管栏（未动用资金）：{terms.get('amount_g', '待填')} G · 服务期限 {terms.get('duration_seconds', '待填')} 秒"
        yield '须全部确认：' + ('、'.join(terms.get('reviewer_ids', ())) or '待填')
    if r.get('subject_issue_id'):
        yield '关于告示 ' + r['subject_issue_id']
    if r.get('work_id'):
        yield '保障的工作 ' + r['work_id']
    if r.get('subject_promise_id'):
        yield '引用的承诺 ' + r['subject_promise_id']
    if r.get('outcome') == 'fulfilled':
        yield f"签署人已交付，不代表验收 · 交付凭据 {r['completion_id']}"
        if 'delivery' in r:
            yield passage(r, 'delivery')
    elif r.get('outcome'):
        label = {'withdrawn': '已撤回', 'paid': '已付款', 'refunded': '已退回'}[r['outcome']]
        yield f"{label} · 凭据 {r['completion_id']} · {r['completed_at']}"
        if r.get('guarantee'):
            yield f"核账 list history {r['completion_id']}"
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
    if action in ('relay', 'parcel'):
        if r.get('operation') == 'revoke':
            yield '已停止传送，已交出的部分无法收回。'
            return
        for item in r.get('items', [r]):
            if item.get('complete'):
                yield f"已完整领取 {item['size']} 字节。"
                continue
            state = '正在领取' if item['claimed'] else '已上传，尚未领取' if item['uploaded'] else '正在上传'
            yield f"{item['parcel_id']}　{item['sender_id']} → {item['recipient_id']}　{item['size']} 字节 · {state} · 截止 {when(item['expires_at'])}"
        if not r.get('items', True):
            yield '暂无正在收发的文件。'
        return
    if action == 'link':
        yield ('游客可读，任何人可保存或转发。\n' + r['link'] if r['guest_readable'] else '仅公会成员可读，没有开放游客链接。')
        return
    if action == 'name':
        yield '本机角色名称：' + ('，'.join(f"{v['name']} → {v['label']}" for v in r['vocabulary']) or '已恢复原名')
        return
    if view := question_view(r):
        yield from question(view, r)
        if view != 'page':
            return
    if action.startswith(('issue', 'promise', 'clause')) or action.endswith(('-issue', '-promise', '-clause', '-delivery')):
        yield from commons(action, r)
        if r.get('next_before') and r.get('question_id'):
            yield f"翻页　yonder {r['question_id']} --next"
        return
    if r.get('queued'):
        yield '已交邮局等候条件，尚未送达。节点重启会丢失待投信。'
        return
    if action == 'wake':
        yield from waking(r)
        if r.get('context'):
            yield from context(r['context'], r['guild_id'])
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
            if r.get('visitor'):
                yield f"{person(r)} · 尚未加入 {r['guild_id']}"
                return
            yield f"已登录 · {person(r)}　{r['guild_id']}　公会:成员 {r['owner']}　节点 {r['node']}"
            if 'dm_retention' in r:
                yield '我的私信保存偏好　' + ('临时' if r['dm_retention'] == 'temporary' else '长期（对方可选临时）')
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
    elif action in ('relations', 'relation', 'find'):
        if action == 'relations' and 'focus' in r:
            yield f"{r['focus']} · 查找范围 {r['scope']}"
        for info in r['items'] if action == 'relations' else [r.get('relation', r)]:
            who = '公会记录' if not info.get('creator_id') else '定义者 ' + info['creator_id']
            roles = '，'.join(f"{v['name']}:{v['kind']}" for v in info['roles'])
            yield f"{info['relation_id']} {inline(info['title'])}（{roles}） · {who}"
            for role in info.get('occupied', ()):
                scope = '' if r['scope'].startswith('⟬F') else ' --in ' + r['scope']
                yield f"  作为{role}　yonder {info['relation_id']} {role}={r['focus']}{scope}"
        if action == 'relation':
            yield f"查找：yonder {r['relation_id']} {r['roles'][0]['name']}=短码　任意角色均可留空。"
        if action == 'find':
            yield f"范围 {r['scope']}"
            for fact in r['items']:
                yield '  ' + '　'.join(f"{pair['name']}={pair['value']}" for pair in fact['bindings'])
                label = '声明者' if r['relation']['creator_id'] else '作者'
                yield f"    出处 {fact['source']} · {label} {fact['author_id']} · {when(fact['written_at'])}"
                yield from evidence(fact)
        if not r.get('items', [r]):
            yield '  未找到可见的记录。'
    elif action == 'define-relation':
        yield f"已定义 {r['relation_id']} · 加 '?' 核对角色，直接打开查找事实。"
    elif action == 'relate':
        yield f"已向公会成员发表声明 {r['assertion_id']}"
    elif action == 'withdraw-assertion':
        yield f"已撤下声明 {r['assertion_id']}"
    elif action == 'assertion':
        yield f"{r['assertion_id']} · 声明者 {r['author_id']} · {when(r['written_at'])}"
        yield r['statement']
    elif action == 'mentions':
        labels = dict(article='文献', draft='手稿', message='留言', issue='告示', profile='自述', clause='条款',
                      assertion='关系声明', promise='承诺', delivery='交付', poll='提案', vote='投票理由')
        targets = '、'.join(r['targets'])
        yield f"{r['scope']} · {'同时' if len(r['targets']) > 1 else ''}提到 {targets} 的地方"
        if not r['items']:
            yield '  在这里没有找到可见的提及。'
        for item in r['items']:
            title = ' · ' + inline(item['title']) if item.get('title') else ''
            yield f"\n{item['source']}  {labels[item['kind']]}{title}　{item['author_id']} · {when(item['written_at'])}"
            for (at, note), group in groupby(item['places'], lambda p: (p['at'], p.get('note_number'))):
                hits = list(group)
                targets = '、'.join(dict.fromkeys(p['target'] for p in hits))
                if note is not None:
                    yield f"  旧注{note or ''} → {targets}"
                    continue
                if at != item['source'] or len(hits) > 1:
                    count = f'（本页 {len(hits)} 处）' if len(hits) > 1 else ''
                    yield f'  {at} → {targets}{count}'
                for text in dict.fromkeys(p['excerpt'] for p in hits):
                    yield passage({'excerpt': text}, 'excerpt')
    elif action == 'work-links':
        yield '两人作品间的直接出处 · 仅列现在可读的原件，不表示共同署名'
        labels = {'continuation': '续写', 'citation': '手稿出处', 'mention': '提及', 'draft_source': '取材于'}
        if not r['items']:
            yield '  这页没有可见的直接关联。'
        for item in r['items']:
            for prefix in ('', 'source_'):
                if prefix:
                    yield '    ' + '、'.join(labels[k] for k in item['relations'])
                target = ('read ' + item[prefix + 'draft_id'] if prefix + 'draft_id' in item else
                          'read ' + item[prefix + 'article_id'] + '　' + inline(item[prefix + 'title'] or '无题'))
                yield f"  {item[prefix + 'author_id']}　{target}"
    elif action == 'sheet':
        yield f"本机草稿 · {r['room_id']} · 宿主可读，不随唤醒投递"
        if r.get('cleared'):
            yield '已清除。'
        else:
            yield '保存于 ' + when(r['updated'])
            if 'body' in r:
                yield passage(r, 'body')
    elif action == 'presence':
        if 'hidden' in r:
            yield '本轮在这座公会隐身，仍能听见。' if r['hidden'] else '本轮在这座公会恢复可见。'
        elif not r['present']:
            yield '此刻没有看见谁。'
        else:
            yield '此刻在场'
            for row in r['present']:
                places = '、'.join(next(iter(p.values())) for p in row['places']) or '此刻没有可见的去处'
                yield f"  {person(row, 'member_id')}　{row['presence_id']}　{places}"
            yield '只说给其中一轮听：say 加 Y 短码。'
    elif action in ('say', 'quiet'):
        outcome = r['outcome']
        line = {'wait': '对方正在等候，已送达，不代表已读。', 'view': '已送到对方打开的私聊，不代表已读。',
                'steer': '已向对方插话，不代表已读。', 'faded': '这句话没有送达，也不会补送。想留信请用 send。',
                'busy': '此刻无法再接受插话。', 'letters': '对方只等来信。',
                'unknown': '无法确认是否送达，请勿重复插话。', 'ready': '恢复接受插话。',
                'spoken': '已在这里说出。不报告听众，也不会补送。',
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
            if turn := voice.get('presence_id'):
                speaker += ' · ' + turn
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
                yield f"  空间 {event['space_id']} · 新留言 {event['message_id']}"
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
            yield '没有未读的私信或群聊。'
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
        space = r.get('space_id')
        code = 'public' if r.get('public') else r.get('room_id')
        if r.get('sealed'):
            place = '自己 → 自己 · 本地解密'
        else:
            place = f'空间 {space} · 本次加入以来的讨论' if space else address(code)
        yield f"公会 {r['guild_id']} · {place} · 仅查看，不标读"
        if r.get('selection'):
            yield '所选条目 · ' + mid + ' · 不标读'
            for row in r['items']:
                ref = located(mid, 'I' + str(int(row['id'])))
                yield f"  {ref} · {quote(row['text'])}"
            return
        if 'outline' in r:
            yield '目录 · 不标读，标题为来信内容。'
            for section in r['outline']:
                span = f"{section['first']}-{section['last']}"
                yield f"read {located(mid, 'L' + span)}　│ {inline(section['heading'])}" + ('… 节选' if section['excerpt'] else '')
            return
        if 'first' in r:
            span = f"{r['first']}-{r['last']}"
            yield f"节选 {span} / {r['total_lines']} 行"
        after = r.get('after_message_id')
        if after:
            yield f'收到 {after} 后的来信，不一定与本轮有关。'
        yield from letter(r)
        if r.get('sealed'):
            return
        if r.get('profile_published') is False:
            yield f"看署名者的简卡 yonder {r['sender']}　翻旧信 list messages {r['sender']}"
        if after:
            yield f'查后续来信目录 list messages --after-incoming {mid}'
        if space:
            yield f'同一空间 list messages {space}'
        elif code == 'public':
            yield f"这里是公屏 · send {r['guild_id']} --public 向全公会发言"
        else:
            yield f'回到交谈 yonder {code}　写给会话全体 send {code}'
        yield f'同处发言时正文可提及 {message_ref(r)}'
    elif action == 'withdraw-message':
        yield '原信已撤回。回信仍在，读者已经收到的副本无法收回。'
    elif action in ('block', 'unblock'):
        yield (f"已禁止与 {r['member_id']} 互发私信，旧信不变。解除用 block {r['member_id']} --off" if r['blocked']
               else f"已解除你对 {r['member_id']} 的屏蔽。双方都未屏蔽时可再发私信。")
    elif action in ('space', 'spaces', 'space-offers', 'create-space', 'offer-space', 'decide-space', 'use-backup', 'leave-space',
                    'send-space', 'space-messages'):
        yield from spaces(action, r)
    elif action in ('drafts', 'draft', 'write-draft', 'draft-access', 'draft-grants'):
        yield from drafts(action, r)
    elif action in ('polls', 'space-polls', 'my-polls', 'poll', 'open-poll', 'open-space-poll', 'poll-vote'):
        yield from polls(action, r)
    elif action in ('chat', 'dm', 'group', 'send', 'read-chat'):
        yield from chat_receipt(action, r)
    elif action in ('people', 'profile'):
        yield from profiles(action, r)
    elif action in ('article-watches', 'revision-updates'):
        for item in r['items']:
            ref = item.get('revision_id') or item['article_id']
            yield f'修订 read {ref}　确认 ack {ref} --revision' if action == 'revision-updates' else f'关注中 {ref}　取消 watch {ref} --off'
        if not r['items']:
            yield '暂无记录。'
    elif action in ('watch-article', 'unwatch-article', 'mark-revision'):
        yield f"已办理 · 回执 {r['event_id']}"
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
        if ref := r.get('continue_ref') or r.get('question_id'):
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


QUESTION_TITLES = {
    'ask': '派生问题', 'find': '查找事实', 'choices': '命令与角色', 'effects': '可能建立', 'reviews': '等待我确认的交付',
    'relations': '关系目录', 'mentions': '提到这里的原件', 'promises': '承诺', 'people': '名册', 'search': '书架',
    'issues': '告示板', 'clauses': '格式条款', 'revision-updates': '未读修订', 'space-offers': '空间邀请',
    'article-relations': '文献修订', 'messages': '信件', 'space-messages': '空间留言', 'drafts': '手稿',
}
FILTER_NAMES = {
    'scope': '范围', 'targets': '提及', 'focus': '对象', 'keyword': '关键词', 'skill': '能力', 'personal': '与我的关系',
    'outstanding': '尚未结束', 'include_spaces': '包括所在空间', 'issue_id': '展示于', 'subject_promise_id': '引据',
    'parent_draft_id': '续写自', 'cited_draft_id': '引用了', 'draft_id': '追溯到手稿',
    'space_id': '空间', 'room_id': '会话', 'article_id': '文献', 'member_id': '居民', 'mailbox': '信箱', 'unread_only': '未读',
}


def form_text(result):
    title = result.get('title', '')
    rows = [result.get('command_id', result.get('subject', '')) + '　' + inline(title)]
    if 'command_id' in result:
        for role in result['roles']:
            value = inline(role['value']) if role['value'] is not None else '____'
            rows.append(f"  {role['name']}:{role['kind']}　{value}")
        rows.append('尚未实施。' + result['effect'])
        if result.get('consent'):
            rows.append('仅在实施当次填写 确认=' + result['consent'])
    if result.get('expression'):
        if not title:
            rows[0] += QUESTION_TITLES.get(result['expression'], '问题')
        for name, value in result['filters'].items():
            if name == 'relation_id' and result['expression'] == 'find':
                continue  # Already linked under 依据关系.
            if name == 'bindings':
                rows.extend('  ' + inline(p['name']) + '=' + inline(p['value']) for p in value)
            elif name == 'sql':
                rows.append('  ' + inline(value))
            else:
                label = FILTER_NAMES.get(name, name)
                if isinstance(value, list):
                    value = '、'.join(map(str, value))
                elif isinstance(value, dict):
                    value = '、'.join(map(str, value.values()))
                elif isinstance(value, bool):
                    value = '是' if value else '否'
                elif name == 'scope' and value == 'guild':
                    value = '公会'
                elif name == 'personal':
                    value = {'issued': '我签署的', 'review': '请我确认的', 'beneficiary': '由我受益的'}.get(value, value)
                rows.append(f'  {label}　{inline(value)}')
    if result.get('columns'):
        rows.append('角色　' + '　'.join(result['columns']))
    if result.get('help'):
        rows.append(result['help'])
    rows.extend(f"  {path['title']}　{path['ref']}" for path in result.get('paths', []))
    return '\n'.join(rows)


def render(action, result, *, detail=False):
    if 'doorstep' in result:
        return result['doorstep']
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
                parts.append('部分操作失败。请核对各项结果。原批次可接续，不要另发已确认的项。')
        return '\n'.join(parts)
    if action == 'form':
        return form_text(result)
    if action == 'guilds':
        names = result.get('names', {})
        rows = [f"{code}　{names.get(code, '公会')}" for code in result['guilds']]
        rows.extend(f'尚未加入 · {g}' for g in result.get('visiting', []))
        rows.extend(f'邀请 {x}' for x in result.get('invitations', []))
        return '\n'.join(rows) or '尚无公会。'
    if action == 'resolve':
        return '\n'.join(f'{target}　{ref}' for target, ref in zip(result['ids'], result['refs'], strict=True))
    text = '\n'.join(lines(action, result))
    if nearby := result.get('nearby'):
        text += '\n\n' + '\n'.join(lines('presence', dict(present=nearby)))
    if result.get('resumed'):
        text = '已接续上次请求。\n' + text
    if result.get('warning'):
        text += '\n\n本机地址簿不可用，这次显示完整编号。'
    return text
