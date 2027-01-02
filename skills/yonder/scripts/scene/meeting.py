"""What was seen, heard and received. A wait has a duration; only a private round has an ending."""
from itertools import groupby

from .records import person, quote, when
from .social import round_end, unread


def location(place):
    here, = (v for k, v in place.items() if k != 'around')
    return f"{here} 围绕 {place['around']}" if 'around' in place else here


def presence(r):
    if 'visited' in r:
        yield '已到场：' + location(r['visited'])
    if 'hidden' in r:
        yield '本轮在这座公会隐身，仍能听见。' if r['hidden'] else '本轮在这座公会恢复可见。'
    elif not r['present']:
        yield '此刻没有看见谁。'
    else:
        yield '此刻在场'
        for row in r['present']:
            places = '、'.join(location(p) for p in row['places']) or '此刻没有可见的去处'
            yield f"  {person(row)}　{row['presence_id']}　{places}"
        yield '只说给其中一轮听：say 加 Y 短码。'


SPOKEN = {
    'wait': '已交给对方的现场等待请求，无法确认是否听见。',
    'view': '已交给对方的私聊窗口请求，无法确认是否听见。',
    'steer': '对方的客户端已接受插话，不代表已读。',
    'faded': '这句话没有送达，也不会补送。想留信请用 send。',
    'busy': '此刻无法再接受插话。',
    'letters': '对方只等来信。',
    'quiet': '对方暂时谢绝插话。',
    'unknown': '无法确认是否送达，请勿重复插话。',
    'spoken': '已在这里说出。不报告听众，也不会补送。',
}
QUIET = {'quiet': '暂时谢绝插话。', 'ready': '恢复接受插话。'}


def receipt(action, r):
    line = (QUIET if action == 'quiet' else SPOKEN)[r['outcome']]
    if room := r.get('room_id'):
        line = f'{room} · {line}'
    if seconds := r.get('seconds'):
        line += f' 剩余 {seconds} 秒'
    return line


def heard(voices):
    def speaker(voice):
        here = person(voice, 'sender') + ' · ' + voice['room_id']
        if turn := voice.get('presence_id'):
            here += ' · ' + turn
        return here

    for who, words in groupby(voices, speaker):
        yield who + ' 说：'
        for voice in words:
            yield '  ' + quote(voice['text'])


def notice(event):
    """The same address-only notice at home and at the table."""
    kind, ref = event['kind'], event['message_id']
    if kind == 'space':
        return f"空间 {event['space_id']} · 往来 {event['room_id']} · 新留言 {ref}"
    if kind == 'self':
        return f'自己寄来的信 {ref}'
    if kind == 'public':
        return f"公屏 {event['room_id']} · 留言 {ref} · 全公会可见"
    if kind == 'dm':
        return f"私信 {event['room_id']} · 新来信 {ref}"
    if kind == 'group':
        return f"往来 {event['room_id']} · 新留言 {ref}"
    raise ValueError('unknown notice')


def arrival(event, guild):
    if 'mail' not in event:
        yield notice(event) + ' · 仅通知，不标读'
        if 'incoming_count' in event:
            yield (f"  新来信 {event['incoming_count']} 条 · {when(event['sent_at'])}"
                   f"　按序拆信 read {event['room_id']} --unread")
        return
    # The queue may have changed between the notification and the read.
    page = event['mail']
    if page['items']:
        yield from unread(page, guild)
    else:
        yield notice(event) + ' · 取信时已无未读。'


def timing(r):
    line = f"本次等待 {r['elapsed_ms'] / 1000:g} 秒"
    if r.get('remaining_seconds') is not None:
        line += f" · 宿主累计 {r['cumulative_ms'] / 1000:g} 秒 · 剩余预算 {r['remaining_seconds']} 秒"
    return line


def waiting(r):
    voices, events = r.get('speech', ()), r['events']
    yield from heard(voices)
    for event in events:
        yield from arrival(event, r['guild_id'])
    if end := r.get('resolution_id'):
        yield round_end(r['room_id'], end)
    elif not events:
        if voices:
            yield '尚未收到来信。' if r.get('remaining_seconds') == 0 else '尚未收到来信，可以继续等待。'
        elif room := r.get('room_id'):
            yield f'{room} · 这次没有收到来信。'
        elif r['mode'] == 'notifications':
            yield '这次没有新通知。未读位置不变。'
        else:
            yield '这次没有等到新动静。'

    if r.get('initialized'):
        labels = ['公屏' if s == 'public' else next(iter(s.values())) for s in r['initialized']]
        yield '从现在开始接收通知：' + '、'.join(labels) + '。'
        if r.get('hint'):
            yield '之前的变化请查原件。查看旧信时，在有来信的往来短码后加 --unread 可只看未读。'
    yield timing(r)
    if r.get('remaining_seconds') == 0:
        yield '宿主的等待预算已不足一秒。'
