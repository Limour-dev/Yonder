"""Object arguments for the Skill and the plain CLI (whose raw IDs carry no type)."""
import argparse

from . import text_refs
from .addresses import Address, AddressBook, CODE, STABLE, split_location
from .brief import kind_of
from .cli_request import InvalidRequest


def relations(target, action, data):
    def address(value):
        base, suffix = split_location(value)
        obj = AddressBook().lookup([base])[base] if base.startswith('⟬') else Address.parse(base)
        return obj, suffix

    def frame(value):
        obj, suffix = address(value)
        if obj.kind in 'MFL' and (action == 'relate' or target.origin != obj[:2]):
            raise InvalidRequest('invalid_reference', '请在原公会查找；独立声明对全会公开，不可写入信件、手稿或提案地址。')
        if action == 'find' and obj[:2] != target.origin and 'scope' not in data:
            raise InvalidRequest('scope_required', '跨公会查找请用 --in 指明愿意向其透露地址的公会。')
        if obj.kind not in text_refs.CROSS_GUILD + 'MFL':
            raise InvalidRequest('invalid_reference', '请使用可提及的原件，或查提及时指定手稿或提案出处。')
        return f'\0{{{obj.stable}{suffix}}}'

    if action == 'define-relation':
        data['roles'] = []
        for role in data.pop('role'):
            name, _, kind = role.partition(':')
            if not name.isidentifier() or kind not in (*text_refs.CROSS_GUILD, 'M', '*', 'text', 'number', 'time'):
                raise InvalidRequest('invalid_fields', '用 --role 原研究:D，类型为可提及的短码字母、*、text、number 或 time。')
            data['roles'].append(dict(name=name, kind=kind))
        return
    if place := data.pop('place', None):
        obj, suffix = address(place)
        if obj.kind not in 'GSRD' or suffix:
            raise InvalidRequest('invalid_scope', '请用 --in 指定公会、空间、会话或整篇文献。')
        target.origin = obj[:2]
        fields = {'S': 'space_id', 'R': 'room_id', 'D': 'article_id'}
        data['scope'] = 'guild' if obj.kind == 'G' else {fields[obj.kind]: f'{obj.object_id:016x}'}
    if action == 'ask':
        sql = data['sql']
        origins = {Address.parse(match[1])[:2] for match in text_refs.FRAME.finditer(sql)}
        if target.origin:
            origins.add(target.origin)
        if len(origins) != 1:
            raise InvalidRequest('scope_required', '请用同一公会的短码；查目录时用 --in 指明公会。')
        target.origin = origins.pop()
        return
    if action == 'relations':
        if focus := data.pop('focus', None):
            obj, _ = address(focus)
            target.origin = target.origin or obj[:2]
            if obj.kind != 'G':
                data['focus'] = frame(focus)
            elif place:
                raise InvalidRequest('invalid_scope', '浏览公会关系无需 --in。')
        return
    relation = data['relation_id']
    labels = {}
    if relation.startswith('⟬'):
        obj, _ = address(relation)
        labels = {label: role for role, label in AddressBook().names(obj).items()}
    if relation.startswith('⟬') or ':' in relation:
        if action == 'find' and (relation.startswith('⟬Q') or relation.startswith('Q:')):
            obj, suffix = address(relation)
            if suffix or target.origin not in (None, obj[:2]) or place:
                raise InvalidRequest('invalid_scope', '用整个问题继续找；问题沿用原来的范围。')
            target.origin = obj[:2]
            data['sql'] = 'SELECT * FROM ' + frame(data.pop('relation_id'))
        target.expand(data, action)  # Check the definition's origin before disclosing any role value.
    data['bindings'] = []
    for pair in data.pop('pairs'):
        name, _, code = pair.partition('=')
        if not name or not code:
            raise InvalidRequest('invalid_fields', '用 角色=短码 填写，留空的角色不用写。')
        name = labels.get(name, name)
        literal = code.startswith(("'", "TIMESTAMP '", '+', '-')) or code[0].isdigit()
        data['bindings'].append(dict(name=name, value=code if literal else frame(code)))
    if 'evidence' in data:
        data['evidence'] = frame(data['evidence'])


def mentions(target, data):
    """Only the search location chooses a credential. Never route via an attachment."""
    refs = [split_location(value) for value in data.pop('refs')]
    scopes = data.pop('within', [])
    if len(scopes) > 1:
        raise InvalidRequest('scope_required', '每次只选一个 --in 范围。')
    if scopes and split_location(scopes[0])[1]:
        raise InvalidRequest('invalid_scope', '--in 后请用整件短码。要找某一段的提及，把它放在 mentions 后。')
    codes = {base for base, _ in refs} | set(scopes)
    book = AddressBook().lookup({c for c in codes if c.startswith('⟬')})
    addresses = {c: book[c] if c in book else Address.parse(c) for c in codes}
    if scopes:
        scope = addresses[scopes[0]]
        target.origin = scope[:2]
        fields = {'S': 'space_id', 'R': 'room_id', 'D': 'article_id'}
        if scope.kind == 'G':
            data['scope'] = 'guild'
        elif scope.kind in fields:
            data['scope'] = {fields[scope.kind]: f'{scope.object_id:016x}'}
        else:
            raise InvalidRequest('invalid_scope', '--in 后请指定公会、空间、会话或整篇文献。')
    else:
        origins = {a[:2] for a in addresses.values()}
        if len(origins) != 1:
            raise InvalidRequest('scope_required', '目标来自不同公会。请用 --in 指定在哪里找。')
        target.origin = origins.pop()
    data['targets'] = []
    for base, suffix in refs:
        address = addresses[base]
        if address.kind not in text_refs.CROSS_GUILD + 'M':
            raise InvalidRequest('invalid_reference', '只查正文能提及的对象。自寄信中的提及用 list mail ⟬G1⟭ --keyword 短码。')
        if address.kind == 'M' and address[:2] != target.origin:
            raise InvalidRequest('invalid_reference', '信件和空间留言只在原会话或原空间查找，不跨公会。')
        data['targets'].append(f'\0{{{address.stable}{suffix}}}')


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
