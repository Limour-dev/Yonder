"""What an occasion is for. A recipe names a command; only a wish holds its permission."""
from dataclasses import dataclass
from enum import Enum
import re

from . import harness, ledger, references


def choice(form):
    if '便' in form and '准备' in form:
        raise ValueError('准备与实施只能选一种。')
    return form.get('准备', form.get('便', '唤醒我'))


def revise(form, changes):
    """Changing the decision about the same command preserves its fields, not its permission."""
    if not changes.keys() & {'准备', '便'}:
        return form | changes
    ref = choice(changes)
    same = ref == choice(form)
    # Private prose for one command must not follow another.
    kept = {k: v for k, v in form.items() if k not in ('准备', '便')
            and (same or not k.startswith('填')) and (ref == '留给我' or k != '事物')}
    return kept | changes


def substitute(text, row):
    def replace(match):
        role = match[1]
        if role not in row:
            raise ValueError('这次答案缺少角色：' + role)
        return str(row[role])
    return re.sub(r'\{这次\.([^{}]+)\}', replace, text)


def trial(form, row):
    """Even an unfinished recipe can be tried, without looking up a command."""
    return {k: substitute(v, row) for k, v in form.items() if k.startswith('填') or k == '事物'}


class Wake:
    def outcome(self, row):
        return '等待醒来', ''


@dataclass(frozen=True)
class Leave:
    thing: str | None
    name: str

    def outcome(self, row):
        # A name is a literal label, never another template.
        return '书桌', substitute(self.thing, row) if self.thing is not None else self.name


class Intent(Enum):
    PREPARE = '书桌'
    PERFORM = '已实施'


@dataclass(frozen=True)
class Command:
    ref: str
    fields: dict
    intent: Intent

    def outcome(self, row):
        return '待实施', ''


@dataclass(frozen=True)
class Local(Command):
    def authorize(self, home, db):
        op, values, target = references.lookup(home / 'resident', self.ref, 'C0')
        if op == '结束' and not self.fields:
            ledger.check_target(db, target)
        elif op == '建立':
            # No answer can choose the child's effect or replace a fixed value.
            if self.fields.keys() - {'事物', '名称', '时间', '延时'} or values.keys() & self.fields.keys():
                raise ValueError('子安排只能补填事物、名称、时间或延时。')
            if choice(values) not in ('唤醒我', '留给我') or '准备' in values or '勿扰至' in values:
                raise ValueError('子安排须明确为唤醒或留给自己。')
        else:
            raise ValueError('这条命令需要当次决定。')
        return dict(local=[op, values, target])

    def filled(self, state, row):
        op, fixed, target = state['local']
        return op, fixed | {k: substitute(v, row) for k, v in self.fields.items()}, target


@dataclass(frozen=True)
class Guild(Command):
    source: str | None

    def query(self, home, mode, **args):
        return harness.query(home, 'future', mode=mode, ref=self.ref, fields=self.fields,
                             draft=self.intent is Intent.PREPARE, source=self.source, **args)

    def authorize(self, home, db):
        token = self.query(home, 'permit')['token']
        if not token:
            raise ValueError('无法核对公会许可。')
        return dict(permit=token)

    def fulfil(self, home, state, row, key):
        return self.query(home, 'fulfil', token=state['permit'], row=row, key=key)['ref']


def consequence(form):
    """Read a complete recipe, without acquiring (or renewing) authority."""
    ref = choice(form)
    fields = {k[1:]: v for k, v in form.items() if k.startswith('填')}
    if '事物' in form and ref != '留给我':
        raise ValueError('事物需要便=留给我。')
    if ref in ('唤醒我', '留给我'):
        if '准备' in form or fields:
            raise ValueError('准备或填角色需要命令。')
        return Wake() if ref == '唤醒我' else Leave(form.get('事物'), form.get('名称', ''))
    if not re.fullmatch(r'⟬C[0-9]+⟭', ref):
        raise ValueError('便：唤醒我、留给我或一条命令。')
    intent = Intent.PREPARE if '准备' in form else Intent.PERFORM
    if ref.startswith('⟬C0'):
        return Local(ref, fields, intent)
    return Guild(ref, fields, intent, form.get('当') or form.get('取'))


def recorded(root, ref, form, state):
    """Reopen the decision for this version. Neither the working copy nor a saved permission can revise it."""
    original, target = references.lookup(root, ref, 'C0', '建立')
    if target is not None or original != form:
        raise ValueError('建立时的做法与安排不符。')
    effect = consequence(original)
    if isinstance(effect, Local):
        if references.lookup(root, effect.ref, 'C0') != state.get('local'):
            raise ValueError('家里的命令与原件不符。')
    elif not isinstance(effect, Guild) or not state.get('permit'):
        raise ValueError('没有这条命令的许可。')
    return effect
