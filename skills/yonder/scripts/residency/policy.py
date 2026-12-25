"""Pure wake decisions. All times are explicit UTC seconds."""
from dataclasses import dataclass
import hashlib
import json
from typing import NamedTuple

DAY = 86400


def daily_limit(cfg):
    """Validate the host's timing bounds and resolve the optional quota."""
    for key in ('interval', 'minimum', 'check_timeout'):
        if type(cfg[key]) is not int or not 1 <= cfg[key] <= DAY:
            raise ValueError(f'invalid {key}: expected 1..86400')
    for key in ('timeout', 'repeat_after'):
        if type(cfg[key]) is not int or not 0 <= cfg[key] <= DAY:
            raise ValueError(f'invalid {key}: expected 0..86400')
    limit = cfg['daily_limit']
    if limit is None:
        limit = DAY // cfg['minimum'] + 30
    elif type(limit) is not int or not 1 <= limit <= DAY:
        raise ValueError('invalid daily_limit: expected 1..86400')
    if cfg['minimum'] > cfg['interval']:
        raise ValueError('minimum cannot exceed interval')
    return limit


def eligible(row, cfg, now, *, event=False):
    today = now // DAY
    used = row['used'] if today <= row['day'] else 0
    due = max(row['started'] + cfg['minimum'], row['day'] * DAY)
    if not event and not cfg['wake_check']:
        due = max(due, row['due'])
    if used >= cfg['daily_limit']:
        due = max(due, (row['day'] + 1) * DAY)
    return due, used


def can_start(row, cfg, now, *, event=False):
    if row['result'] in ('running', 'checking', 'stopping'):
        raise ValueError('interrupted session: stop old processes before recover')
    return not row['paused'] and now >= eligible(row, cfg, now, event=event)[0]


class Charge(NamedTuple):
    day: int
    used: int
    started: int
    due: int


def charge(row, cfg, now):
    _, used = eligible(row, cfg, now)
    return Charge(now // DAY, used + 1, now, now + cfg['interval'])


def valid_delay(raw, cfg):
    return 1 <= len(raw) <= 5 and raw.isdigit() and cfg['minimum'] <= int(raw) < cfg['interval']


def next_due(regular, end, delay):
    due = regular if delay is None else min(regular, end + delay)
    return due, int(due < regular)


def matches(events, states):
    return any(e['kind'] != 'task' or e['state'] in states[e['task_id']] for e in events)


def wake_reasons(lobby):
    """Keep the mail identity private. Only labels and counts enter the prompt."""
    chat = lobby['chat']
    counts = (
        ('dm', '未读私信', chat['unread']['dm']),
        ('opportunity', '新委托提醒', lobby['opportunities']['total']),
        ('submitted', '待验收委托', lobby['review_counts']['submitted']),
        ('jury', '待投票仲裁', lobby['jury_count']),
    )
    reasons = {}
    for kind, label, count in counts:
        if type(count) is not int or count < 0:
            raise ValueError('invalid lobby count')
        if not count:
            continue
        key = count
        if kind == 'dm':
            key = chat.get('dm_event')
            if not isinstance(key, str) or len(key) != 64 or any(c not in '0123456789abcdef' for c in key):
                raise ValueError('invalid unread DM digest')
        reasons[f'{kind}:{key}'] = f'{label} {count}'
    return reasons


def parse_check(data):
    invalid = 'check_invalid_output', None
    if len(data) > 1024:
        return invalid
    try:
        reply = json.loads(data.decode('utf8'))
    except (ValueError, RecursionError):
        return invalid
    if reply is False:
        return 'idle', None
    if not isinstance(reply, dict) or reply.get('wake') is not True:
        return invalid
    if reply.keys() == {'wake', 'reason'}:
        reasons = {None: reply['reason']}  # Unkeyed checks always decide for themselves.
    elif reply.keys() == {'wake', 'reasons'}:
        reasons = reply['reasons']
        if not isinstance(reasons, dict) or not reasons:
            return invalid
        if any(not k or k != k.strip() or not k.isprintable() or len(k) > 128 for k in reasons):
            return invalid
    else:
        return invalid
    if any(not isinstance(r, str) or not r.strip() or not r.isprintable() for r in reasons.values()):
        return invalid
    if len('，'.join(reasons.values())) > 120:
        return invalid
    return 'wake', {k: r.strip() for k, r in reasons.items()}


def reminder_keys(reasons, repeat_after):
    if not repeat_after or None in reasons:
        return {}
    return {hashlib.sha256(key.encode()).digest(): label for key, label in reasons.items()}


def pending_reasons(reasons, keyed, expires, now):
    if not keyed:
        return '，'.join(reasons.values()), ()
    pending = tuple(key for key in keyed if key not in expires or expires[key] <= now)
    return '，'.join(keyed[key] for key in pending), pending


@dataclass(frozen=True)
class Plan:
    action: str
    trigger: str = ''
    reminders: tuple[bytes, ...] = ()


def decide(row, cfg, now, *, event=False, check=None):
    """Re-evaluate after a predicate: cancellation wins, then a due appointment."""
    if check and check[0] == 'stopped':
        return Plan('stopped')
    # Preserve a failed predicate's diagnostic even if the clock moved backwards.
    if check and now < row['due'] and check[0] != 'wake':
        return Plan(check[0])
    if not can_start(row, cfg, now, event=event):
        return Plan('idle')
    if now >= row['due']:
        trigger = '预约唤醒（上次的预约已到期）' if row['early'] else '定时唤醒'
        return Plan('wake', trigger + ('，订阅也有变化' if event else ''))
    if event:
        return Plan('wake', '事件唤醒（订阅有变化）')
    if check is None:
        return Plan('check')
    _, reason, reminders = check
    if not reason:
        return Plan('idle')
    trigger = '脚本唤醒 · ' + json.dumps(reason, ensure_ascii=False)
    return Plan('wake', trigger, reminders)
