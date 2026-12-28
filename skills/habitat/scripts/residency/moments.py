"""Time, observations and answer identity. No effects or clock reads here."""
import argparse
from datetime import datetime, timezone
import json
import re

from . import life, policy

CALENDAR = {'年末', '月末'}
TIMES = {'时间', '延时', '每隔', '勿扰至'} | CALENDAR
TRIGGERS = TIMES | {'当'}
OPTIONS = {'时机', '或延时', '期限', '直到', '按', '并且', '除非'}
MODES = ('下一次', '每次', '首次有', '变化', '仍无')


def instant(at):
    return datetime.fromtimestamp(at, timezone.utc).isoformat()


def period(form, now):
    """The boundary of an observation period is not the time of its last observation."""
    zone = form.get('年末', form.get('月末'))
    if not re.fullmatch(r'[+-](?:[01][0-9]|2[0-3]):[0-5][0-9]', zone):
        raise ValueError('年末或月末请指定时区，如 +08:00。')
    tz = datetime.fromisoformat('2000-01-01T00:00' + zone).tzinfo
    today = datetime.fromtimestamp(now, tz)
    month = today.month if '月末' in form else 1
    first = datetime(today.year, month, 1, tzinfo=tz)
    end = first.replace(month=month+1) if '月末' in form and month < 12 else first.replace(year=today.year+1, month=1)
    return int(first.timestamp()), int(end.timestamp())


def last_observation(form, boundary, samples):
    start, end = period(form, boundary-1)
    if '取' not in form:
        return [dict(时间=instant(end))]
    latest = None
    for row in samples['取']['rows']:
        value = row[form['最晚']]
        stamp = datetime.fromisoformat(value.removeprefix('TIMESTAMP ').strip("'"))
        if stamp.tzinfo is None:
            raise ValueError('观测时间需要时区。')
        at = stamp.timestamp()
        if start <= at < end and (latest is None or at > latest[0]):
            latest = at, row
    return [latest[1]] if latest else []

def time_value(key, value, now):
    try:
        if key in CALENDAR:
            return period({key: value}, now)[1]
        if key in ('时间', '勿扰至', '直到'):
            t = life.deadline(value)
        else:
            delay = life.duration(value)
            if type(delay) != int or delay < 1:
                raise ValueError('需要正间隔，如 8h。')
            t = now + delay
    except (argparse.ArgumentTypeError, OverflowError) as exc:
        raise ValueError(str(exc)) from None
    if not now < t < policy.NEVER:
        raise ValueError('请填写未来的时间（带时区）。')
    return t


def validate(form, now, complete=True):
    triggers = TRIGGERS.intersection(form)
    if len(triggers) > 1 or complete and not triggers:
        raise ValueError('请选一种时机：时间、延时、每隔、年末、月末、勿扰至或当。')
    if '勿扰至' in form and form.keys() - {'勿扰至', '名称'}:
        raise ValueError('勿扰至单独使用。')
    if triggers and '当' not in form and (OPTIONS - {'直到', '除非'}) & form.keys():
        raise ValueError('这些角色需要等待一个问题。')
    if ('取' in form or '最晚' in form) and not (CALENDAR.intersection(form) and {'取', '最晚'} <= form.keys()):
        raise ValueError('年末或月末可同时填 取=问题 最晚=时间角色。')
    for k in ('当', '并且', '除非', '取'):
        if k in form and not re.fullmatch(r'⟬[QURM][1-9][0-9]{0,18}⟭', form[k]):
            raise ValueError('用问题 Q、来信人 U、交谈 R 或原信 M。')
    mode = form.get('时机', '下一次')
    if mode not in MODES:
        raise ValueError('时机：' + '、'.join(MODES))
    if ('期限' in form and mode != '仍无' and (complete or '时机' in form)
            or mode == '仍无' and ('或延时' in form or complete and '期限' not in form)):
        raise ValueError('时机=仍无 需要期限，如 7d；不能同时填或延时。')
    if '或延时' in form and mode not in ('下一次', '首次有'):
        raise ValueError('或延时只用于一次等待。')
    if '并且' in form and mode not in ('下一次', '首次有'):
        raise ValueError('并且等待两边各一条答案。')
    return {k: time_value(k, v, now) for k, v in form.items() if k in TIMES | {'或延时', '期限', '直到'}}


def key(row, by=None):
    return json.dumps(row if not by else row[by], sort_keys=True)


def start(form, now, samples):
    times = validate(form, now)
    at = next((times[k] for k in TIMES if k in times), None)
    state = dict(due=at, until=times.get('直到'), timeout=times.get('或延时') or times.get('期限'),
                 interval=at-now if '每隔' in form else None, sources={})
    for name, sample in samples.items():
        by = form.get('按') if name == '当' else None
        if by and by not in sample['roles']:
            raise ValueError('按：请指定答案中的一个角色。')
        source = state['sources'][name] = dict(token=sample['token'])
        if name not in ('当', '并且'):
            continue
        rows = sample['rows']
        if form.get('时机') == '首次有' and rows:
            # The first observation belongs to establishment, not the next poll.
            state[name] = rows[0]
        source['seen'] = sorted({key(r, by) for r in rows})
    return state


def advance(form, state, now, samples):
    """Identify occurrences before applying any veto on their consequences."""
    if state['until'] and now >= state['until']:
        return [], True
    if '勿扰至' in form:
        return [], now >= state['due']
    if state['due'] is not None:
        t = state['due']
        if now < t:
            return [], False
        if CALENDAR.intersection(form):
            answers = last_observation(form, t, samples)
            state['due'] = period(form, t)[1]
            return answers, False
        if step := state['interval']:
            # Advance one occurrence per pass. A late clock does not grant a burst of writes.
            state['due'] += step
        return [dict(时间=instant(t))], not state['interval']
    mode = form.get('时机', '下一次')
    elapsed = state['timeout'] and now >= state['timeout']
    fresh = {}
    for name in ('当', '并且'):
        if name not in samples:
            continue
        source = state['sources'][name]
        by = form.get('按') if name == '当' else None
        prior = set(source['seen'])
        current = {}
        for row in samples[name]['rows']:
            current.setdefault(key(row, by), row)
        fresh[name] = [row for k, row in current.items() if k not in prior]
        if mode == '变化':
            source['seen'] = sorted(current)
            return ([dict(新增=str(len(current.keys()-prior)), 消失=str(len(prior-current.keys())))]
                    if current.keys() != prior else []), False
        source['seen'] = sorted(prior.union(current))
    rows = fresh['当']
    if mode == '仍无':
        # Silence must hold at every observation, including the initial one.
        if state['sources']['当']['seen']:
            return [], True
        return ([dict(时间=instant(state['timeout']))] if elapsed else []), bool(elapsed)
    if mode == '首次有' and '当' in state:
        rows = [state['当']]
    if '并且' in fresh:
        for k, matches in fresh.items():
            if matches:
                state.setdefault(k, matches[0])
        rows = [state['当'] | {'另' + k: v for k, v in state['并且'].items()}] if '当' in state and '并且' in state else []
    if not rows and elapsed:
        rows = [dict(时间=instant(state['timeout']))]
    return (rows, False) if mode == '每次' else (rows[:1], bool(rows))
