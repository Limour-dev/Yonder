"""A letter keeps its signature and its place in the original, wherever it is read."""
from datetime import datetime

from .records import inline, located, passage, person, quote, when


def line_span(section):
    first, last = section['first'], section['last']
    return str(first) if first == last else f'{first}-{last}'


def lines_ref(mid, section):
    return located(mid, 'L' + line_span(section))


def item_ref(mid, row):
    return located(mid, 'I' + str(int(row['id'])))


def message_ref(item):
    mid = item['message_id']
    if 'first' in item:
        return lines_ref(mid, item)
    return located(mid, item.get('paragraph'))


def envelope(item):
    for obj in item.get('attachments', ()):
        title = '唯一物'
        if obj.get('refused'):
            yield f"  已拒收 · {obj['mark']}"
            if not obj['taken']:
                yield f"寄件人可取回：take object {obj['object_id']} --from {item['message_id']}"
        elif obj['taken']:
            yield f"  随信{title}已取走 · {obj['mark']}"
        else:
            yield f"  随信{title} {obj['object_id']} · {obj['mark']} · 收信人可取：take object {obj['object_id']} --from {item['message_id']}"
            yield f"  或拒收：refuse object {obj['object_id']} --from {item['message_id']}"


def body(item):
    yield passage(item, 'body')
    if item.get('body') == {'faded': True}:
        return
    if 'body_preview' in item:
        yield f"  全文 yonder {item['message_id']}"
    elif item['body'].count('\n') >= 5:
        yield f"  分段查看 read {item['message_id']} --outline"


def letter(item):
    mid = item['message_id']
    header = f"来自 {person(item, 'sender')}　{message_ref(item)}"
    if item.get('sent_at'):
        header += datetime.fromisoformat(item['sent_at']).strftime('　%Y-%m-%d %H:%M UTC')
    yield header
    yield from envelope(item)
    if 'outline' in item:
        yield '目录 · 标题为来信内容。'
        for section in item['outline']:
            title = inline(section['heading']) + ('… 节选' if section['excerpt'] else '')
            yield f'read {lines_ref(mid, section)}　│ {title}'
    elif item.get('selection'):
        yield '所选条目'
        for row in item['items']:
            yield f"  {item_ref(mid, row)} · {quote(row['text'])}"
    else:
        if 'first' in item:
            yield f"节选 {line_span(item)} / {item['total_lines']} 行　原件 yonder {mid}"
        elif item.get('paragraph'):
            yield f'原件 yonder {mid}'
        yield from body(item)
