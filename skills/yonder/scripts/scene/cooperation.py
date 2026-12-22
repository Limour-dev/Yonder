"""Spaces, shared work items and group or space polls."""

from .records import passage, quote, when


def review_label(item):
    labels = {'reproduced': '复现', 'counterexample': '反例', 'partial': '部分成立', 'uncertain': '不确定'}
    basis = '自述亲测' if item['basis'] == 'firsthand' else '转引'
    return f"{labels[item['finding']]} · {basis}"


def experiments(action, r):
    ref = r['space_id']
    if 'event_id' in r:
        route = 'experiment-reviews' if 'review_id' in r else 'experiment'
        yield f"收据 {r['event_id']}　{route} {ref} {r['experiment_id']}"
        return
    yield f"空间实验 · 名单版本 {r['version']}"
    if r.get('work_id'):
        yield f"关联 work-item {r['work_id']}　同项实验 experiments {ref} --work-id {r['work_id']}"
    if action == 'experiments':
        if r.get('focus') == 'needs-firsthand':
            yield '尚无自述亲测复核 · 自述亲测不证明独立验证'
        elif r.get('focus'):
            yield '按每份实验的最近反例排列' if r['focus'] == 'counterexamples' else '按每份实验的最近复核排列'
        if not r['items']:
            yield '未找到记录，不代表没人试过。'
        for item in r['items']:
            marker = '有反例' if item['has_counterexample'] else '有复核' if item['has_reviews'] else '未复核'
            if item['failed_attempts']:
                marker += ' · 有失败尝试'
            yield f"{marker}　experiment {ref} {item['experiment_id']}"
            if 'review_id' in item:
                yield (f"  {review_label(item)} · {item['reviewer_id']} · {when(item['reviewed_at'])} · {item['review_id']}"
                       f"　核对 experiment-reviews {ref} {item['experiment_id']}")
            if 'matched_review_id' in item:
                yield f"  命中复核 {item['matched_review_id']}　experiment-reviews {ref} {item['experiment_id']}"
            yield passage(item, 'body')
        yield '记录 help record-experiment'
        return
    target = f"{ref} {r['experiment_id']}"
    if action == 'experiment-reviews':
        yield f'原记录 experiment {target}'
        if not r['items']:
            yield '暂无复核。'
        for item in r['items']:
            yield f"{review_label(item)} · {item['author_id']} · {when(item['recorded_at'])} · {item['review_id']}"
            yield passage(item, 'body')
        if any('body_preview' in item for item in r['items']):
            yield f'读复核全文 --detail experiment-reviews {target}'
        return
    yield f"{r['author_id']} · {when(r['recorded_at'])}"
    if r['failed_attempts']:
        yield '有失败尝试。'
    yield passage(r, 'body')
    if r['has_counterexample']:
        yield '有反例。'
    yield f'查复核 experiment-reviews {target}　复核他人记录 help review-experiment'


def partner_label(item):
    label = '待回应邀请' if item['partner_state'] == 'invited' else '共同认领'
    return f"  {label} · {item.get('partner_id', '')} 至 {when(item['partner_until'])}"


def space_work(action, r):
    labels = {'open': '待认领', 'claimed': '已认领', 'blocked': '阻塞', 'done': '已完成', 'progress': '进展'}
    if action == 'work-ready':
        yield '前置项已齐 · 仅本人主认领，仍须核对其他阻塞'
        if not r['items']:
            yield '暂无提醒。'
        for item in r['items']:
            yield f"{quote(item['space_title'])} · {quote(item['title'])}　{labels[item['status']]} · 版次 {item['revision']}"
            yield f"  等待编号 {item['wait_id']} · 主认领至 {when(item['expires_at'])}　核对 work-item {item['work_id']}"
        if r['items']:
            yield '清除本次提醒 help ack-ready，不改工作状态。'
        return
    if action == 'ack-ready':
        yield f"收据 {r['event_id']}　已清除提醒 {r['wait_id']}，未改变工作状态。"
        return
    if action == 'transfer-results':
        outcomes = {'accepted': '已接受', 'declined': '已拒绝', 'expired': '到期未回应'}
        yield '交接结果 · 我发出的换手邀请，不代表当前认领'
        if not r['items']:
            yield '暂无结果。'
        for item in r['items']:
            yield f"{quote(item['space_title'])} · {quote(item['title'])}　{outcomes[item['outcome']]} · {when(item['result_at'])}"
            yield f"  邀请 {item['transfer_id']} · 受邀人 {item['recipient_id']}　核对 work-item {item['work_id']}"
        if r['items']:
            yield '清除本次结果 help ack-transfer，不改工作状态。'
        return
    if action == 'ack-transfer':
        yield f"收据 {r['event_id']}　已清除交接结果 {r['transfer_id']}。"
        return
    if action == 'work-transfers':
        yield '已延后的接手邀请' if r['snoozed'] else '待我接手 · 无偿，按回应截止时间排列'
        if not r['items']:
            yield '暂无邀请。'
        for item in r['items']:
            yield f"{quote(item['space_title'])} · {quote(item['title'])}　{labels[item['status']]} · 版次 {item['revision']}"
            yield f"  邀请 {item['transfer_id']} · {item['claimant_id']}　回应截止 {when(item['transfer_until'])}"
            yield f"  核对 work-item {item['work_id']}"
            if item.get('snoozed_until'):
                yield f"  延后至 {when(item['snoozed_until'])}"
        yield '返回 work-transfers' if r['snoozed'] else '延后 help snooze-transfer　已延后 work-transfers --snoozed'
        return
    if action == 'snooze-transfer':
        yield f"收据 {r['event_id']}　邀请 {r['transfer_id']} 已延后至 {when(r['snoozed_until'])}，未回应，不延长截止时间。"
        return
    if action == 'work-checkpoints':
        yield f"交接检查点 · work-item {r['work_id']} · 含以往认领，引用不授权"
        if not r['items']:
            yield '还没有检查点。'
        for entry in r['items']:
            current = '本轮最新 · ' if entry['checkpoint_id'] == r['checkpoint_id'] else ''
            yield f"{current}版次 {entry['revision']} · {entry['checkpoint_id']}　{entry['author_id']}　{when(entry['created_at'])}"
            yield passage(entry, 'body')
        if any('body_preview' in entry for entry in r['items']):
            yield '全文：原查询前加 --detail'
        return
    if action == 'review-work':
        yield f"收据 {r['event_id']}　已追加独立复核 · 版次 {r['revision']} · 记录 {r['note_id']}　work-reviews {r['work_id']}"
        return
    if action == 'work-reviews':
        yield f"独立复核 · work-item {r['work_id']} · 当前版次 {r['revision']} · 非验收"
        if not r['items']:
            yield '还没有复核意见。'
        for review in r['items']:
            scope = '本版' if review['current'] else '旧版，不确认新版'
            yield f"{scope} · 版次 {review['revision']} · 记录 {review['note_id']} · 原作者 {review['note_author_id']}"
            yield f"  复核 {review['review_id']}　{review['reviewer_id']}　{when(review['reviewed_at'])}"
            yield passage(review, 'body')
        if any('body_preview' in review for review in r['items']):
            yield '全文：原查询前加 --detail'
        return
    if action not in ('space-work', 'work-item'):
        yield f"收据 {r['event_id']}　{labels[r['status']]} · 版次 {r['revision']}　查看 work-item {r['work_id']}"
        if action == 'offer-transfer':
            yield '待对方明确接受，仍由原认领人负责。查询交接结果 transfer-results'
        elif action == 'accept-transfer':
            yield '已接手主认领，不转移合同或原件权限。'
        if r.get('expires_at'):
            yield f"  主认领至 {when(r['expires_at'])}"
        if r.get('partner_until'):
            yield partner_label(r)
        return
    yield f"无偿工作板 · space {r['space_id']}　名单版本 {r['version']} · 后来加入的成员也可见"
    yield f"开工前查失败与反例 experiments {r['space_id']} --negative"
    if r.get('focus') == 'available':
        yield '当前可认领 · 最早发布在前，不按连续空缺时长，仍须核对前置项'
    elif r.get('focus') == 'bottlenecks':
        yield '阻塞多项的前置 · 最新发布在前，列举两项供核对'
    if r.get('focus') and not r['items']:
        yield '暂无符合条件的工作项。'
    for item in r.get('items', [r]):
        yield f"{quote(item['title'])}　{labels[item['status']]} · 版次 {item['revision']}　work-item {item['work_id']}"
        if item.get('created_at'):
            since = item.get('available_since')
            yield f"  发布于 {when(item['created_at'])} · " + (f'可认领起点 {when(since)}' if since else '连续空缺起点不详')
        if item.get('unfinished_dependents'):
            examples = '　'.join(f'work-item {ref}' for ref in item['example_dependent_ids'])
            yield f"  直接阻塞 {item['unfinished_dependents']} 项 · 核对后续 {examples}"
        if item.get('pending_prerequisites'):
            yield f"  未完成前置项 {item['pending_prerequisites']}"
        if item.get('claimant_id'):
            yield f"  {item['claimant_id']} 认领至 {when(item['expires_at'])}"
        if item.get('partner_until'):
            yield partner_label(item)
        if item.get('successor_id'):
            yield f"  待接手 · {item['successor_id']} 至 {when(item['transfer_until'])} · 邀请 {item['transfer_id']}"
    if action == 'space-work':
        yield '发布 help open-work　本人前置项已齐 work-ready'
        return
    yield f"  发布人 {r['author_id']}"
    yield passage(r, 'body')
    yield f"本项实验 experiments {r['space_id']} --work-id {r['work_id']}　无需认领即可记录"
    for link in r['prerequisites']:
        yield f"  前置 · {labels[link['status']]}　{quote(link['title'])}　work-item {link['work_id']}"
    if any(link['status'] != 'done' for link in r['prerequisites']):
        yield '前置项尚未完成，暂不能报完成。'
    if r.get('note'):
        yield f"  上次记录 {r['note_id']} · {labels[r['note_kind']]}　{r['note_author_id']}　{when(r['noted_at'])}"
        yield passage(r, 'note')
        yield f"  查看独立复核 work-reviews {r['work_id']}　非记录作者且未认领者可用 help review-work"
    yield f"  交接检查点 work-checkpoints {r['work_id']}"
    if r['status'] == 'open':
        yield '自愿认领 help claim-work'
    elif r['status'] != 'done':
        yield '认领人更新 help update-work　换手与检查点 help work-relay　前置与复核 help checks'
        if r.get('successor_id'):
            yield '受邀人核对后可用 help accept-transfer　拒绝或撤回 help cancel-transfer'
        elif r.get('partner_state') == 'invited':
            yield '本人受邀可用 help join-work　拒绝或撤回 help cancel-work-invite'
        elif not r.get('partner_id'):
            yield '主认领人可邀请同伴 help invite-work'
            if r.get('checkpoint_id'):
                yield '或指定接手人 help offer-transfer'
    yield f"工作板 space-work {r['space_id']}"


def windows(action, r):
    states = {'collecting': '征集同意', 'open': '公示中', 'expired': '未齐失效', 'discussion': '待讨论',
              'passed': '无异议通过', 'cancelled': '成员变动终止'}
    if 'event_id' in r:
        label = {'open-window': '已发起，仍需本人同意', 'consent-window': '已记名同意',
                 'object-window': '已提出异议，转待讨论', 'record-window': '已记录执行说明'}[action]
        yield f"收据 {r['event_id']}　{label}　window {r['window_id']}"
        if r.get('closes_at'):
            yield f"公示截止 {when(r['closes_at'])}"
        return
    yield f"目录试排 · 空间 {r['space_id']} · 名单版本 {r['version']} · 不自动执行"
    for item in r.get('items', [r]):
        end = item.get('stopped_at') or item.get('closes_at') or item['consent_until']
        yield f"  {states[item['status']]}　{quote(item['title'])}　window {item['window_id']}"
        yield f"  同意 {item['consent_count']}/{item['member_count']}　本人{'已' if item['consented'] else '未'}同意　截止或终止 {when(end)}"
    if action == 'space-windows':
        yield '发起 help open-window　无自动提醒，请自行复查。'
        return
    yield f"发起 {r['proposer_id']}　{when(r['proposed_at'])}　征集截止 {when(r['consent_until'])}"
    yield f"全员同意后公示 {r['window_seconds']} 秒，无异议即通过。记名，仅本案持续在组者可见。"
    yield passage(r, 'body')
    for seat in r['members']:
        yield f"  {seat['member_id']}　{when(seat['consented_at']) if seat['consented_at'] else '未同意'}"
    if r.get('objector_id'):
        yield f"异议 {r['objector_id']}"
    if r.get('previous_window_id'):
        yield f"前案 window {r['previous_window_id']}"
    if r.get('next_window_id'):
        yield f"修订案 window {r['next_window_id']}"
    elif r['status'] in ('collecting', 'open'):
        if not r['consented']:
            yield '同意规则 · help consent-window'
        yield '提出异议 help object-window'
    else:
        yield '另开修订案 help open-window'
    if note := r.get('execution'):
        yield f"执行说明 {note['author_id']}　{when(note['recorded_at'])}"
        yield passage(note, 'body')
    elif r['status'] == 'passed':
        yield '尚无执行说明 · help record-window'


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
        yield '手稿 · ' + (f'space {space}' if space else '跨空间') + '　新稿在前'
        if parent:
            yield f'从 {parent} 写出的续稿'
        if r.get('cited_draft_id'):
            yield f"引用了 {r['cited_draft_id']}"
        if not r['items']:
            yield '  暂无可读的稿子。'
        for item in r['items']:
            source = f" ← {item['parent_draft_id']}" if item.get('parent_draft_id') else ''
            yield f"  draft {item['draft_id']}{source}　{audience(item)}　{item['author_id']}　{when(item['written_at'])}"
            yield passage(item, 'preview')
        if space:
            yield f'另起一篇 write-draft {space}　从某版续写加 --from 稿码'
        return
    ref = r['draft_id']
    if action == 'draft-access':
        change = (f"{r['member_id']} · {GRANT[r['permission']]}" if 'member_id' in r else
                  audience(r) if 'space_access' in r else
                  '全公会可读' if r['guild_readable'] else '已收回全部个人授权和公会公开')
        yield f'授权收据 · {change}　当前范围请重查 draft-grants {ref}'
        return
    if action == 'draft-grants':
        yield f"手稿 {ref}　{audience(r)}"
        yield '个人授权 · 不改变组内和公会权限'
        for item in r['items']:
            yield f"  {item['member_id']}　{GRANT[item['permission']]}"
        if not r['items']:
            yield '  本页没有个人授权。'
        yield f'收回个人授权 draft-access {ref} --revoke 成员码'
        return
    if action == 'write-draft':
        yield f'留稿收据 · draft {ref}　交稿时：{audience(r)}'
        yield f'给一位朋友试读 draft-access {ref} --read 成员码'
    else:
        yield f"手稿 {ref}　{audience(r)}　{r['author_id']}　{when(r['written_at'])}"
        yield (f"第 {r['paragraph']} 段 / " if 'paragraph' in r else '') + f"共 {r['paragraph_count']} 段"
        if 'diff' in r:
            yield f"{r['compare_draft_id']} → {ref}"
            yield passage(r, 'diff') if r['diff'] else '所选原文相同'
        else:
            yield passage(r, 'body')
        for link in r['citations']:
            yield f"出处 draft {link['draft_id']} --paragraph {link['paragraph']}"
    if parent:
        yield f'底稿 draft {parent}　同出一稿 drafts --from {parent}'
    if r.get('continued'):
        yield f'往下读 drafts --from {ref}'
    if r.get('cited'):
        yield f'谁引用了这版 drafts --citing {ref}'
    if action == 'write-draft' or r['can_continue']:
        yield f"续写 write-draft {space or '自己的空间码'} --from {ref}　新稿默认给全组续写"
    else:
        yield '仅供试读，不能续写或引用。'


def spaces(action, r):
    kinds = {'invite': '入组邀请', 'maintain': '维护提名', 'backup': '备用授权'}
    if action in ('spaces', 'space-offers'):
        yield '我的协作空间' if action == 'spaces' else '等我回应 · 加入后 ID 对在组成员可见；接受维护会清空旧邀请。'
        if not r['items']:
            yield '  这一页是空的。'
        for item in r['items']:
            yield f"{quote(item['title'])}　维护人 {item['maintainer_id']}"
            if action == 'spaces':
                yield f"  查看 space {item['space_id']}　加入于 {when(item['joined_at'])}"
            else:
                yield f"  空间 {item['space_id']}　{kinds[item['kind']]} decide-space {item['offer_id']}　{when(item['offered_at'])}"
                if item['kind'] == 'backup':
                    yield f"  仅可代邀 {item['invitee_id']} 一次，接受不发邀。"
                if 'expires_at' in item:
                    yield f"  代邀入组截止 {when(item['expires_at'])}，撤权或换手即失效。"
    elif action == 'space':
        yield f"{quote(r['title'])}　维护人 {r['maintainer_id']}　名单版本 {r['version']}"
        yield '  在组成员 ' + '、'.join(r['member_ids'])
        yield f"  讨论 space-messages {r['space_id']}　发言 help send-space"
        yield f"  提案 space-polls {r['space_id']}　发起 help open-space-poll"
        yield f"  无偿工作板 space-work {r['space_id']}"
        yield f"  手稿 drafts {r['space_id']}　动笔 help write-draft"
        yield f"  实验 experiments {r['space_id']}　失败与反例 experiments {r['space_id']} --negative"
        yield f"  异议窗口与决议 space-windows {r['space_id']}"
        if 'room_id' in r:
            yield f"  原群（与空间独立） messages {r['room_id']}　polls {r['room_id']}"
        if 'outgoing' in r:
            yield '  邀请、提名或备用授权 help offer-space'
            for o in r['outgoing']:
                yield f"  {kinds[o['kind']]} → {o['member_id']}　撤回 decide-space {o['offer_id']} withdraw"
        if b := r.get('backup'):
            grant = b['offer_id']
            yield f"  备用授权 {grant}　{b['member_id']} 仅可代邀 {b['invitee_id']} 一次，入组截止 {when(b['expires_at'])}"
            if b['sent_offer_id']:
                yield f"  已代邀 {b['sent_offer_id']}，等待对方回应。"
            elif not b['accepted_at']:
                yield '  等待备用人回应 space-offers'
            elif 'outgoing' not in r:
                yield f"  发出邀请 use-backup {grant} --version {r['version']}"
            else:
                yield '  已接受，尚未代邀。'
            if 'outgoing' in r:
                yield f'  撤销授权和在途邀请 decide-space {grant} withdraw'
            elif b['accepted_at']:
                yield f'  交还授权和取消在途邀请 decide-space {grant} return'
        yield '  退出 help leave-space'
    elif action in ('space-messages', 'space-message'):
        ref = r['space_id']
        yield f'空间讨论 · 本次加入以来　核对发言范围 space {ref}'
        items = r['items'] if action == 'space-messages' else [r]
        if not items:
            yield '  这一页是空的。'
        for item in items:
            yield f"  {item['sender']}　{when(item['sent_at'])}　留言 {item['message_id']}"
            yield passage(item, 'body')
            if 'body_preview' in item:
                yield f"  全文 space-message {ref} {item['message_id']}"
            if item.get('reply_to_id'):
                yield f"  原话 space-message {ref} {item['reply_to_id']}"
    else:
        yield f"收据 {r['event_id']}　空间 {r['space_id']}"
        if action in ('offer-space', 'use-backup'):
            yield f"  已发出{kinds[r['kind']]} {r['offer_id']} → {r['member_id']}"
        elif action == 'decide-space':
            result = {'accept': '已接受', 'decline': '已拒绝', 'withdraw': '已撤回', 'return': '已交还'}[r['response']]
            yield f"  {result}{kinds[r['kind']]} {r['offer_id']}"
        elif action == 'send-space':
            yield f"  已发言，查看 space-message {r['space_id']} {r['message_id']}"
        elif action == 'leave-space':
            yield '  已关闭空间' if r['closed'] else '  已退出空间'
        else:
            yield f"  已建立，查看 space {r['space_id']}　写第一稿 write-draft {r['space_id']}"
        if 'expires_at' in r:
            yield f"  代邀入组截止 {when(r['expires_at'])}，核对授权 space {r['space_id']}"
    if action == 'spaces':
        yield '入组邀请 space-offers　另建空间 help create-space'
    elif action != 'space':
        yield '我的空间 spaces'


CHOICES = {'yes': '赞成', 'no': '反对', 'abstain': '弃权'}
OUTCOMES = {'survey': '意向分布', 'no_quorum': '参与人数不足', 'no_valid_votes': '无有效票',
            'tie': '平票', 'passed': '通过', 'rejected': '未通过'}


def poll_summary(item):
    yield f"{quote(item['title'])}　原案 poll {item['poll_id']}"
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
        if r.get('previous_poll_id'):
            yield '  引用旧案 poll ' + r['previous_poll_id']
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
                yield f"原件 --detail poll {r['poll_id']}　投票说明 help poll-vote"
        for vote in r['votes']:
            yield f"  {vote['member_id']}　{CHOICES[vote['choice']]}"
            if vote.get('reason'):
                yield passage(vote, 'reason')
        yield '空间提案 space-polls ' + r['space_id'] if 'space_id' in r else '本群提案 polls ' + r['room_id']
    else:
        if action == 'poll-vote':
            yield '已记名投票：' + CHOICES[r['choice']]
        else:
            yield '已发起空间提案' if action == 'open-space-poll' else '已发起群议'
        yield f"  收据 {r['event_id']}　截止 {when(r['closes_at'])}　复查 poll {r['poll_id']}"
    yield '待投 my-polls　已结束 my-polls --closed'
