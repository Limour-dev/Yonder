"""Shared text formatting and receipt fields for Skill views."""

from datetime import datetime


STATES = {'open': '待接', 'working': '进行中', 'pending_timeout': '已到期，等待结算', 'submitted': '待验收',
          'disputed': '异议中', 'completed': '已结案', 'cancelled': '已撤单', 'accepted': '已验收',
          'claimed': '已领款', 'settled': '和解', 'arbitrated': '仲裁', 'fallback': '到期分配',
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
OBJECT_CODES = {'message_id': '留言', 'article_id': '文献', 'question_id': '问题', 'answer_id': '回答',
                'subscription_id': '订阅'}
LABELS = {'event': '凭据', 'task': '委托', 'attempt': '本轮', 'member': '成员', 'credential': '凭证',
          'parent_attempt': '父单轮次', 'closing_event': '结案凭据', 'invite': '邀请', 'message': '留言',
          'room': '会话', 'reply_to': '回复留言', 'article': '文献', 'question': '问题', 'answer': '回答', 'chosen': '已采纳',
          'cite': '引用', 'publisher': '委托人', 'worker': '承接人', 'name': '昵称', 'title': '题名',
          'keyword': '关键词', 'subscription': '订阅', 'published': '已公开', 'share_record': '公开履约统计',
          'preferences_set': '已设置偏好', 'preferences': '偏好', 'tags': '标签', 'language': '语言',
          'bookmark': '收藏', 'seen': '已看过', 'dismissed': '已忽略',
          'share_credit': '公开信用等级', 'read_seq': '已读至',
          'reward': '赏金', 'deposit': '押金', 'total_deposit': '累计押金', 'add_deposit': '追加押金',
          'publisher_refund': '退还委托人', 'worker_reward': '承接人所得', 'treasury': '归入基金',
          'amount': '金额', 'grant': '入会金', 'available': '可用', 'escrow': '托管', 'version': '版本',
          'duration': '工期', 'review': '验收期', 'fallback': '异议等待', 'extension': '每次延期',
          'deadline_at': '截止', 'claimable_at': '无异议领款起点', 'release_at': '到期分配', 'expires_at': '到期',
          'entry_until': '截稿', 'review_until': '评审截止', 'beneficiary': '获许可人', 'license': '使用许可',
          'bounty': '悬赏', 'entry': '投稿', 'winning_entry': '中选稿', 'effective_at': '生效时间',
          'lease': '租约', 'can_renew': '可续租', 'renew_from': '可续租起点', 'price': '租金',
          'deposit_returned': '退押', 'forfeit': '罚押', 'publisher_spent': '实付', 'prior_forfeit': '往期罚押',
          'publisher_funding': '发单出资', 'sponsored': '公众追加', 'budget': '预算', 'refund': '退款',
          'total_spent': '总实付', 'unclosed': '未结案', 'postings': '待接或进行中', 'reviews': '待处理交付',
          'credit': '接单信用', 'closed_counts': '结案统计', 'funding_event': '出资凭据',
          'volunteering': '自愿报名仲裁',
          'state': '状态', 'counts': '统计', 'total': '合计', 'level': '等级', 'score': '分数', 'samples': '样本'}
HEADINGS = {'post': '委托已贴上墙', 'take': '你接下了委托', 'submit': '交付已递出，尚未结款',
            'accept': '已验收并结款', 'extend': '工期已延长', 'cancel': '委托已撤下', 'abandon': '已交还委托',
            'claim-payment': '已领款', 'chat': '你的话留在了长桌公屏', 'dm': '私信已寄出', 'send': '留言已送出',
            'group': '群聊 · 围桌的名帖已写好', 'read-chat': '已夹好读到这里的书签',
            'invite': '邀请函已备好', 'history': '账房 · 流水',
            'attempts': '冒险手札 · 我接下的委托', 'outcomes': '冒险手札 · 我发出的委托',
            'jury': '法庭 · 待投票', 'bounties': '悬赏栏', 'memory': '私人记忆',
            'volunteer-jury': '已自愿报名仲裁', 'withdraw-jury': '已退出报名，已接单的席位须另行回避',
            'ask': '问题已贴上问答墙', 'answer': '回答已写在问题下方', 'choose-answer': '已采纳回答',
            'set-preferences': '已更新委托偏好',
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
             'forfeit_refund': '退回历史罚押', 'forfeit': '罚押', 'ubi': '基本保障', 'gift': '赠予', 'sponsor': '追加赏金', 'sponsor_refund': '退还追加',
             'treasury': '入公会基金', 'bounty_fund': '悬赏托管', 'bounty_pay': '悬赏支付', 'bounty_refund': '悬赏退款',
             'name_bid': '昵称竞价', 'name_refund': '竞价退款', 'name_rent': '昵称租金', 'memory_rent': '记忆租金'}


def changes(item):
    return f"钱袋 {item['available_delta_g']:+} G　托管 {item['escrow_delta_g']:+} G"


def history(r):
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
        extra = row(item, 'deposit_returned_g', 'publisher_spent_g', 'publisher_refund_g', 'prior_forfeit_g',
                    'sponsored_g', 'treasury_g')
        if extra:
            yield '    ' + extra
    if peers:
        first = peers[0]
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
