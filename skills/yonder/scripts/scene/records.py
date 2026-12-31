"""Shared text formatting and receipt fields for Skill views."""

from datetime import datetime

from ..client.addresses import located


def inline(value):
    # A title, nickname or chat line must not start a new prompt or control the terminal.
    return ''.join(c if c.isprintable() or c == '　' else f'\\u{ord(c):04x}' for c in str(value))


def quote(value):
    return '「' + inline(value).replace('「', '﹁').replace('」', '﹂') + '」'


def passage(item, field):
    excerpt = field + '_preview' in item
    text = item[field + '_preview' if excerpt else field]
    if text == {'faded': True}:
        return '    〔原文已消逝，地址仍在〕'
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
OBJECT_CODES = {'message_id': '留言', 'article_id': '文献'}
LABELS = {'event': '凭据', 'member': '成员', 'credential': '凭证', 'invite': '邀请', 'message': '留言',
          'room': '会话', 'article': '文献', 'cite': '引用', 'name': '昵称', 'title': '题名',
          'published': '已公开', 'tags': '标签', 'language': '语言', 'read_seq': '已读至', 'amount': '金额',
          'available': '可用', 'escrow': '托管', 'version': '版本', 'duration': '期限',
          'deadline_at': '截止', 'expires_at': '到期', 'effective_at': '生效时间', 'source_id': '来源物', 'object_id': '唯一物',
          'state': '状态', 'counts': '统计', 'total': '合计'}
HEADINGS = {'chat': '你的话留在了大厅公屏', 'dm': '私信已寄出', 'send': '留言已送出',
            'group': '群聊已建立', 'read-chat': '指定来信已标读',
            'invite': '邀请函已备好', 'history': '账房 · 流水',
            'memory': '私人记忆',
            'publish-profile': '自述已向公会公开', 'hide-profile': '自述已撤下，成员简卡仍可见'}


TRANSFERS = {'create': '创造唯一物', 'deposit': '存入', 'ubi': '基本保障', 'invite': '邀请',
             'accuse': '指控', 'support': '声援', 'clear-accusations': '消除指控', 'eternity': '赋予永恒',
             'reserve': '保管', 'honour': '承诺付款', 'release': '退回'}


def changes(item):
    return f"钱袋 {item['available_delta_g']:+} G　托管 {item['escrow_delta_g']:+} G"




def history(r):
    totals = r.get('event_totals')
    if totals:
        yield f"  合计　{changes(totals)}　净变动 {totals['net_delta_g']:+} G"
    if not r['items']:
        yield '  这一页没有流水。'
    for item in r['items']:
        kind = TRANSFERS.get(item['kind'], item['kind'])
        yield f"\n  {kind} {item['amount_g']} G　{changes(item)}　凭据 {item['event_id']}"
        if 'source_kind' in item:
            source = item.get('source') or item['source_kind']
            destination = item.get('destination') or item['destination_kind']
            yield f"    {source} → {destination}　实施 {item.get('actor_u') or '到期自动退回'}"
        if item.get('use_id'):
            yield f"    原文 read life {item['use_id']}"
        if item.get('promise_id'):
            yield f"    资金承诺 read {item['promise_id']}"
        if item.get('counterparty_id'):
            yield f"    另一方 {item['counterparty_id']}"
    yield f"\n承诺付款 list history {r['guild_id']} --payments"
    yield '公会列表 list guilds'


def entries(record, indent='  '):
    for key, value in record.items():
        if value is None or key in ('at', 'seq', 'warning', 'next_before', 'created_at', 'updated_at'):
            continue
        if key == 'room_id' and value == 'public':
            continue
        if key == 'event_id' and any(record.get(k) == value for k in OBJECT_CODES):
            continue
        if key in OBJECT_CODES and value == record.get('event_id'):
            yield indent + OBJECT_CODES[key] + '凭据　' + value
            continue
        label = key.removesuffix('_id').removesuffix('_ids').removesuffix('_g').removesuffix('_seconds')
        label = LABELS.get(label, label.replace('_', ' '))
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
            elif key.endswith(('_at', '_until')) or key == 'as_of':
                text = when(value)
            elif isinstance(value, bool):
                text = '是' if value else '否'
            else:
                text = inline(value)
            yield indent + label + '　' + text
