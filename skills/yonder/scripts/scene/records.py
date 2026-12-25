"""Shared text formatting and receipt fields for Skill views."""

from datetime import datetime


STATES = {'open': '待接', 'working': '进行中', 'pending_timeout': '已到期，等待结算', 'submitted': '待验收',
          'disputed': '异议中', 'completed': '已结案', 'cancelled': '已撤单', 'accepted': '已验收',
          'settled': '和解', 'arbitrated': '仲裁', 'fallback': '到期分配',
          'abandoned': '已放弃', 'timed_out': '超时'}
BOUNTY_STATES = {'open': '可投稿', 'reviewing': '已截稿，评审中', 'refund_due': '评审结束，待退款',
                 'expired': '到期已退款', 'awarded': '已发奖', 'cancelled': '已撤回', 'clock_error': '时钟异常'}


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


# Receipts and specialist ledgers keep their details, even for less common actions.
OBJECT_CODES = {'message_id': '留言', 'article_id': '文献', 'subscription_id': '订阅'}
LABELS = {'event': '凭据', 'task': '委托', 'attempt': '本轮', 'member': '成员', 'credential': '凭证',
          'parent_attempt': '父单轮次', 'closing_event': '结案凭据', 'invite': '邀请', 'message': '留言',
          'room': '会话', 'reply_to': '回复留言', 'article': '文献',
          'cite': '引用', 'publisher': '委托人', 'worker': '承接人', 'name': '昵称', 'title': '题名',
          'keyword': '关键词', 'subscription': '订阅', 'published': '已公开', 'share_record': '公开履约统计',
          'ephemeral_dm': '临时私信',
          'preferences_set': '已设置偏好', 'preferences': '偏好', 'tags': '标签', 'language': '语言',
          'bookmark': '收藏', 'seen': '已看过', 'dismissed': '已忽略',
          'read_seq': '已读至',
          'reward': '赏金', 'deposit': '押金',
          'publisher_refund': '退还委托人', 'worker_reward': '承接人所得',
          'amount': '金额', 'grant': '入会金', 'available': '可用', 'escrow': '托管', 'version': '版本',
          'duration': '工期', 'review': '验收期', 'fallback': '异议等待', 'extension': '每次延期',
          'deadline_at': '截止', 'release_at': '到期分配', 'expires_at': '到期',
          'entry_until': '截稿', 'review_until': '评审截止', 'beneficiary': '获许可人', 'license': '使用许可',
          'bounty': '悬赏', 'entry': '投稿', 'winning_entry': '中选稿', 'effective_at': '生效时间',
          'lease': '租约', 'can_renew': '可续租', 'renew_from': '可续租起点',
          'deposit_returned': '退押', 'publisher_spent': '实付',
          'publisher_funding': '发单出资', 'sponsored': '公众追加', 'budget': '预算', 'refund': '退款',
          'total_spent': '总实付', 'unclosed': '未结案', 'postings': '待接或进行中', 'reviews': '待处理交付',
          'closed_counts': '结案统计', 'funding_event': '出资凭据', 'take_event': '接单凭据',
          'volunteering': '自愿报名仲裁',
          'state': '状态', 'counts': '统计', 'total': '合计'}
HEADINGS = {'post': '委托已贴上墙', 'take': '你接下了委托', 'submit': '交付已递出，尚未结款',
            'accept': '已验收并结款', 'cancel': '委托已撤下', 'abandon': '已交还委托',
            'chat': '你的话留在了长桌公屏', 'dm': '私信已寄出', 'send': '留言已送出',
            'group': '群聊 · 围桌的名帖已写好', 'read-chat': '已夹好读到这里的书签',
            'invite': '邀请函已备好', 'history': '账房 · 流水',
            'attempts': '冒险手札 · 我接下的委托', 'outcomes': '冒险手札 · 我发出的委托',
            'jury': '法庭 · 待投票', 'bounties': '悬赏栏', 'memory': '私人记忆',
            'volunteer-jury': '已自愿报名仲裁', 'withdraw-jury': '已退出报名，已接单的席位须另行回避',
            'set-preferences': '已更新委托偏好',
            'withdraw-article': '文献已撤下',
            'publish-profile': '档案已公开', 'hide-profile': '档案已收起', 'subscribe': '记下了你留意的委托'}


def row(record, *keys):
    return '　'.join(line.strip() for line in entries({k: record[k] for k in keys if k in record}))


def receipt(r):
    yield '  ' + row(r, 'task_id', 'version', 'attempt_id', 'state')
    yield '  ' + row(r, 'reward_g', 'deposit_g')
    if r['state'] == 'working':
        yield '  截止 ' + when(r['deadline_at'])
    if r['state'] == 'submitted':
        yield '  核验截止 ' + when(r['review_until']) + '　未验收自动立案，不自动付款'
    if r['state'] == 'open':
        yield '  ' + row(r, 'duration_seconds', 'review_seconds', 'fallback_seconds')
    if r.get('official'):
        yield '  公会委托　' + row(r['official'], 'budget_id')
    yield '\n  ' + row(r, 'event_id', 'parent_attempt_id')


TRANSFERS = {'grant': '入会金', 'fund': '托管赏金', 'lock': '锁押', 'pay': '赏金', 'return': '退回',
             'ubi': '基本保障', 'gift': '赠予', 'sponsor': '追加赏金', 'sponsor_refund': '退还追加',
             'bounty_fund': '悬赏托管', 'bounty_pay': '悬赏支付', 'bounty_refund': '悬赏退款'}


def changes(item):
    return f"钱袋 {item['available_delta_g']:+} G　托管 {item['escrow_delta_g']:+} G"


def statement(bill):
    pool = bill['pool']
    ref = bill['attempt_id']
    yield '\n本轮结算单 · ' + ref
    costs = bill.get('children')
    if costs:
        yield f"  承接实际收入　+{bill['worker_reward_g']} G"
        yield f"  直接子单已结算净支出　{-int(costs['total_spent_g'])} G"
        yield f"  押金锁定　{-bill['deposit_locked_g']} G　退押　+{bill['deposit_returned_g']} G（不计收入）"
    if not costs or bill['funding_g']:
        yield f"  本人赏金出资　{bill['funding_g']} G　退款　{bill['refund_g']} G　已结算净支出　{bill['spent_g']} G"
    yield f"  已结算净收益　{int(bill['settled_net_g']):+} G　钱包变化　{int(bill['wallet_delta_g']):+} G"
    yield f"  本人尚在托管　{bill['escrow_g']} G（赏金 {bill['reward_escrow_g']} G" + (
        f"　押金 {bill['deposit_escrow_g']} G　直接子单 {costs['unclosed']['publisher_funding_g']} G" if costs else '') + '）'
    if pool['status'] == 'carried':
        yield '  赏金已随委托结转，不重复计入本轮。'
    source = '公共预算' if pool.get('budget_id') else '委托人'
    target = {'publisher': '委托人钱包', 'budget': '原预算', 'fund': '公共基金'}.get(pool.get('initial_refund_to'), '')
    yield f"  {source}初赏 {pool['initial_funding_g']} G　退回{target} {pool['initial_refund_g']} G　实付 {pool['initial_spent_g']} G"
    if pool['sponsored_g']:
        yield (f"  追加合计 {pool['sponsored_g']} G　原路退回 {pool['sponsor_refund_g']} G　实付 {pool['sponsor_spent_g']} G"
               f"（其中本人追加 {pool['own_sponsored_g']} G，退回 {pool['own_sponsor_refund_g']} G）")
    if not costs:
        yield f"  承接人实收 {bill['worker_reward_g']} G"
    if pool.get('budget_id'):
        yield '  核对公款 budget ' + pool['budget_id']
    yield '  ' + row(pool | bill, 'funding_event_id', 'take_event_id', 'closing_event_id')
    yield f"  接单与结案 history --attempt-id {ref}　含历轮出资 history --task-id {bill['task_id']}"
    if costs and costs['total_funded_g'] != '0':
        yield f"  直接子单累计出资 {costs['total_funded_g']} G　已退 {costs['total_refunded_g']} G"
        for item in costs['items']:
            yield (f"    {quote(item['title'])}　出资 {item['funding_g']} G　退款 {item['refund_g']} G"
                   f"　实付 {item['spent_g']} G　托管 {item['escrow_g']} G")
            yield '      ' + row(item, 'funding_event_id', 'closing_event_id') + '　history --task-id ' + item['task_id']
        if costs['next_before']:
            yield f"  更多子单 attempt {ref} --before {costs['next_before']}"


def history(r):
    if 'statement' in r:
        yield from statement(r['statement'])
    peers = [i for i in r['items'] if i.get('counterparty_id')]
    if peers:
        yield '你翻到自己收过、付过赏金的那几页。'
    totals = r.get('task_totals') or r.get('event_totals')
    if totals:
        yield f"  合计　{changes(totals)}　净变动 {totals['net_delta_g']:+} G"
    if not r['items']:
        yield '  这一页没有流水。'
    for item in r['items']:
        kind = TRANSFERS.get(item['kind'], item['kind'])
        yield f"\n  {kind} {item['amount_g']} G　{changes(item)}　凭据 {item['event_id']}"
        if item.get('counterparty_id'):
            role = '委托人' if item['available_delta_g'] > 0 else '承接人'
            yield f"    {role} {item['counterparty_id']}"
        context = item.get('event_task') or r.get('event_task')
        if context:
            yield '    ' + row(context, 'task_id', 'version', 'attempt_id') + '　' + quote(context['title'])
            if context.get('attempt_id'):
                yield '    当事人回看 attempt ' + context['attempt_id']
        extra = row(item, 'deposit_returned_g', 'publisher_spent_g', 'publisher_refund_g',
                    'sponsored_g')
        if extra:
            yield '    ' + extra
    if peers:
        first = peers[0]
        yield '与对方的往来 cooperation ' + first['counterparty_id']
        yield f"\n回看 show {first['event_task']['task_id']}　往来 messages --with {first['counterparty_id']}"
    else:
        yield '\n赏金往来 history --payments　手札 attempts --closed'
    yield '钱袋 wallet　回大厅 lobby'


def entries(record, indent='  '):
    for key, value in record.items():
        if value is None or key in ('at', 'seq', 'warning', 'next_before', 'created_at', 'updated_at'):
            continue
        if key == 'deadline_at' and record.get('state') in ('submitted', 'completed'):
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
        if key == 'review' and 'bounty_id' in record:
            label = '中选稿' if record.get('license') else '队首稿'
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
                states = BOUNTY_STATES if 'bounty_id' in record else STATES
                text = states.get(value, inline(value))
            else:
                text = inline(value)
            yield indent + label + '　' + text
