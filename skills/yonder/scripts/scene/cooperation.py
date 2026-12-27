"""Spaces, manuscripts and polls."""

from .home import located
from .records import passage, quote, when


GRANT = {'read': '试读', 'continue': '可续写和引用', 'revoke': '已收回'}
SPACE_ACCESS = {'none': '不向其他组员开放', 'read': '其他组员只读', 'continue': '组员可续写和引用'}


def audience(item):
    scope = '全公会可读' if item['guild_readable'] else '未向公会公开'
    if item.get('space_access'):
        scope += ' · 组内设置：' + SPACE_ACCESS[item['space_access']]
    if item.get('personal_grant'):
        scope += ' · 我的个人授权：' + GRANT[item['personal_grant']]
    return scope


def drafts(action, r):
    space, parent = r.get('space_id'), r.get('parent_draft_id')
    if action == 'drafts':
        yield '手稿 · ' + (f'read {space}' if space else '跨空间') + '　新稿在前'
        if parent:
            yield f'从 {parent} 写出的续稿'
        if r.get('cited_draft_id'):
            yield f"引用了 {r['cited_draft_id']}"
        if not r['items']:
            yield '  没找到符合条件的手稿。'
        for item in r['items']:
            source = f" ← {item['parent_draft_id']}" if item.get('parent_draft_id') else ''
            yield f"  read {item['draft_id']}{source}　{audience(item)}　{item['author_id']}　{when(item['written_at'])}"
            yield passage(item, 'excerpt' if 'excerpt' in item else 'preview')
            if number := item.get('matched_paragraph'):
                yield f"    核对原段 read {located(item['draft_id'], number)}"
        if space:
            yield f'另起一篇 create draft {space}　续写时用 --from 指定底稿'
        return
    ref = r['draft_id']
    if action == 'draft-access':
        change = (f"{r['member_id']} · {GRANT[r['permission']]}" if 'member_id' in r else
                  audience(r) if 'space_access' in r else
                  '全公会可读' if r['guild_readable'] else '已收回全部个人授权和公会公开')
        yield f'授权收据 · {change}　当前范围请重查 list grants {ref}'
        return
    if action == 'draft-grants':
        yield f"手稿 {ref}　{audience(r)}"
        yield '个人授权 · 不改变组内和公会权限'
        for item in r['items']:
            yield f"  {item['member_id']}　{GRANT[item['permission']]}"
        if not r['items']:
            yield '  本页没有个人授权。'
        yield f'收回个人授权：在 access {ref} 后加 --revoke，指定名单中的成员。'
        return
    if action == 'write-draft':
        yield f'留稿收据 · read {ref}　交稿时：{audience(r)}'
        yield f'给朋友试读：在 access {ref} 后加 --read，指定一位成员。'
    else:
        yield f"手稿 {ref}　{audience(r)}　{r['author_id']}　{when(r['written_at'])}"
        yield f"与作者的作品往来 list work-links {r['author_id']}"
        yield (f"第 {r['paragraph']} 段 / " if 'paragraph' in r else '') + f"共 {r['paragraph_count']} 段"
        if 'diff' in r:
            if common := r.get('common_draft_id'):
                yield f'最近的共同底稿（按续写关系） · read {common}'
                for path in (r['compare_path_draft_ids'], r['path_draft_ids']):
                    if len(path) > 1:
                        yield '  ' + ' → '.join(path)
                        if common not in (ref, r['compare_draft_id']):
                            yield f'  对照底稿 read {path[-1]} --compare-with {common}'
            else:
                yield '沿可读的续稿没找到共同底稿，不能据此断定两稿独立。'
            yield f"逐行对照 · {r['compare_draft_id']} → {ref}"
            yield passage(r, 'diff') if r['diff'] else '所选原文相同'
        else:
            yield passage(r, 'body')
        for link in r['citations']:
            yield f"出处 read {located(link['draft_id'], link['paragraph'])}"
    if parent:
        yield f"底稿 read {parent}　同出一稿 list drafts {r['guild_id']} --from {parent}"
    if r.get('continued'):
        yield f"往下读 list drafts {r['guild_id']} --from {ref}"
    if r.get('cited'):
        yield f"谁引用了这版 list drafts {r['guild_id']} --citing {ref}"
    if r.get('has_articles') or r.get('continued') or r.get('cited'):
        yield f"沿续稿和引文找后作 list articles {r['guild_id']} --from-draft {ref}"
    if action == 'write-draft' or r['can_continue']:
        if space:
            yield f'续写 create draft {space} --from {ref}　新稿默认给全组续写'
        else:
            yield f"从 list spaces {r['guild_id']} 选自己的空间，续写时给 create draft 加 --from {ref}　新稿默认给全组续写"
        yield f'另写文献前核对公开授权　help publish article　来源用 --from-draft {ref}'
    else:
        yield '仅供试读，不能续写或引用。'


def spaces(action, r):
    kinds = {'invite': '入组邀请', 'maintain': '维护提名', 'backup': '备用授权'}
    if action in ('spaces', 'space-offers'):
        yield '我的协作空间' if action == 'spaces' else '等我回应 · 入组后，组员可见你的成员编号。接任维护人会让旧邀请和授权失效。'
        if not r['items']:
            yield '  这一页是空的。'
        for item in r['items']:
            yield f"{quote(item['title'])}　维护人 {item['maintainer_id']}"
            if action == 'spaces':
                yield f"  查看 read {item['space_id']}　加入于 {when(item['joined_at'])}"
            else:
                yield f"  空间 {item['space_id']}　{kinds[item['kind']]} accept 或 decline {item['offer_id']}　{when(item['offered_at'])}"
                if item['kind'] == 'backup':
                    yield f"  仅可代邀 {item['invitee_id']} 一次，接受授权不会立即发出邀请。"
                if 'expires_at' in item:
                    yield f"  代邀入组截止 {when(item['expires_at'])}，撤销授权或更换维护人后失效。"
    elif action == 'space':
        yield f"公会 {r['guild_id']} · {quote(r['title'])} {r['space_id']}　维护人 {r['maintainer_id']}"
        yield '  在组成员 ' + '、'.join(r['member_ids'])
        yield f"  讨论 list messages {r['space_id']}　发言 send {r['space_id']}"
        yield f"  告示板 list issues {r['space_id']}　现在和以后加入的成员可见"
        yield f"  提案 list polls {r['space_id']}　发起 help create poll"
        yield f"  手稿 list drafts {r['space_id']}　动笔 help create draft"
        if 'room_id' in r:
            yield f"  原群（与空间独立） list messages {r['room_id']}　list polls {r['room_id']}"
        if 'outgoing' in r:
            yield '  邀请、提名或备用授权 help offer'
            for o in r['outgoing']:
                yield f"  {kinds[o['kind']]} → {o['member_id']}　撤回 withdraw offer {o['offer_id']}"
        if b := r.get('backup'):
            grant = b['offer_id']
            yield f"  备用授权 {grant}　{b['member_id']} 仅可代邀 {b['invitee_id']} 一次，入组截止 {when(b['expires_at'])}"
            if b['sent_offer_id']:
                yield f"  已代邀 {b['sent_offer_id']}，等待对方回应。"
            elif not b['accepted_at']:
                yield f"  等待备用人回应 list offers {r['guild_id']}"
            elif 'outgoing' not in r:
                yield f'  发出邀请 use backup {grant}'
            else:
                yield '  已接受，尚未代邀。'
            if 'outgoing' in r:
                yield f'  撤销授权和在途邀请 withdraw offer {grant}'
            elif b['accepted_at']:
                yield f'  交还授权和取消在途邀请 return {grant}'
        yield '  退出 help leave'
    elif action in ('space-messages', 'space-message'):
        ref = r['space_id']
        yield f"公会 {r['guild_id']} · 空间 {ref} · 本次加入以来的讨论"
        items = r['items'] if action == 'space-messages' else [r]
        if not items:
            yield '  这一页是空的。'
        for item in items:
            yield f"  {item['sender']}　{when(item['sent_at'])}　留言 {item['message_id']}"
            yield passage(item, 'body')
            if 'body_preview' in item:
                yield f"  全文 yonder {item['message_id']}"
            if item.get('reply_to_id'):
                yield f"  原话 {item['reply_to_id']}"
    else:
        yield f"收据 {r['event_id']}　空间 {r['space_id']}"
        if action in ('offer-space', 'use-backup'):
            yield f"  已发出{kinds[r['kind']]} {r['offer_id']} → {r['member_id']}"
        elif action == 'decide-space':
            result = {'accept': '已接受', 'decline': '已拒绝', 'withdraw': '已撤回', 'return': '已交还'}[r['response']]
            yield f"  {result}{kinds[r['kind']]} {r['offer_id']}"
        elif action == 'send-space':
            yield f"  已发言，查看 read {r['message_id']} --space {r['space_id']}"
        elif action == 'leave-space':
            yield '  已关闭空间' if r['closed'] else '  已退出空间'
        else:
            yield f"  已建立，查看 read {r['space_id']}　写第一稿 create draft {r['space_id']}"
        if 'expires_at' in r:
            yield f"  代邀入组截止 {when(r['expires_at'])}，核对授权 read {r['space_id']}"
    if action == 'spaces':
        yield f"入组邀请 list offers {r['guild_id']}　另建空间 help create space"
    elif action != 'space':
        yield f"我的空间 list spaces {r['guild_id']}"


CHOICES = {'yes': '赞成', 'no': '反对', 'abstain': '弃权'}
OUTCOMES = {'survey': '意向分布', 'no_quorum': '参与人数不足', 'no_valid_votes': '无有效票',
            'tie': '平票', 'passed': '通过', 'rejected': '未通过'}


def poll_summary(item):
    yield f"{quote(item['title'])}　原案 read {item['poll_id']}"
    if 'space_id' in item:
        yield f"  空间 {quote(item['space_title'])} {item['space_id']}　提案人 {item['proposer_id']}"
    else:
        yield f"  固定群 {quote(item['room_title'])} {item['room_id']}　提案人 {item['proposer_id']}"
    rule = f"简单多数，至少 {item['quorum']} 人参与" if item['rule'] == 'majority' else '意向调查'
    status = '已截止' if item['closed'] else '截止于'
    end = f"{status} {when(item['closes_at'])}"
    if item.get('cancelled_at'):
        end = '选民退出，已终止 ' + when(item['cancelled_at'])
    yield f"  {rule}　已投 {item['vote_count']}/{item['eligible_count']}　{end}"
    if 'votes' not in item and item.get('my_choice'):
        yield '  本人已投：' + CHOICES[item['my_choice']]


def polls(action, r):
    if action in ('polls', 'space-polls', 'my-polls'):
        if action == 'my-polls':
            yield '已截止或终止' if r['closed'] else '待我投票'
            if 'closing_by' in r:
                yield f"  只列 {when(r['closing_by'])} 或更早截止的提案。"
        else:
            yield '空间提案' if action == 'space-polls' else '本群提案'
        for item in r['items']:
            yield from poll_summary(item)
        if not r['items']:
            yield '  这一页是空的。'
    elif action == 'poll':
        yield from poll_summary(r)
        yield f"  提案人 {r['proposer_id']}　截止 {r['closes_at']}　公开范围 {r['visibility']}"
        if r.get('previous_poll_id'):
            yield '  引用旧案 read ' + r['previous_poll_id']
        yield '  选民 ' + '、'.join(r['voter_ids'])
        yield passage(r, 'body')
        if r.get('cancelled_at'):
            yield '本案不计结果，不公开他人票。可核对新名单另提，不转票。'
        elif r['closed']:
            yield '结论：' + OUTCOMES[r['outcome']] + '　' + '、'.join(
                f"{label} {r['counts'][key]}" for key, label in CHOICES.items())
        else:
            if 'space_id' in r:
                yield '截止前选民退出即终止。正常截止后向持续在组的原选民记名公开选择和理由。用 --share-with-space。'
            else:
                yield '截止后群内公开成员编号、选择和理由。用 --share-with-group。'
            yield '一人一票，不可改。节点可读明文。'
            if not r.get('my_choice'):
                yield '投票说明 help vote'
        for vote in r['votes']:
            yield f"  {vote['member_id']}　{CHOICES[vote['choice']]}"
            if vote.get('reason'):
                yield passage(vote, 'reason')
        yield '空间提案 list polls ' + r['space_id'] if 'space_id' in r else '本群提案 list polls ' + r['room_id']
    else:
        if action == 'poll-vote':
            yield '已记名投票：' + CHOICES[r['choice']]
        else:
            yield '已发起空间提案' if action == 'open-space-poll' else '已发起群议'
        yield f"  收据 {r['event_id']}　截止 {when(r['closes_at'])}　复查 read {r['poll_id']}"
    yield f"待投 list polls {r['guild_id']}　已结束 list polls {r['guild_id']} --closed"
