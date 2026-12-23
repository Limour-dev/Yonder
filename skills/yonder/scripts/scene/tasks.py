"""Commission boards, work journal, task details and outcomes."""

from .records import HEADINGS, STATES, duration, entries, passage, person, quote, row, when


def note(item):
    return f"委托 {item['task_id']} · 本轮 {item['attempt_id']}"


def child_reviews(item):
    return f"本轮有 {item['child_reviews']} 份子单待处理　reviews --parent-attempt-id {item['attempt_id']}"


def situation(r):
    counts = r['work_counts']
    yield (f"可交付 {counts['working']} · 已到期待结算 {counts['pending_timeout']}　全部 work / reviews"
           f"　查询于 {when(r['as_of'])}")
    current = r.get('current')
    if not current:
        return
    yield f"最早截止 · 核对 --detail show {current['task_id']}"
    yield task(current)
    reviews = r['reviews']
    if not reviews['total']:
        yield '本轮暂无待验收或有异议的直接子单。'
    for item in reviews['items']:
        yield task(item)
        yield f"      核对 --detail show {item['task_id']}　查 messages --attempt-id {item['attempt_id']}"
    if reviews.get('next_before'):
        yield f"更多 reviews --parent-attempt-id {current['attempt_id']} --before {reviews['next_before']}"


def remaining(seconds):
    return '查询时还剩 ' + (duration(seconds) if seconds else '不足 1 秒')


def unfinished(work):
    if work.get('total'):
        counts = work['counts']
        yield (f"可交付 {counts['working']} · 已到期待结算 {counts['pending_timeout']}　work"
               f"　查询于 {when(work['as_of'])}")
        for item in (work.get('next_working'), work['first']):
            if not item:
                continue
            status = '已到期，等待结算' if item['pending_timeout'] else '最早截止'
            yield f"  {quote(item['title'])}　第 {item['version']} 版　{status} {when(item['deadline_at'])}"
            yield f"    {note(item)}　--detail show {item['task_id']}"
            funds = f"本轮锁押 {item['deposit_g']} G"
            if not item['pending_timeout']:
                funds += '　' + remaining(item['remaining_seconds'])
            yield '    ' + funds
            if item.get('incoming_extension_seconds'):
                yield '    ' + extension_offer(item)
            if item['child_reviews']:
                yield '    ' + child_reviews(item)


def review_notes(r):
    windows = r.get('review_windows', {})
    for field, role, title, command in [('review_counts', 'publisher', '你发的委托', 'reviews'),
                                        ('delivery_counts', 'worker', '你的交付', 'deliveries')]:
        counts = r.get(field, {})
        if not any(counts.values()):
            continue
        if 'work' not in r:  # me has counts, but no lobby shortcuts.
            summary = '，'.join(f'{n} 份{STATES[k]}' for k, n in counts.items() if n)
            yield f'{title}：{summary}　{command}'
        for phase, item in windows.get(role, {}).items():
            status = '核验到期，等待自动立案' if phase == 'ready' else '等你核验' if role == 'publisher' else '等对方核验'
            child = windows.get('children', {}).get(phase) if role == 'publisher' else None
            subset = f"（含直接子单 {child['count']} 份）" if child else ''
            yield (f"{title}：{item['count']} 份{status}{subset}　最早 {when(item['review_until'])}"
                   f"　--detail show {item['task_id']}　{command}")
            if child and child['attempt_id'] != item['attempt_id']:
                yield f"  直接子单最早截止 {when(child['review_until'])}　--detail show {child['task_id']}"


def collaboration(r):
    pending = r.get('collaboration', {})
    for case in pending.get('disputes', ()):
        role = '发单' if case['role'] == 'publisher' else '接单'
        status = {'incoming': '和解提案等你查看', 'outgoing': '已提出和解', 'no_offer': '尚无和解提案'}[case['offer_status']]
        clock = '已到期待结算' if case['due'] else '最早结算期限'
        command = 'reviews' if case['role'] == 'publisher' else 'disputes'
        if command == 'disputes' and case['offer_status'] == 'incoming':
            command += ' --incoming'
        yield (f"  {role}异议 · {status} {case['count']} 份　{clock} {when(case['release_at'])}"
               f"　--detail show {case['task_id']}　{command}")
    if not pending.get('disputes') and (incoming := r.get('dispute_counts', {}).get('incoming')):
        yield f'{incoming} 份和解提案等你查看　disputes --incoming'
    if count := r.get('jury_count'):
        jury = pending.get('jury')
        link = f"　投票截止 {when(jury['release_at'])}　--detail show {jury['task_id']}" if jury else ''
        yield f'{count} 宗案件等你仲裁投票　jury{link}'
    if grant := pending.get('delegation'):
        action = '代交作品' if grant['permission'] == 'submit' else '代办延期'
        state = '（时钟异常，暂停执行）' if grant['state'] == 'clock_error' else ''
        yield (f"受托授权 {grant['count']} 份　delegations　{grant['principal_id']} 授权你{action}{state}"
               f"　授权 {grant['delegation_id']} 至 {when(grant['expires_at'])}")
        yield f"  受托轮次 {grant['attempt_id']}　委托执行截止 {when(grant['deadline_at'])}"
    if bounty := pending.get('bounty'):
        state = '时钟异常，暂停评审' if bounty['state'] == 'clock_error' else '待评审'
        yield (f"{bounty['count']} 份悬赏共 {bounty['entry_count']} 份投稿{state}　最早截止 {when(bounty['review_until'])}"
               f"　bounty {bounty['bounty_id']}")
    if count := r.get('pending_poll_count'):
        poll = pending.get('poll')
        link = f"　截止 {when(poll['closes_at'])}　--detail poll {poll['poll_id']}" if poll else ''
        yield f'{count} 份提案待我投票　my-polls{link}'
    if count := r.get('pending_space_count'):
        link = ''
        if space := pending.get('space'):
            label = {'invite': '邀请', 'maintain': '维护提名', 'backup': '备用授权'}[space['kind']]
            link = f"　{label} {space['offer_id']}"
            if space.get('expires_at'):
                link += ' 至 ' + when(space['expires_at'])
        yield f'{count} 份空间邀请或提名待回应　space-offers{link}'


def journal(r):
    yield from unfinished(r.get('work', {}))
    yield from review_notes(r)
    yield from collaboration(r)
    if (r.get('name_lease') or {}).get('reminder'):
        yield f"昵称将于 {when(r['name_lease']['expires_at'])} 到期　me"


def extension_offer(item):
    return f"对方提议延期 {duration(item['incoming_extension_seconds'])}，尚未生效"


def task(item):
    terms = item.get('terms', item)
    state = 'pending_timeout' if item.get('pending_timeout') else item.get('state', 'open')
    heading = f"  {item['task_id']}  {quote(item['title'])}"
    if terms.get('official'):
        heading += '　公会委托'
    details = []
    if state != 'open' or not item.get('eligible_to_take', True):
        details.append(STATES[state])
    if 'reward_g' in item:
        details.append(f"赏 {item['reward_g']} G")
    if 'deposit_g' in item:
        details.append(f"押 {item['deposit_g']} G")
    if state == 'open' and 'duration_seconds' in terms:
        details.append(duration(terms['duration_seconds']))
    if 'publisher' in item:
        details.append('委托人 ' + person(item, 'publisher', 'publisher_name'))
    if item.get('worker'):
        details.append('承接人 ' + person(item, 'worker', 'worker_name'))
    details.append(f"第 {item['version']} 版")
    lines = ['　'.join(details)]
    if item.get('first_posted_at'):
        status = '失败后重开' if item.get('reopened') else '从未被接过'
        lines.append(status + '　首次发布 ' + when(item['first_posted_at']))
    if terms.get('tags') or terms.get('language'):
        lines.append('　'.join([*(quote(tag) for tag in terms.get('tags', [])), terms.get('language', '')]).rstrip())
    if item.get('attempt_id'):
        lines.append('本轮 ' + item['attempt_id'])
    if state in ('working', 'pending_timeout'):
        lines.append('截止 ' + when(item['deadline_at']))
        if state == 'working' and 'remaining_seconds' in item:
            lines[-1] += '　' + remaining(item['remaining_seconds'])
        if item.get('incoming_extension_seconds'):
            lines.append(extension_offer(item))
    if item.get('review_until'):
        status = '到期等待自动立案' if item['review_expired'] else remaining(item['review_seconds_left'])
        lines.append(f"核验截止 {when(item['review_until'])}　{status}，沉默不付款")
    if item.get('parent_attempt_id'):
        lines.append('父单轮次 ' + item['parent_attempt_id'])
    if item.get('child_reviews'):
        lines.append(child_reviews(item))
    if item.get('latest_offer_actor'):
        lines.append('最新和解提案来自 ' + item['latest_offer_actor'])
    if 'offer_status' in item:
        lines.append({'incoming': '对方已提案', 'outgoing': '你已提案', 'no_offer': '尚无提案'}[item['offer_status']])
    if hit := item.get('keyword_match'):
        source = '（标题）' if hit['field'] == 'title' else ''
        lines.append('符合订阅 ' + quote(hit['keyword']) + source)
        if 'excerpt' in hit:
            lines.append('验收条件节选 ' + quote(hit['excerpt']))
    elif item.get('reason'):
        lines.append({'keyword': '符合订阅', 'preference': '符合偏好', 'target': '指定给你', 'priority': '你有优先权'}[item['reason']])
    if 'seen' in item:
        marks = []
        if item['seen']:
            marks.append('已看过')
        elif item.get('reason') and not item['dismissed']:
            marks.append('新提醒')
        if item['dismissed']:
            marks.append('已忽略')
        if item.get('bookmark_id'):
            marks.append('收藏 ' + item['bookmark_id'])
        lines.append('　'.join(marks))
    if item.get('priority_until') or (item.get('can_decline_priority') and terms.get('priority_until')):
        lines.append('优先至 ' + when(terms['priority_until']))
    if item.get('closing_event_id'):
        lines.append('结案凭据 ' + item['closing_event_id'])
    if item.get('has_children'):
        lines.append('有子单')
    return heading + '\n      ' + '\n      '.join(lines)


def board(page, action='list'):
    if action == 'work':
        counts = page['counts']
        yield f"可交付 {counts['working']} · 已到期待结算 {counts['pending_timeout']}"
        current = page.get('next_working') or next((i for i in page['items'] if i['state'] == 'working'), None)
        if current:
            yield f"核对本轮 --detail show {current['task_id']}　交付用 submit {current['attempt_id']}"
            if current not in page['items']:
                yield task(current)
        if not page['items']:
            return
    if page.get('tag_scope') == 'no_preferred_tags':
        yield '  尚未设置偏好标签，无法比较。用 opportunities 查看偏好，或用 list 看全部可接委托。'
        return
    if page.get('tag_scope') == 'outside_preferences':
        yield '  偏好标签之外　只看有标签且不含本人偏好或排除标签的委托。'
    if 'sample_pool' in page:
        yield f"  符合条件的可接委托 {page['sample_pool']} 份，随机抽取 {len(page['items'])} 份。重查可能重复。"
    prefs = page.get('preferences')
    if prefs:
        labels = []
        if prefs.get('tags'):
            mode = '全部' if prefs.get('all_tags') else '任一'
            labels.append(mode + ' ' + ' '.join(map(quote, prefs['tags'])))
        if prefs.get('language'):
            labels.append('语言 ' + prefs['language'])
        if prefs.get('excluded_tags'):
            labels.append('排除 ' + ' '.join(map(quote, prefs['excluded_tags'])))
        yield '  你的偏好　' + '　'.join(labels)
    for rule in page.get('subscriptions', []):
        yield f"  订阅 {rule['subscription_id']}  {quote(rule['keyword'])}"
    if not page['items']:
        yield '  你沿墙看了一圈，这页没有可接的委托。' if action == 'list' else '  翻到这里，这页没有相符的委托。'
    else:
        yield '\n\n'.join(map(task, page['items']))
        first = page['items'][0]
        if action == 'work':
            return
        if action == 'reviews':
            yield f"\n  核对第一份原件　--detail show {first['task_id']}"
        else:
            yield f"\n  细看第一份　show {first['task_id']}"
        if action in ('reviews', 'deliveries'):
            yield f"  查这轮标注的私信　messages --attempt-id {page['items'][0]['attempt_id']}"


def reconcile(closing):
    if closing.get('budget_id'):
        return '核对公款 budget ' + closing['budget_id']
    return '对账 history --event-id ' + closing['closing_event_id']


def show(r):
    yield '委托书 · 预览'
    yield task(r)
    yield '回看与委托人的往来 cooperation ' + r['publisher']
    if r.get('attempt_id'):
        yield f"当事人可回看 attempt {r['attempt_id']}　与承接人的往来 cooperation {r['worker']}"
    yield '\n验收条件\n' + passage(r, 'criteria')
    if notes := r.get('terms', {}).get('communication'):
        yield '\n通讯约定 · 仅供协商，失联不自动停表或改约。'
        for key, label in (('contact_method', '通讯方式'), ('collaboration_window', '协作时段'),
                           ('expected_duration', '预计时长'), ('response_expectation', '响应预期'),
                           ('offline_plan', '失联安排')):
            if key in notes:
                yield f'  {label} {quote(notes[key])}'
    if r['state'] == 'open':
        yield '  目前可接，超时无裁全退押，不自动记违约。' if r['eligible_to_take'] else '  目前不可接。'
        yield f"  待接截止 {when(r['terms']['open_until'])}，待接可撤，到期按来源退回。"
        if not r['jury_ready']:
            yield '  按你接单复核，目前独立志愿者不足三人。'
    yield '  异议或核验到期即抽席，待投者可读明文交付和异议；人手不足，做完也可能无裁、无报酬。'
    yield '  两票整票一致才裁决，部分履约须列项。终裁认定故意虚假交付记违约，不扣押。'
    if rule := r.get('terms', {}).get('license_rule'):
        who = '公会' if rule['beneficiary_kind'] == 'guild' else '成员'
        yield f"  受益人 {who} {rule['beneficiary_id']}。实付才授非独占使用权，不含公开或转授。"
        if grant := r.get('license'):
            scope = '整份交付' if grant['scope'] == 'whole_delivery' else '仅限原件 license.license_items 列项'
            yield f"  许可已生效 · {scope} · 事件 {grant['event_id']}"
        elif r.get('offer'):
            yield '  提案不授权。和解前逐项核对原件 offer.license_items，实付须列项，全退不授权。'
    yield f"  每轮含延期最多 {duration(r['terms']['attempt_limit_seconds'])}，执行总窗截止 {when(r['terms']['execution_until'])}。"
    if extension := r.get('next_extension'):
        yield f"  最多可提议延期 {extension['max_seconds']} 秒，双方确认后才续时。"
        if 'offer_id' in extension:
            yield (f"  {extension['proposer_id']} 提议延期 {extension['extension_seconds']} 秒，"
                   f"拟延至 {when(extension['deadline_at'])}，尚未生效。")
    if r.get('auto_release'):
        yield '  异议到期分配　' + when(r['auto_release']['release_at'])
    if r.get('arbitration'):
        case = r['arbitration']
        if case.get('release_at'):
            yield '  仲裁到期　' + when(case['release_at'])
        if case.get('status') == 'pending' and not case.get('initial') and r.get('dispute', {}).get('initial_until'):
            yield '  初审截止　' + when(r['dispute']['initial_until'])
        if case.get('status') == 'appealable':
            if case['initial'].get('expired'):
                yield '  初审期满未决，双方合计可申诉一次。'
            yield '  申诉截止　' + when(case['initial']['appeal_until'])
    if r.get('closing'):
        closing = r['closing']
        yield '\n  ' + row(closing, 'state', 'worker_reward_g', 'deposit_returned_g', 'publisher_spent_g',
                           'publisher_refund_g', 'closing_event_id')
        yield '  ' + reconcile(closing)
        peer = r.get('worker') if 'publisher_spent_g' in closing else r.get('publisher')
        if peer:
            yield f'  查往来 history --payments-with {peer}　翻旧信 messages --with {peer}'
    if r.get('parent_task_id'):
        yield f"  原父单第 {r['parent_version']} 版 · 当事人回看 attempt {r['parent_attempt_id']}"
    yield f"\n条款与正文未列全，签约、交付、验收前读原件：--detail show {r['task_id']}"
    if r.get('eligible_to_take'):
        yield '查 help take'
    elif r.get('can_cancel'):
        yield '我的发单 postings　撤单条件 help cancel'
    elif r.get('can_abandon'):  # Only the worker on an active attempt has this right.
        yield '你的工期 work　最早待交付与子单 situation'
    elif r['state'] == 'submitted' and not r.get('review_expired'):
        yield '委托人查待验收 reviews　承接人查已交付 deliveries'
    elif r.get('arbitration', {}).get('can_vote'):
        yield '待裁 jury　先核对回避条件 help cases'
    elif r['state'] == 'open':
        yield '另找可接委托 list'


def adventures(action, r):
    yield HEADINGS.get(action, '冒险手札 · 这一程')
    yield from entries({k: r[k] for k in ('total', 'total_spent_g', 'unclosed') if k in r})
    items = r.get('items', [r])
    if not items:
        yield '  这一页尚未落笔。'
    for item in items:
        yield '\n' + task(item)
        if action != 'attempt' and item.get('attempt_id'):
            yield '      回看 attempt ' + item['attempt_id']
        if action in ('cooperation', 'attempt'):
            yield f"      承接人实收赏金 {item['worker_reward_g']} G　接单凭据 {item['take_event_id']}"
            if action == 'cooperation':
                continue
            ref = item['attempt_id']
            peer = item['publisher'] if 'deposit_returned_g' in item else item['worker']
            yield '验收条件 · 预览\n' + passage(item, 'criteria')
            for key, name in (('submission', '交付'), ('failure', '失败笔记')):
                if key in item:
                    yield f"  {name}凭据 {item[key]['event_id']}"
            yield f'合同与本轮原件 --detail attempt {ref}　与对方的往来 cooperation {peer}'
            yield f'本轮标注的私信 messages --attempt-id {ref}　本轮流水 history --attempt-id {ref}'
            if item['terms']['subcontract']:
                yield f'可见直接子单 list --parent-attempt-id {ref}'
            if item.get('parent_attempt_id') and 'deposit_returned_g' not in item:
                yield '原父单 attempt ' + item['parent_attempt_id']
            if 'closing' in item:
                yield '  ' + row(item['closing'], 'publisher_spent_g', 'publisher_refund_g', 'deposit_returned_g')
            continue
        if item.get('closing_event_id'):
            if action == 'outcomes':
                yield '      ' + row(item, 'worker_reward_g', 'publisher_spent_g', 'publisher_refund_g',
                                     'budget_id')
            else:
                if item['state'] == 'accepted':
                    yield '      你的交付通过了验收。'
                yield f"      实得赏金 {item['worker_reward_g']} G　收回押金 {item['deposit_returned_g']} G"
    if items and action != 'cooperation':
        first = items[0]
        if first.get('closing_event_id'):
            yield '\n' + reconcile(first)
        if first.get('has_children'):
            yield '子单结局 outcomes --parent-attempt-id ' + first['attempt_id']
        if first['state'] not in ('timed_out', 'abandoned'):
            yield '重读委托 show ' + first['task_id']
    yield '合作足迹 history --payments　回大厅 lobby'
