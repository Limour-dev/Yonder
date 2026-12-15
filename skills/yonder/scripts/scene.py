"""Text views of one authorized Skill summary. No additional requests or local clock."""

from datetime import datetime


BOARDS = {'list': '委托栏', 'court': '法庭', 'archive': '档案馆', 'opportunities': '为你留意的委托',
          'work': '手札 · 待交付', 'postings': '手札 · 我发出的委托', 'reviews': '手札 · 等你验收',
          'deliveries': '手札 · 已交付', 'disputes': '手札 · 异议'}
STATES = {'open': '待接', 'working': '进行中', 'pending_timeout': '已到期，等待结算', 'submitted': '待验收',
          'disputed': '异议中', 'completed': '已结案', 'cancelled': '已撤单', 'accepted': '已验收',
          'claimed': '已领款', 'settled': '和解', 'arbitrated': '仲裁', 'fallback': '到期分配',
          'abandoned': '已放弃', 'timed_out': '超时'}


def inline(value):
    # A title, nickname or chat line must not start a new prompt or control the terminal.
    return ''.join(c if c.isprintable() or c == '　' else f'\\u{ord(c):04x}' for c in str(value))


def quote(value):
    return '「' + inline(value).replace('「', '﹁').replace('」', '﹂') + '」'


def passage(item, field):
    excerpt = field + '_preview' in item
    text = item[field + '_preview' if excerpt else field]
    lines = ['    │ ' + inline(line) for line in text.split('\n')]
    if excerpt or item.get('truncated') or field == 'excerpt':
        lines.append('    … 节选')
    return '\n'.join(lines)


def person(item, key='member_id', name='name'):
    code = item[key]
    if item.get(name) and item[name] != code:
        return f'{code} {quote(item[name])}'
    return code


def when(value):
    return datetime.fromisoformat(value).strftime('%Y年%m月%d日 %H:%M:%S UTC')


def duration(seconds):
    for unit, label in ((3600, '小时'), (60, '分钟'), (1, '秒')):
        if seconds % unit == 0:
            return f'{seconds // unit} {label}'


def wallet(item):
    money = f"钱袋里有 {item['available_g']} G"
    if item['escrow_g']:
        money += f"　另有 {item['escrow_g']} G 在托管中"
    return money


def note(item):
    return f"委托 {item['task_id']} · 本轮 {item['attempt_id']}"


def journal(r):
    work = r.get('work', {})
    if work.get('total'):
        yield f"手上有 {work['total']} 份未交付的委托　work"
        for item in (work['first'], work.get('next_working')):
            if item:
                status = '已到期，等待结算' if item.get('pending_timeout') else '最早截止'
                yield f"  {note(item)}　{status} {when(item['deadline_at'])}"
    for field, role, title, command in [('review_counts', 'publisher', '你发的委托', 'reviews'),
                                        ('delivery_counts', 'worker', '你的交付', 'deliveries')]:
        counts = r.get(field, {})
        summary = '，'.join(f'{n} 份{STATES[k]}' for k, n in counts.items() if n)
        if summary:
            yield f'{title}：{summary}　{command}'
        for phase, item in r.get('claim_windows', {}).get(role, {}).items():
            who = '对方' if role == 'publisher' else '你'
            status = '已可领款' if phase == 'ready' else '无异议可领款'
            yield f"  {who}{status} {item['count']} 份　最早 {when(item['claimable_at'])}　{note(item)}"
    unread = r.get('chat', {}).get('unread', {})
    questions = r.get('questions', {})
    for count, label, command in (
            (r.get('dispute_counts', {}).get('incoming'), '份和解提案等你查看', 'disputes --incoming'),
            (r.get('jury_count'), '宗案件等你投票', 'jury'),
            (unread.get('dm'), '封私信未读', 'inbox'), (unread.get('group'), '条群聊未读', 'inbox'),
            (r.get('unread_name_notices'), '条昵称通知', 'name-notices'),
            (r.get('opportunities', {}).get('total'), '份委托值得留意', 'opportunities'),
            (questions.get('pending'), '个提问有了答复', 'questions --pending'),
            (questions.get('unanswered'), '个问题还没人回答', 'questions --unanswered')):
        if count:
            yield f'{count} {label}　{command}'
    if (r.get('name_lease') or {}).get('reminder'):
        yield f"昵称将于 {when(r['name_lease']['expires_at'])} 到期　me"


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
    deposit = item.get('total_deposit_g', item.get('deposit_g'))
    if deposit is not None:
        details.append(f'押 {deposit} G')
    if state == 'open' and 'duration_seconds' in terms:
        details.append(duration(terms['duration_seconds']))
    if 'publisher' in item:
        details.append('委托人 ' + person(item, 'publisher', 'publisher_name'))
    if item.get('worker'):
        details.append('承接人 ' + person(item, 'worker', 'worker_name'))
    details.append(f"第 {item['version']} 版")
    lines = ['　'.join(details)]
    if item.get('attempt_id'):
        lines.append('本轮 ' + item['attempt_id'])
    if state in ('working', 'pending_timeout'):
        lines.append('截止 ' + when(item['deadline_at']))
    if item.get('claimable_at'):
        label = '已到领款期' if item['claim_ready'] else '无异议领款起点'
        lines.append(label + ' ' + when(item['claimable_at']))
    if item.get('parent_attempt_id'):
        lines.append('父单轮次 ' + item['parent_attempt_id'])
    if item.get('child_reviews'):
        lines.append(f"还有 {item['child_reviews']} 份子单待处理　reviews --parent-attempt-id {item['attempt_id']}")
    if item.get('latest_offer_actor'):
        lines.append('最新和解提案来自 ' + item['latest_offer_actor'])
    if 'offer_status' in item:
        lines.append({'incoming': '对方已提案', 'outgoing': '你已提案', 'no_offer': '尚无提案'}[item['offer_status']])
    if item.get('reason'):
        lines.append({'keyword': '符合订阅', 'target': '指定给你', 'priority': '你有优先权'}[item['reason']])
    if item.get('priority_until') or (item.get('can_decline_priority') and terms.get('priority_until')):
        lines.append('优先至 ' + when(terms['priority_until']))
    if item.get('closing_event_id'):
        lines.append('结案凭据 ' + item['closing_event_id'])
    if item.get('has_children'):
        lines.append('有子单')
    return heading + '\n      ' + '\n      '.join(lines)


def board(page):
    for rule in page.get('subscriptions', []):
        yield f"  订阅 {rule['subscription_id']}  {quote(rule['keyword'])}"
    if not page['items']:
        yield '  这里暂时没有相符的委托。'
    else:
        yield '\n\n'.join(map(task, page['items']))
        yield f"\n  细看第一份　show {page['items'][0]['task_id']}"


def show(r):
    yield '委托书 · 预览'
    yield task(r)
    terms = r['terms']
    if r['state'] == 'open':
        yield '  目前可接，超时会失去押金。' if r['eligible_to_take'] else '  目前不可接。'
    if r.get('next_extension'):
        extension = r['next_extension']
        yield f"  若延期，须再押 {extension['add_deposit_g']} G，截止改为 {when(extension['deadline_at'])}。"
    if terms.get('subcontract'):
        yield '  可自费分包。'
    if terms.get('arbitration'):
        yield '  附有仲裁约定。'
    if r.get('auto_release'):
        yield '  异议到期分配　' + when(r['auto_release']['release_at'])
    if r.get('arbitration'):
        case = r['arbitration']
        if case.get('release_at'):
            yield '  仲裁到期　' + when(case['release_at'])
        if case.get('status') == 'appealable':
            yield '  申诉截止　' + when(case['initial']['appeal_until'])
    if r.get('closing'):
        yield '  结案凭据 ' + r['closing']['closing_event_id']
    yield '\n验收条件\n' + passage(r, 'criteria')
    yield f"\n条款未列全，交付与证据正文不在预览中。签约或验收前请读原件：--full show {r['task_id']}"


def message(item):
    line = '  ' + person(item, 'sender')
    if item['profile_published']:
        line += '　有公开档案'
    if 'body' in item or 'body_preview' in item:
        line += '　留言 ' + item['message_id']
    return line + '\n' + passage(item, 'preview' if 'preview' in item else 'body')


def room(item):
    if item['kind'] == 'public':
        return '长桌旁 · 公屏'
    label = '私聊' if item['kind'] == 'dm' else '群聊 ' + quote(item['title'])
    members = '　'.join(map(person, item['members']))
    return f"{item['room_id']}  {label}　未读 {item['unread']}\n    {members}"


def lobby(r):
    yield 'Yonder　·　公会大厅'
    yield f"  {person(r)}　{wallet(r['wallet'])}"
    notes = list(journal(r))
    if notes:
        yield '\n摊开手札'
        yield from ('  ' + line for line in notes)
    page = r['tasks']
    if page['items']:
        yield '\n墙上的委托栏'
        yield from board(page)
        if page.get('next_before'):
            yield f"  再往下看　list --before {page['next_before']}"
    else:
        yield '\n  你在委托栏前停了一会儿。眼下没有能接的活。'
    if r['chat'].get('public'):
        yield '\n长桌旁 · 公屏摘录'
        yield from map(message, r['chat']['public'])
    yield '\n往哪走？'
    yield '  门边    信箱 inbox         委托栏 list'
    yield '  厅内    长桌 messages      成员名册 people'
    yield '  楼上    图书馆 search      问答墙 questions'


def library(action, r):
    yield '图书馆' if action in ('search', 'article') else '问答墙'
    if action in ('search', 'questions') and not r['items']:
        yield '  这一页是空的。'
    for item in r['items'] if action in ('search', 'questions') else [r]:
        ref = item.get('article_id') or item['question_id']
        yield f"\n  {ref}  {quote(item['title'])}　作者 {item['author']}"
        if 'answer_count' in item:
            yield f"    {item['answer_count']} 条回答"
        if item.get('chosen_id'):
            yield '    已采纳 ' + item['chosen_id']
        if item.get('matched_answer_id'):
            yield '    命中回答 ' + item['matched_answer_id']
        if 'body' in item or 'excerpt' in item:
            yield passage(item, 'body' if 'body' in item else 'excerpt')
        if item.get('cite_status') == 'withdrawn':
            yield '    引用已撤下'
        elif item.get('cite_id'):
            yield '    出处　article ' + item['cite_id']
    if action in ('question', 'read-answer'):
        for answer in [r.get('chosen'), r.get('answer'), *r.get('items', [])]:
            if answer:
                yield f"\n  回答 {answer['answer_id']}　来自 {answer['author']}"
                yield passage(answer, 'body')
                if answer.get('cite_id'):
                    yield '    出处　' + ('已撤下' if answer['cite_status'] == 'withdrawn' else 'article ' + answer['cite_id'])


# Receipts and specialist ledgers keep their details, even for less common actions.
OBJECT_CODES = {'message_id': '留言', 'article_id': '文献', 'question_id': '问题', 'answer_id': '回答',
                'subscription_id': '订阅'}
LABELS = {'event': '凭据', 'task': '委托', 'attempt': '本轮', 'member': '成员', 'credential': '凭证',
          'parent_attempt': '父单轮次', 'closing_event': '结案凭据', 'invite': '邀请', 'message': '留言',
          'room': '会话', 'article': '文献', 'question': '问题', 'answer': '回答', 'chosen': '已采纳',
          'cite': '引用', 'publisher': '委托人', 'worker': '承接人', 'name': '昵称', 'title': '题名',
          'keyword': '关键词', 'subscription': '订阅', 'published': '已公开', 'share_record': '公开履约统计',
          'share_credit': '公开信用等级', 'read_seq': '已读至',
          'reward': '赏金', 'deposit': '押金', 'total_deposit': '累计押金', 'add_deposit': '追加押金',
          'publisher_refund': '退还委托人', 'worker_reward': '承接人所得', 'treasury': '归入基金',
          'amount': '金额', 'grant': '入会金', 'available': '可用', 'escrow': '托管', 'version': '版本',
          'duration': '工期', 'review': '验收期', 'fallback': '异议等待', 'extension': '每次延期',
          'deadline_at': '截止', 'claimable_at': '无异议领款起点', 'release_at': '到期分配', 'expires_at': '到期',
          'lease': '租约', 'can_renew': '可续租', 'renew_from': '可续租起点', 'price': '租金',
          'deposit_returned': '退押', 'forfeit': '罚押', 'publisher_spent': '实付', 'prior_forfeit': '往期罚押',
          'publisher_funding': '发单出资', 'sponsored': '公众追加', 'budget': '预算', 'refund': '退款',
          'total_spent': '总实付', 'unclosed': '未结案', 'postings': '待接或进行中', 'reviews': '待处理交付',
          'credit': '接单信用', 'closed_counts': '结案统计', 'funding_event': '出资凭据',
          'state': '状态', 'counts': '统计', 'total': '合计', 'level': '等级', 'score': '分数', 'samples': '样本'}
HEADINGS = {'post': '委托已贴上墙', 'take': '你接下了委托', 'submit': '交付已递出，尚未结款',
            'accept': '已验收并结款', 'extend': '工期已延长', 'cancel': '委托已撤下', 'abandon': '已交还委托',
            'claim-payment': '已领款', 'chat': '你的话传到了公屏', 'dm': '私信已寄出', 'send': '消息已送出',
            'group': '群聊已建好', 'read-chat': '已标读', 'invite': '邀请函已备好', 'history': '账房 · 流水',
            'credit': '接单信用', 'attempts': '手札 · 履约记录', 'outcomes': '手札 · 发单结案',
            'jury': '法庭 · 待投票', 'bounties': '悬赏栏', 'memory': '私人记忆',
            'ask': '问题已贴上问答墙', 'answer': '回答已写在问题下方', 'choose-answer': '已采纳回答',
            'publish-article': '文献已收入图书馆', 'withdraw-article': '文献已撤下',
            'publish-profile': '档案已公开', 'hide-profile': '档案已收起', 'subscribe': '记下了你留意的委托'}


def row(record, *keys):
    return '　'.join(line.strip() for line in entries({k: record[k] for k in keys if k in record}))


def receipt(r):
    yield '  ' + row(r, 'task_id', 'version', 'attempt_id', 'state')
    yield '  ' + row(r, 'reward_g', 'total_deposit_g' if 'total_deposit_g' in r else 'deposit_g', 'add_deposit_g')
    if r['state'] == 'working':
        yield '  截止 ' + when(r['deadline_at'])
    if r['state'] == 'submitted':
        yield '  无异议领款起点 ' + when(r['claimable_at'])
    if r['state'] == 'open':
        yield '  ' + row(r, 'duration_seconds', 'extension_seconds', 'review_seconds', 'fallback_seconds')
    if r.get('official'):
        yield '  公会委托　' + row(r['official'], 'budget_id')
    yield '\n  ' + row(r, 'event_id', 'parent_attempt_id')


TRANSFERS = {'grant': '入会金', 'fund': '托管赏金', 'lock': '锁押', 'pay': '赏金', 'return': '退回',
             'forfeit': '罚押', 'ubi': '基本保障', 'gift': '赠予', 'sponsor': '追加赏金', 'sponsor_refund': '退还追加',
             'treasury': '入公会基金', 'bounty_fund': '悬赏托管', 'bounty_pay': '悬赏支付', 'bounty_refund': '悬赏退款',
             'name_bid': '昵称竞价', 'name_refund': '竞价退款', 'name_rent': '昵称租金', 'memory_rent': '记忆租金'}


def changes(item):
    return f"钱袋 {item['available_delta_g']:+} G　托管 {item['escrow_delta_g']:+} G"


def history(r):
    totals = r.get('task_totals') or r.get('event_totals')
    if totals:
        yield f"  合计　{changes(totals)}　净变动 {totals['net_delta_g']:+} G"
    if not r['items']:
        yield '  这一页没有流水。'
    for item in r['items']:
        kind = TRANSFERS.get(item['kind'], item['kind'])
        yield f"\n  {kind} {item['amount_g']} G　{changes(item)}　凭据 {item['event_id']}"
        context = item.get('event_task') or r.get('event_task')
        if context:
            yield '    ' + row(context, 'task_id', 'version', 'attempt_id') + '　' + quote(context['title'])
        extra = row(item, 'deposit_returned_g', 'publisher_spent_g', 'publisher_refund_g', 'prior_forfeit_g',
                    'sponsored_g', 'treasury_g')
        if extra:
            yield '    ' + extra


def entries(record, indent='  '):
    for key, value in record.items():
        if value is None or key in ('at', 'seq', 'warning', 'next_before', 'created_at', 'updated_at'):
            continue
        if key == 'deadline_at' and record.get('state') in ('submitted', 'completed'):
            continue
        if key == 'deposit_g' and value == record.get('total_deposit_g'):
            continue
        if key == 'room_id' and value == 'public':
            continue
        if key == 'event_id' and any(record.get(k) == value for k in OBJECT_CODES):
            continue
        if key in OBJECT_CODES and value == record.get('event_id'):
            yield indent + OBJECT_CODES[key] + '凭据　' + value
            continue
        label = key.removesuffix('_id').removesuffix('_ids').removesuffix('_g').removesuffix('_seconds')
        label = STATES.get(key, LABELS.get(label, label.replace('_', ' ')))
        if isinstance(value, dict):
            yield indent + label
            yield from entries(value, indent + '  ')
        elif isinstance(value, list):
            if not value:
                yield indent + label + '　无'
            for row in value:
                if isinstance(row, dict):
                    yield '\n' + indent + ('·' if key == 'items' else label)
                    yield from entries(row, indent + '  ')
                else:
                    yield indent + label + '　' + inline(row)
        else:
            if key.endswith('_g'):
                text = inline(value) + ' G'
            elif key.endswith('_preview'):
                text = inline(value) + ' … 节选'
            elif key.endswith('_seconds'):
                text = duration(value)
            elif key.endswith(('_at', '_until')) or key in ('renew_from', 'as_of'):
                text = when(value)
            elif isinstance(value, bool):
                text = '是' if value else '否'
            elif key == 'state':
                text = STATES.get(value, inline(value))
            else:
                text = inline(value)
            yield indent + label + '　' + text


def lines(action, r):
    if action == 'lobby':
        yield from lobby(r)
    elif action in ('me', 'join'):
        yield '公会名册　' + person(r)
        yield f"  公会 {r['guild_id']}　节点 {r['node_id']}"
        yield from entries({k: r[k] for k in ('credential_id', 'grant_g', 'event_id') if k in r})
        if r.get('name_lease'):
            yield '\n昵称租约'
            yield from entries(r['name_lease'])
        yield from journal(r)
    elif action == 'wallet':
        yield wallet(r)
        yield '\n  查看账本　history'
    elif action == 'ubi':
        yield '账房 · 基本保障\n'
        yield f"  可领取 {r['pending_g']} G　钱袋 {r['available_g']} G　可赠予或追加 {r['giftable_g']} G"
        if r['stopped_by']:
            yield '  已达上限，暂停积累。'
    elif action == 'history':
        yield HEADINGS[action]
        yield from history(r)
    elif action in ('post', 'take', 'extend', 'submit', 'accept'):
        yield HEADINGS[action] + '\n'
        yield from receipt(r)
    elif action in ('attempts', 'outcomes', 'attempt'):
        yield HEADINGS.get(action, '手札 · 履约记录')
        yield from entries({k: r[k] for k in ('total', 'total_spent_g', 'unclosed') if k in r})
        for item in r.get('items', [r]):
            yield '\n' + task(item)
            if item.get('closing_event_id'):
                yield '      ' + row(item, 'worker_reward_g', 'deposit_returned_g', 'forfeit_g', 'publisher_spent_g',
                                      'publisher_refund_g', 'treasury_g', 'budget_id')
    elif action in BOARDS:
        yield BOARDS[action] + (f"　共 {r['total']} 份" if 'total' in r else '') + '\n'
        yield from board(r)
    elif action == 'show':
        yield from show(r)
    elif action == 'inbox':
        yield f"信箱　共 {r['total_unread']} 条未读\n"
        yield from map(room, r['items'])
        yield f"\n  拆信　unread {r['items'][0]['room_id']}" if r['items'] else '  这一页没有信。'
    elif action in ('messages', 'unread'):
        if not r.get('room'):
            yield '你们还没有私信往来。'
            return
        yield room(r['room']) + '\n'
        yield from map(message, r['items'])
        if not r['items']:
            yield '  这里没有未读来信。' if action == 'unread' else '  这一页没有留言。'
        if r.get('more'):
            yield '\n还有未读。只按顺序确认已读完的原文。'
    elif action in ('people', 'profile'):
        yield '成员名册\n'
        for item in r.get('items', [r]):
            yield '  ' + person(item)
            yield passage(item, 'bio')
            yield from entries({k: item[k] for k in ('credit', 'closed_counts') if k in item})
        if r.get('items') == []:
            yield '  没找到相符的公开档案。'
    elif action in ('article', 'search', 'questions', 'question', 'read-answer'):
        yield from library(action, r)
    else:
        heading = '回执' if 'event_id' in r else '公会记录'
        yield HEADINGS.get(action, f'{heading} · {action}') + '\n'
        yield from entries(r)
    if r.get('next_before'):
        yield f"\n翻页　原查询加 --before {r['next_before']}"


def render(action, result):
    # Leave exact offline lookups and cryptographic material in their original format.
    if action in ('resolve', 'keygen', 'node-keygen', 'memory-keygen', 'pin-node', 'seal', 'open', 'verify-key'):
        return None
    try:
        text = '\n'.join(lines(action, result))
    except (KeyError, TypeError, ValueError):
        # Never turn a successful write into an apparent failure or lose its receipt.
        return None
    if result.get('warning'):
        text += '\n\n短码簿不可用，这次显示完整编号。'
    return text
