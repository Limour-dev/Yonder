"""A trigger describes an occasion. Only its history changes as time passes."""
import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import re

from . import life, policy

CALENDAR = {'年末', '月末'}
TRIGGERS = {'时间', '延时', '每隔', '勿扰至', '当'} | CALENDAR
QUESTION_OPTIONS = {'时机', '或延时', '期限', '按', '并且'}
SOURCES = ('当', '并且', '除非', '取')
MODES = ('下一次', '每次', '首次有', '变化', '仍无')


def instant(at):
    return datetime.fromtimestamp(at, timezone.utc).isoformat()


def key(row, by=None):
    return json.dumps(row if not by else row[by], sort_keys=True)


def deadline(name, value, now):
    try:
        if name in ('时间', '勿扰至', '直到'):
            at = life.deadline(value)
        else:
            delay = life.duration(value)
            if type(delay) != int or delay < 1:
                raise ValueError('需要正间隔，如 8h。')
            at = now + delay
    except (argparse.ArgumentTypeError, OverflowError) as exc:
        raise ValueError(str(exc)) from None
    if not now < at < policy.NEVER:
        raise ValueError('请填写未来的时间（带时区）。')
    return at


@dataclass(frozen=True)
class Alarm:
    quiet: bool

    def waiting(self, state):
        return ()

    def roles(self, samples):
        return set() if self.quiet else {'时间'}

    def advance(self, state, now, samples):
        if now < state['due']:
            return [], False
        if self.quiet:
            return [], True
        at = state['due']
        if step := state['interval']:
            # A late clock advances one occurrence per pass, on the original rhythm.
            state['due'] += step
        return [dict(时间=instant(at))], not step


@dataclass(frozen=True)
class Calendar:
    monthly: bool
    zone: timezone
    latest: str | None

    def waiting(self, state):
        return ('取',) if self.latest else ()

    def roles(self, samples):
        if self.latest is None:
            return {'时间'}
        roles = set(samples['取']['roles'])
        if self.latest not in roles:
            raise ValueError('请指定观测时间角色。')
        return roles

    def period(self, now):
        today = datetime.fromtimestamp(now, self.zone)
        month = today.month if self.monthly else 1
        first = datetime(today.year, month, 1, tzinfo=self.zone)
        end = first.replace(month=month+1) if self.monthly and month < 12 else first.replace(year=today.year+1, month=1)
        return int(first.timestamp()), int(end.timestamp())

    def advance(self, state, now, samples):
        boundary = state['due']
        if now < boundary:
            return [], False
        rows = self.last_observation(boundary, samples) if self.latest else [dict(时间=instant(boundary))]
        state['due'] = self.period(boundary)[1]
        return rows, False

    def last_observation(self, boundary, samples):
        start, end = self.period(boundary-1)
        latest = None
        for row in samples['取']['rows']:
            value = row[self.latest]
            stamp = datetime.fromisoformat(value.removeprefix('TIMESTAMP ').strip("'"))
            if stamp.tzinfo is None:
                raise ValueError('观测时间需要时区。')
            at = stamp.timestamp()
            if start <= at < end and (latest is None or at > latest[0]):
                latest = at, row
        return [latest[1]] if latest else []


@dataclass(frozen=True)
class Answers:
    mode: str
    by: str | None
    sources: tuple[str, ...]
    fallback: bool

    def roles(self, samples):
        roles = set(samples['当']['roles'])
        if self.by and self.by not in roles:
            raise ValueError('按：请指定答案中的一个角色。')
        if '并且' in self.sources:
            other = {'另' + name for name in samples['并且']['roles']}
            if roles & other:
                raise ValueError('两边的角色重名，请先在问题中区分。')
            roles.update(other)
        if self.mode == '仍无':
            return {'时间'}
        if self.mode == '变化':
            return {'新增', '消失'}
        # A timeout is an alternative to an answer. Neither branch promises the other's roles.
        return set() if self.fallback else roles

    def index(self, name, samples):
        by = self.by if name == '当' else None
        rows = {}
        for row in samples[name]['rows']:
            rows.setdefault(key(row, by), row)
        return rows

    def seed(self, state, samples):
        for name in self.sources:
            rows = self.index(name, samples)
            state['sources'][name]['seen'] = sorted(rows)
            if self.mode == '首次有' and rows:
                state[name] = next(iter(rows.values()))

    def waiting(self, state):
        # A single sighting already disproves silence, even if the answer later disappears.
        if self.mode == '仍无' and state['sources']['当']['seen']:
            return ()
        return self.sources

    def advance(self, state, now, samples):
        source = state['sources']['当']
        if not self.waiting(state):
            return [], True
        prior = set(source['seen'])
        current = self.index('当', samples)
        if self.mode == '变化':
            source['seen'] = sorted(current)
            if current.keys() == prior:
                return [], False
            return [dict(新增=str(len(current.keys()-prior)), 消失=str(len(prior-current.keys())))], False
        source['seen'] = sorted(prior.union(current))
        if self.mode == '每次':
            return [row for k, row in current.items() if k not in prior], False
        return ([], True) if current else timeout(state, now)


@dataclass(frozen=True)
class First(Answers):
    """Each side owes one answer. Once witnessed, it belongs to this wait, not to a later page."""
    def waiting(self, state):
        return tuple(name for name in self.sources if name not in state)

    def advance(self, state, now, samples):
        for name in self.waiting(state):
            if name not in samples:
                continue
            prior = set(state['sources'][name]['seen'])
            by = self.by if name == '当' else None
            for row in samples[name]['rows']:
                if key(row, by) not in prior:
                    state[name] = row
                    break
        waiting = self.waiting(state)
        if any(name not in samples for name in waiting):
            # Keep the other side's answer, but never infer a timeout from a failed reading.
            raise ValueError('尚有来源无法核对。')
        if waiting:
            return timeout(state, now)
        row = state['当']
        if '并且' in self.sources:
            row = row | {'另' + k: v for k, v in state['并且'].items()}
        return [row], True


def timeout(state, now):
    if state['timeout'] is not None and now >= state['timeout']:
        return [dict(时间=instant(state['timeout']))], True
    return [], False


def trigger(form):
    """Read the rule without interpreting a relative time again on restart."""
    if '当' in form:
        sources = ('当', '并且') if '并且' in form else ('当',)
        mode = form.get('时机', '下一次')
        if mode not in MODES:
            raise ValueError('时机：' + '、'.join(MODES))
        kind = First if mode in ('下一次', '首次有') else Answers
        return kind(mode, form.get('按'), sources, '或延时' in form)
    if CALENDAR.intersection(form):
        zone = form.get('年末', form.get('月末'))
        if not re.fullmatch(r'[+-](?:[01][0-9]|2[0-3]):[0-5][0-9]', zone):
            raise ValueError('年末或月末请指定时区，如 +08:00。')
        return Calendar('月末' in form, datetime.fromisoformat('2000-01-01T00:00' + zone).tzinfo, form.get('最晚'))
    return Alarm('勿扰至' in form)


def start(form, now):
    """Only a complete recipe starts a clock. Reject invalid timing before asking any source."""
    triggers = TRIGGERS.intersection(form)
    if len(triggers) != 1:
        raise ValueError('请选一种时机：时间、延时、每隔、年末、月末、勿扰至或当。')
    name, = triggers
    if name == '勿扰至' and form.keys() - {'勿扰至', '名称'}:
        raise ValueError('勿扰至单独使用。')
    if name != '当' and (QUESTION_OPTIONS.intersection(form) or any(k.startswith('若') for k in form)):
        raise ValueError('这些角色需要等待一个问题。')
    if ('取' in form or '最晚' in form) and not (name in CALENDAR and {'取', '最晚'} <= form.keys()):
        raise ValueError('年末或月末可同时填 取=问题 最晚=时间角色。')
    for k in SOURCES:
        if k in form and not re.fullmatch(r'⟬[QURM][1-9][0-9]{0,18}⟭', form[k]):
            raise ValueError('用问题 Q、来信人 U、交谈 R 或原信 M。')
    rule = trigger(form)
    state = dict(due=None, until=deadline('直到', form['直到'], now) if '直到' in form else None,
                 timeout=None, interval=None, sources={})
    if isinstance(rule, Answers):
        if ('期限' in form) != (rule.mode == '仍无') or rule.mode == '仍无' and rule.fallback:
            raise ValueError('时机=仍无 需要期限，如 7d；不能同时填或延时。')
        if rule.fallback and not isinstance(rule, First):
            raise ValueError('或延时只用于一次等待。')
        if '并且' in form and not isinstance(rule, First):
            raise ValueError('并且等待两边各一条答案。')
        for field in ('或延时', '期限'):
            if field in form:
                state['timeout'] = deadline(field, form[field], now)
    elif isinstance(rule, Calendar):
        state['due'] = rule.period(now)[1]
    else:
        state['due'] = deadline(name, form[name], now)
        if name == '每隔':
            state['interval'] = state['due'] - now
    return rule, state


def seed(rule, state, samples):
    roles = rule.roles(samples)
    state['sources'] = {name: dict(token=sample['token']) for name, sample in samples.items()}
    if isinstance(rule, Answers):
        rule.seed(state, samples)
    return roles
