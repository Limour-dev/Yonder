"""Object arguments for the Skill and the plain CLI (whose raw IDs carry no type)."""
import argparse

from .addresses import CODE, STABLE
from .brief import kind_of


def object_arg(parser, field, *, skill, required=False, role=None, help=None):
    if not skill or role:
        flag = role if skill else '--' + field.replace('_', '-')
        parser.add_argument(flag, dest=field, required=required, default=argparse.SUPPRESS, help=help)
    elif required:
        parser.add_argument(field, help=help)
    else:
        parser.add_argument(field, nargs='?', default=argparse.SUPPRESS, help=help)


def incoming(group):
    group.add_argument('--after-incoming', dest='after_message_id', metavar='MESSAGE_ID', default=argparse.SUPPRESS)


class TypedRefs(argparse.Action):
    """Bind only structured arguments. Target.expand still checks each address and origin."""
    def __init__(self, option_strings, dest, *, fields, hint, **kwargs):
        self.fields = {kind_of(key): key for key in fields}
        self.hint = hint
        super().__init__(option_strings, dest, **kwargs)

    def __call__(self, parser, namespace, values, option_string=None):
        bound = {}
        if isinstance(values, str):
            values = [values]
        for value in values:
            match = CODE.fullmatch(value) or STABLE.fullmatch(value)
            field = self.fields.get(match[1]) if match else None
            if not field:
                parser.error(self.hint)
            if field.endswith('_ids'):
                bound.setdefault(field, []).append(value)
            elif field in bound:
                parser.error('同一种引用只能指定一次。')
            else:
                bound[field] = value
        vars(namespace).update(bound)


class PromiseRefs(TypedRefs):
    def __init__(self, option_strings, dest, *, signing, **kwargs):
        self.signing = signing
        choices = '⟬G1⟭|⟬S2⟭|⟬I4⟭|⟬V6⟭'
        super().__init__(option_strings, dest, nargs='+', metavar=choices,
                         fields=('guild_id', 'space_id', 'issue_id', 'subject_promise_id'),
                         hint='请给出公会、空间、事项或承诺的引用。', **kwargs)

    def __call__(self, parser, namespace, values, option_string=None):
        super().__call__(parser, namespace, values, option_string)
        if len(values) > 1:
            if self.signing:
                parser.error('一份声明只选一个对象。事项或承诺本身已确定可见范围。')
            if not (hasattr(namespace, 'issue_id') and hasattr(namespace, 'subject_promise_id') and len(values) == 2):
                parser.error('只选一个范围，或用事项和承诺一起筛选。')


def promise_refs(parser, *, skill, signing=False):
    if skill:
        parser.add_argument('targets', action=PromiseRefs, signing=signing, default=argparse.SUPPRESS)
    else:
        object_arg(parser, 'space_id', skill=skill)
        subject = parser.add_mutually_exclusive_group() if signing else parser
        object_arg(subject, 'issue_id', skill=skill)
        object_arg(subject, 'subject_promise_id', skill=skill)
