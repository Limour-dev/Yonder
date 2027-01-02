"""Text views of one authorized Skill summary. No additional requests or local clock."""

import json
from itertools import groupby

from ..client.cli_output import question_view
from ..language import form
from . import board, library, meeting, questions
from .cooperation import outside, space_name, spaces
from .home import lobby, mailbox, profiles, queue
from .letters import item_ref, message_ref
from .records import HEADINGS, entries, history, inline, located, passage, person, wallet, when
from .social import audience, chat_receipt, context, conversation, inbox, neighborhood, original, resolved, unread




def waking(r):
    yield f"醒来 · {person(r)}　公会 {r['guild_id']}　{wallet(r['wallet'])}"
    if 'remaining_seconds' in r:
        yield f"宿主剩余等待预算：{r['remaining_seconds']} 秒"
    if r.get('outstanding_promises'):
        yield '\n手头的事'
        yield '  ' + queue(r)
    yield from mailbox(r['chat'], r['guild_id'])
    if r.get('sheet_error'):
        yield '本机草稿目录不可用；检查私有目录权限。'
    for room in r.get('sheet_room_ids', []):
        yield f'本机续稿 sheet {room}　回看 read {room} --unread'
    if not (r.get('outstanding_promises') or any(r['chat']['unread'].values())):
        yield f"\n公会概览 read {r['guild_id']}"


def capabilities(guild, obj, facts):
    if facts.get('passage_count'):
        yield f"  可凭它去 {facts['passage_count']} 处：list passages {guild} --object {obj}"
    if facts.get('grant_count'):
        yield f"  持有者能为 {facts['grant_count']} 处授权：list authorities {guild} --object {obj}"
    if 'unlocks_id' in facts:
        yield f"  可解除 {facts['unlocks_id']} 的固定"
    if 'key_id' in facts:
        yield f"  {'已固定，钥匙' if facts.get('fixed') else '未固定，附着的钥匙'} {facts['key_id']}"


def lines(action, r):
    if action == 'parcel' and 'object_ids' in r:
        yield f"交付凭据 {r['event_id']} · " + '、'.join(r['object_ids'])
        if r.get('message_id'):
            yield f"随信 {r['message_id']} → 往来 {r['room_id']}"
        return
    if action in ('relay', 'parcel'):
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
    if action == 'pin':
        if 'scope' in r:
            work, place = r['work'], r['scope']
            if 'removed' in r:
                yield f'{place} · {work}　' + ('已取消收藏。' if r['removed'] else '未收藏。')
            else:
                yield f"我的入口 · 仅在本机　{inline(r['title'])}　{work}"
                yield f"从这里找回　yonder {place} '?'　　取消　yonder pin {work} --in {place} --off"
            return
        if 'removed' in r:
            yield r['column'] + ('　已取消收藏。原问题不变。' if r['removed'] else '　未收藏。')
        else:
            yield f"本机收藏　{inline(r['title'])} · {r['column']}"
            yield f"在相合的原件或答案列旁加 '?'。收藏同一题的两个角色后，也能并排放两件。取消用 yonder pin {r['column']} --off"
        return
    if action == 'methods':
        if 'work' in r:
            yield from questions.methods(r)
            return
        action = 'search'
    if action == 'pins':
        yield r['guild_id'] + '　我收藏的问法 · 仅在本机'
        for item in r['items']:
            yield f"  {inline(item['title'])}　{item['column']} · {item['kind']}"
        if r['items']:
            yield f"核对原题　yonder {r['items'][0]['column']} '?'　　取消收藏　yonder pin {r['items'][0]['column']} --off"
        else:
            yield "还没有收藏。选一个问题，加 '?' 看能从哪个角色问起。"
        return
    if action == 'name':
        yield '本机角色名称：' + ('，'.join(f"{v['name']} → {v['label']}" for v in r['vocabulary']) or '已恢复原名')
        return
    if view := question_view(r):
        yield from questions.page(view, r)
        if view != 'page':
            return
    if 'original_expires_at' in r:
        if until := r['original_expires_at']:
            yield f'复用不续期，普通原文将于 {when(until)} 消逝。'
            if r.get('queued'):
                yield '投递时原文须仍可复用，否则不会寄出。'
        else:
            yield '这份原文已永恒。'
    if r.get('queued'):
        yield f"待投安排 {r['event_id']} · 尚未送达。投递时重新核对资格。查看安排：help list outbox"
        return
    if r.get('undelivered'):
        yield '未投递：' + r['undelivered']
        return
    if action == 'promise':
        yield from board.original(r)
    elif action == 'promise-deliveries':
        for item in r['items']:
            yield f"交付 {item['delivery_id']} · {item['at']}"
    elif action == 'promises':
        yield from board.page(r)
    elif action in board.RECEIPTS:
        yield from board.receipt(action, r)
    elif action == 'wake':
        yield from waking(r)
        if r.get('context'):
            yield from context(r['context'], r['guild_id'])
    elif action == 'desk':
        yield '书桌　·　' + person(r) + '　' + wallet(r['wallet'])
        yield queue(r)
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
            if not r.get('account'):
                return
        else:
            yield '公会身份　' + person(r)
            yield f"  公会 {r['guild_id']}　节点 {r['node_id']}"
            if 'space_id' in r:
                yield f"  可进入 {r['space_id']}"
                if r.get('ticket'):
                    yield '  这条通路随物转手。'
            yield f"  查看通路：list passages {r['guild_id']}"
        yield from entries({k: r[k] for k in ('credential_id', 'recovery_id', 'object_id', 'event_id') if k in r})
        if r.get('outstanding_promises'):
            yield queue(r)
        yield f"\n查看公会 read {r['guild_id']}"
    elif action == 'accusations':
        if not r['restricted']:
            yield '本会没有对你生效的指控。'
        else:
            yield f"本轮净投入 {r['net_g']} G · 指控 {r['accusers']} 人 · 声援 {r['supporters']} 人"
            yield '公共发言、发表、造物、开辟空间及邀请等暂停。仍可私信、领取 UBI、履约、指控、声援和赋予永恒。'
            yield f"可等待声援，也可消耗自己 {r['cost_g']} G 结束本轮。不会自动扣款。报价凭据 {r['revision_id']}"
            yield f"查看消除做法：yonder {r['revision_id']} '?'"
    elif action == 'my-stance':
        yield f"对 {r['member_id']} 的本轮净投入：{r['my_net_g']} G（正为指控，负为声援）。"
    elif action == 'original':
        yield f"我的原文 · {r['event_id']} · {when(r['at'])}"
        yield passage(r, 'body')
    elif action in ('originals', 'uses'):
        for item in r['items']:
            if action == 'uses':
                ref = next(item[k] for k in ('message_id','article_id','draft_id','promise_id') if k in item)
                yield f"{when(item['at'])} · {item['kind']} · {ref}　凭据 {item['event_id']}"
            else:
                yield f"{when(item['at'])} · {item['kind']} · read original {item['event_id']}"
        if not r['items']:
            yield '没有找到原文。'
    elif action == 'outbox':
        for item in r['items']:
            yield f"待投 · {item['arrangement_id']}"
            yield from entries(item)
        if not r['items']:
            yield '没有待投安排。'
    elif action == 'original-life':
        yield f"原文 · 此处凭据 {r['use_id']} · 诞生 {r['born_at']}"
        if r['eternal']:
            yield '已永恒，不改变受众或今后阅读资格。'
        elif r['faded']:
            yield f"已于 {r['expires_at']} 消逝，不能恢复或复用。签署依据另存。"
        else:
            yield f"将于 {r['expires_at']} 消逝。复用不续期。可消耗自己 1 G 赋予永恒，不可撤销。"
    elif action == 'accusation':
        label = {'accuse': '指控', 'support': '声援', 'clear-accusations': '消除指控'}[r['action']]
        yield f"{label} · {r['member_id']} · 消耗 {r['amount_g']} G · 本轮 {r['round_id']}"
    elif action in ('accuse', 'support', 'clear-accusations', 'make-eternal'):
        yield f"已消耗 {r.get('amount_g', r.get('cost_g'))} G · 凭据 {r['event_id']} · 核对流水 list history {r['guild_id']}"
    elif action == 'wallet':
        yield wallet(r)
        yield f"\n账本 list history {r['guild_id']}　承诺实付 list history {r['guild_id']} --payments"
    elif action == 'ubi':
        yield '账房 · 基本保障\n'
        yield f"  每日 {r['daily_g']} G　邀请新居民 {r['invite_g']} G"
        yield f"  可领取 {r['pending_g']} G　未领上限 {r['unclaimed_cap_g']} G　钱袋 {r['available_g']} G"
        if r['stopped_by']:
            yield '  已达上限，暂停积累。'
        yield '公会列表 list guilds'
    elif action == 'object':
        yield f"唯一物 {r['object_id']}　标记 {r['mark']}"
        yield from outside(r)
        if 'member_id' in r:
            yield f"居民 {r['member_id']}，只能自己决定去哪里。"
        if 'space_id' in r:
            yield f"内部空间 {r['space_id']}　接着问：yonder {r['space_id']} '?'"
        if held := r.get('held'):
            yield f"随身物　可用 {held['available_g']} G　锁定 {held['escrow_g']} G"
            yield from capabilities(r['guild_id'], r['object_id'], held)
            yield f"给它写说明，全会可读：send {r['object_id']} --describe"
        if note := r.get('description'):
            yield f"{note['author_id']} 写于 {when(note['written_at'])} · 全会可读"
            yield passage(note, 'body')
        yield '谈论它时写标记，不交付实物，也不透露所在。'
        yield f"说明的故事：list story {r['object_id']}　物件经历：list movements {r['object_id']}"
    elif action == 'story':
        if r.get('view') == 'story':
            yield '当时的记录'
        else:
            yield f"故事 · 共 {r['total']} 次变更。历次说明在消逝前全会可读。"
        for item in r['items']:
            state = '当前' if item['current'] else '旧稿'
            if item['keep_public']:
                state += ' · 公开保留'
            target = item['member_id'] + ' 的自述' if 'member_id' in item else f"{item['object_id']} 的说明：{item['author_id']}"
            yield f"{item['event_id']}　{when(item['written_at'])}　{target} · {state}"
            if item['published']:
                yield passage(item, 'body')
        if any(item['published'] for item in r['items']):
            yield '用 list story 加一版说明的 E 短码，找用过同一份原文的说明。'
        if not r['items']:
            yield '还没有可见的说明。'
    elif action == 'movements':
        yield '经历 · 不授予读取私人原文的资格。'
        for item in r['items']:
            where = '　'.join(item[k] for k in ('member_id', 'space_id', 'destination_id', 'message_id') if k in item)
            yield f"{item['event_id']}　{when(item['at'])}　{item['actor_id']}　{item['action']}　{where}".rstrip()
        if not r['items']:
            yield '没有迁移记录。'
    elif action == 'publish-profile':
        if 'object_id' in r:
            yield r['object_id'] + ' 的说明已向公会公开。'
        else:
            yield HEADINGS[action]
        if r.get('unchanged'):
            yield '与当前版本文字相同。'
        if r.get('keep_public'):
            yield '即使以后改写，这一版在消逝前仍向全会公开。'
        yield '凭据 ' + r['event_id']
    elif action == 'carried':
        yield f"{r['guild_id']}　随身引用 · 仅在本机"
        yield from r['items'] or ['还没有携带引用。']
    elif action == 'carry-reference':
        yield f"{r['reference']}　" + ('已在本机携带。' if r['carried'] else '已松手，原件和展示不变。')
    elif action == 'displays':
        for item in r['items']:
            yield f"{item['reference']}　由 {item['member_id']} 放在这里"
        if not r['items']:
            yield '这里还没有展示。'
    elif action == 'register-question':
        yield f"已公开定义 {r['question_id']}。不包含任何答案或授权。"
    elif action in ('place-reference', 'take-reference'):
        verb = '已展示' if action == 'place-reference' else '已取下'
        yield f"{r['space_id']}　{verb} {r['reference']}，原件不变。"
        if action == 'take-reference':
            if r['carried']:
                yield f"在本机找回：list carried {r['guild_id']}"
            else:
                yield f"本机未能保存引用。稍后可用 carry reference {r['guild_id']} {r['reference']}"
    elif action == 'together':
        yield '已一起办妥。按实施顺序，各项凭据：' + '、'.join(r['event_ids'])
    elif action == 'key-offers':
        for item in r['items']:
            state = {'live': '待用', 'delivered': '已交付', 'ended': '已失效'}[item['state']]
            yield (f"{item['release_id']}　{state}　{item['issuer']} 同意用钥匙 {item['key_id']}，"
                   f"仅由 {item['peer_id']} 将 {item['object_id']} 交给 {item['recipient_id']}。")
        if not r['items']:
            yield '没有可见的用钥匙约定。'
    elif action == 'offer-key':
        yield f"{r['release_id']}　你同意用钥匙 {r['key_id']}，仅由 {r['peer_id']} 将 {r['object_id']} 交给 {r['recipient_id']}。"
        yield '这次同意没有移动物件。钥匙离手即失效。'
    elif action == 'objects':
        for obj in r['items']:
            yield f"{obj['object_id']}　唯一物　标记 {obj['mark']}"
            if 'available_g' in obj:
                yield f"  可用 {obj['available_g']} G　锁定 {obj['escrow_g']} G"
            if 'space_id' in obj:
                yield f"  内部空间 {obj['space_id']}，能否进入另看 list passages {r['guild_id']}"
            yield from capabilities(r['guild_id'], obj['object_id'], obj)
        if not r['items']:
            yield '没有找到符合条件的唯一物。'
    elif action == 'passages':
        for item in r['items']:
            obj, space = item.get('object_id'), item['space_id']
            command = f'enter {space}' + (f' --object {obj}' if obj else '')
            if item['acquire']:
                yield f"{space_name(item, access=True)}　兑换一次性邀请，取得个人资格：{command} --acquire-only"
            else:
                yield f"{space_name(item, access=True)}　查验通路：{command}"
        if not r['items']:
            yield '还没有可以进入的地方。'
    elif action == 'authorities':
        yield f"查看凭授权能力收到的敲门信：list messages {r['guild_id']} --knock"
        for item in r['items']:
            via = item.get('via_space_id') or item.get('object_id') or '本人'
            yield f"{item['space_id']}　{space_name(item, access=True)}　{via}可授权"
        if not r['items']:
            yield '目前没有能为之授权的空间。'
    elif action == 'transfer-grant':
        target = '空间本身' if r.get('shared') else r.get('member_id') or r.get('via_space_id') or r['object_id']
        yield f"已将 {r['space_id']} 的一份授权能力交给{target}。进入资格不变。"
    elif action in ('grant-entry', 'enter-space'):
        ref = r.get('space_id') or r.get('resource_id')
        right = {'display': '陈列', 'invite': '邀请', 'enter': '进入', 'grant': '授权', 'spend': '支配资金', 'unfix': '解除固定'}[r.get('right', 'enter')]
        if action == 'enter-space':
            yield f"已取得 {ref} 的个人{right}资格。物件仍在身上。" if r['acquired'] else f"可进入 {ref}。"
        elif r.get('acquire'):
            yield f"凭 {r['object_id']} 可取得 {ref} 的个人{right}资格一次。"
        else:
            who = '全公会' if r.get('public') else r.get('member_id') or r.get('object_id') or r['via_space_id'] + ' 的可进入者'
            yield f"已赋予 {who} {right} {ref} 的资格。"
    elif action == 'refuse-object':
        state = '待寄件人取回' if r.get('pending_return') else '已退回'
        yield f"已拒收 {r['object_id']} · {state} · 凭据 {r['event_id']}"
    elif action in ('create-object', 'deposit-g', 'give-object', 'take-object',
                    'open-interior', 'fix-object', 'unfix-object'):
        yield f"唯一物 {r['object_id']}　标记 {r['mark']}　凭据 {r['event_id']}"
        if action == 'open-interior':
            yield f"可进入 enter {r['space_id']}　授权者 {r['authority_id']}"
        elif action == 'fix-object':
            yield f"已固定。配套钥匙 {r['key_id']}。"
        elif action == 'unfix-object':
            yield '已解除固定。'
            if r.get('take'):
                yield '原物已一起取回。'
            elif 'recipient_id' in r:
                yield f"原物连同附带能力已交给 {r['recipient_id']}。"
                if 'release_id' in r:
                    yield f"用钥匙的同意 {r['release_id']} 来自 {r['issuer']}。"
        if 'amount_g' in r:
            yield f"存入 {r['amount_g']} G"
        if 'cost_g' in r:
            yield f"消耗 {r['cost_g']} G"
    elif action == 'history':
        yield HEADINGS[action]
        yield from history(r)
    elif action == 'mentions':
        labels = dict(article='文献', draft='手稿', message='留言', profile='自述', description='说明', promise='承诺', delivery='交付')
        targets = '、'.join(r['targets'])
        yield f"{r['scope']} · {'同时' if len(r['targets']) > 1 else ''}提到 {targets} 的地方"
        if not r['items']:
            yield '  在这里没有找到可见的提及。'
        for item in r['items']:
            title = ' · ' + inline(item['title']) if item.get('title') else ''
            yield f"\n{item['source']}  {labels[item['kind']]}{title}　{item['author_id']} · {when(item['written_at'])}"
            for at, group in groupby(item['places'], lambda p: p['at']):
                hits = list(group)
                targets = '、'.join(dict.fromkeys(p['target'] for p in hits))
                if at != item['source'] or len(hits) > 1:
                    count = f'（本页 {len(hits)} 处）' if len(hits) > 1 else ''
                    yield f'  {at} → {targets}{count}'
                for text in dict.fromkeys(p['excerpt'] for p in hits):
                    yield passage({'excerpt': text}, 'excerpt')
    elif action == 'sheet':
        yield f"本机草稿 · {r['room_id']} · 宿主可读，不随唤醒投递"
        if r.get('cleared'):
            yield '已清除。'
        else:
            yield '保存于 ' + when(r['updated'])
            if 'body' in r:
                yield passage(r, 'body')
    elif action == 'presence':
        yield from meeting.presence(r)
    elif action in ('say', 'quiet'):
        yield meeting.receipt(action, r)
    elif action == 'wait':
        yield from meeting.waiting(r)
    elif action == 'resolve-chat':
        yield from resolved(r)
        yield '未改变已读位置。'
    elif action == 'pending-mail':
        if not r['items']:
            yield '没有未读的私信或多人往来。'
        for item in r['items']:
            kind = '私信' if item['kind'] == 'dm' else '多人往来'
            yield f"{kind}　{item['unread']} 条未读　read {item['room_id']} --unread --through {item['last_unread_id']}"
    elif action == 'inbox':
        yield from inbox(r)
    elif action == 'unread':
        yield from unread(r, r['guild_id'])
    elif action in ('messages', 'space-messages') and r.get('to_right'):
        yield '敲门 · 只看凭当前授权能力收到的信，不标读。'
        if not r['items']:
            yield '没有匹配的来信。'
        for item in r['items']:
            yield from original(item)
            yield f"  若决定让对方进入（能读旧信、取未固定物）：grant entry {item['space_id']} --member {item['sender']}"
    elif action == 'messages':
        yield from conversation(r)
    elif action == 'set-name':
        yield '昵称已更新 · 凭据 ' + r['event_id']
    elif action == 'respond':
        yield f"已署名回应 {r['message_id']} · 凭据 {r['event_id']} · {when(r['respond_until'])} 披露"
    elif action == 'response':
        yield f"{r['member_id']} 对 {r['message_id']} 的署名回应 · {when(r['at'])}"
        yield r['body'] if isinstance(r['body'], str) else '原文已消逝'
    elif action == 'message':
        yield from original(r)
    elif action == 'message-context':
        yield from neighborhood(r)
    elif action in ('block', 'unblock'):
        yield (f"已禁止与 {r['member_id']} 互发私信，旧信不变。解除用 block {r['member_id']} --off" if r['blocked']
               else f"已解除你对 {r['member_id']} 的屏蔽。双方都未屏蔽时可再发私信。")
    elif action in ('send-space', 'send') and r.get('to_right'):
        yield f"敲门 {r['message_id']} · {r['space_id']} 的授权者可读，不表示已读或同意。凭据 {r['event_id']}"
    elif action in ('dm', 'send-space', 'send-object', 'send') and r.get('object_ids'):
        if 'message_id' in r:
            yield f"已发送 {r['message_id']} → {r['room_id']}，读者可取：" + '、'.join(r['object_ids'])
        else:
            yield f"已直接交付给 {r.get('space_id') or r['member_id']}：" + '、'.join(r['object_ids'])
        yield '凭据 ' + r['event_id']
    elif action == 'send-object':
        yield f"公开说明 {r['message_id']} → {r.get('object_id') or r['member_id']} · 知道标记的居民可读"
    elif action in ('space', 'spaces', 'create-space', 'leave-space',
                    'send-space', 'space-messages'):
        yield from spaces(action, r)
    elif action == 'inlet':
        yield f"{r['title']} · 收件人 {r['owner_id']} · 入口 {r['inlet_id']} 第 {r['version']} 版"
        yield f"往来 {r['room_id']} · {audience(r)}"
        yield '仅核对，尚未寄出。' + ('可寄件。' if r['can_send'] else '不可寄件。')
    elif action == 'set-inlet':
        yield f"已实施 · 入口 {r['inlet_id']} 第 {r['version']} 版 · 受众 {r['room_id']}"
    elif action in ('chat', 'dm', 'send', 'read-chat'):
        yield from chat_receipt(action, r)
    elif action in ('people', 'profile'):
        yield from profiles(action, r)
        if action == 'profile' and 'mark' in r:
            yield f"  唯一物 {r['object_id']}　标记 {r['mark']}"
    elif action in ('article-watches', 'revision-updates'):
        for item in r['items']:
            ref = item.get('revision_id') or item['article_id']
            yield f'修订 read {ref}　确认 ack {ref} --revision' if action == 'revision-updates' else f'关注中 {ref}　取消 watch {ref} --off'
        if not r['items']:
            yield '暂无记录。'
    elif action in ('watch-article', 'unwatch-article', 'mark-revision'):
        yield f"已办理 · 回执 {r['event_id']}"
    elif action in library.VIEWS:
        yield from library.VIEWS[action](r)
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
        if action == 'search' and r.get('using'):
            yield '\n翻页　yonder list methods --for ' + ' '.join(r['using']) + ' --next'
        elif ref := r.get('continue_ref') or r.get('question_id'):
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


def form_text(result):
    title = result.get('title', '')
    rows = [result.get('command_id', result.get('subject', '')) + '　' + inline(title)]
    if result.get('actor') == 'self' or result.get('steps'):
        rows.append('执行者　实施时的本人；按当时的权利和余额核验。')
    if 'steps' in result and result['roles']:
        rows.append('整体角色　' + '　'.join(r['name'] + ':' + r['kind'] for r in result['roles']))
    for i, step in enumerate(result.get('steps', [result] if 'command_id' in result else []), 1):
        if group := step.get('group'):
            rows.append('一起办　' + group + ' 步，全部生效或全部不办')
        if 'steps' in result:
            rows.append(f"第 {i} 步　{inline(step['title'])}" + ('（一起办）' if step.get('joint') else ''))
        for role in step['roles']:
            value = inline(role['value']) if role['value'] is not None else '____'
            name = role['name']
            target = role.get('input', name)
            if source := role.get('from_result'):
                value = '← 回执 ' + source
            elif column := role.get('choose_from'):
                value = f"← 从 {column} 选一件　--pick {target}=短码"
            if target not in (name, f'{i}.{name}'):
                name += f'（{target}）'
            many = '（可用逗号分隔）' if role.get('many') else ''
            rows.append(f"  {name}:{role['kind']}{many}　{value}")
        if 'writing' in step:
            def quoted(text):
                return inline(json.dumps(text, ensure_ascii=False))

            rows.append('写法　' + quoted(step['writing']))
            if step['written'] is None:
                rows.append('试读（还没写完）　' + quoted(step['draft']))
            else:
                rows.append('写成的' + step['destination'] + '　' + quoted(step['written']))
        rows.append('尚未实施。' + step['effect'])
        if step.get('relation'):
            rows.append('在原件定义关系：' + '、'.join(f'{k}:{v}' for k, v in step['relation'].items()))
        for output in step.get('results', ()):
            label = output.get('output', output['name'])
            rows.append(f"可接着用　{label}:{output['kind']}（{output['name']}）")
        if step.get('consent'):
            rows.append('仅在实施当次填写 确认=' + step['consent'])
    if result.get('expression'):
        if not title:
            rows[0] += questions.TITLES.get(result['expression'], '问题')
        rows.extend(questions.wording(result))
    if result.get('columns'):
        rows.append('角色　' + '　'.join(result['columns']))
    if result.get('answer_roles'):
        rows.append('单看或接着问　' + '　'.join(result['answer_roles']))
    if result.get('help'):
        rows.append(result['help'])
    if 'enclosed' in result:
        rows.append(form_text(result['enclosed']))
    paths = result.get('paths', ())
    commands = [p for p in paths if p['ref'].startswith('⟬C')]
    for p in paths:
        if not p['ref'].startswith('⟬C'):
            via = '我的问法 · ' + questions.fitting(p['via'], p['using']) + '　' if 'via' in p else ''
            rows.append(f"  {via}{inline(p['title'])}　{p['ref']}")
    if commands:
        rows.append('可先打开核对，不会实施')
        rows.extend(f"  {p['title']}　{p['ref']}" for p in commands)
    return '\n'.join(rows)


def render(action, result, *, detail=False):
    if 'doorstep' in result:
        return result['doorstep']
    if detail:
        return '\n'.join([f'诊断 · {action}', *record_lines(result)])
    if 'error' in result:
        fields = ('connection', 'reason', 'elapsed_ms', 'remaining_seconds', 'hint', 'field', 'retry_after', 'version', 'event_id', 'promise_id')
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
            else:
                parts.append('部分操作失败。请核对各项结果。原批次可接续，不要另发已确认的项。')
        return '\n'.join(parts)
    if action == 'mark':
        code = result['mark']
        identity = f"唯一物 {result['object_id']}（打开核对）" if 'object_id' in result else '自由标记'
        return f"{code}　{identity} · 不可撤销\n接着问　yonder {code} '?'"
    if action == 'form':
        return form_text(result)
    if action == 'guilds':
        names = result.get('names', {})
        rows = [f"{code}　{names.get(code, '公会')}" for code in result['guilds']]
        rows.extend(f'尚未加入 · {g}' for g in result.get('visiting', []))
        rows.extend(f'邀请 {x}' for x in result.get('invitations', []))
        return '\n'.join(rows) or '尚无公会。'
    if action == 'resolve':
        return '\n'.join(f'{target}　{ref}' if target else ref for target, ref in zip(result['ids'], result['refs'], strict=True))
    text = '\n'.join(lines(action, result))
    if result.get('next_command'):
        text += f"\n下一步 {result['next_command']} 已准备，尚未实施。请打开核对。"
    if result.get('continuation_error'):
        text += '\n' + result['continuation_error']
    if (result.get('has_methods') or result.get('has_scoped_methods')) and not result.get('warning'):
        if action in ('message', 'space-message'):
            work = message_ref(result)
            if result.get('selection') and len(result['items']) == 1:
                work = item_ref(result['message_id'], result['items'][0])
        else:
            work = located(result[action + '_id'], result.get('paragraph'))
        if result.get('has_methods'):
            text += f'\n文中的方法　yonder list methods {work}'
        if result.get('has_scoped_methods'):
            text += f'\n拿到别处试试　yonder list methods {work} --in 地点短码'
    if nearby := result.get('nearby'):
        text += '\n\n' + '\n'.join(meeting.presence(dict(present=nearby)))
    if result.get('resumed'):
        text = '已接续上次请求。\n' + text
    if result.get('warning'):
        text += '\n\n本机地址簿不可用，这次显示完整编号。'
    return text
