"""Object arguments for the Skill and the plain CLI (whose raw IDs carry no type)."""
import argparse

from . import question, text_refs
from .addresses import Address, AddressBook, CODE, STABLE, WrongOrigin, WrongType, parse_location
from .brief import kind_of
from .cli_request import InvalidRequest
from .common import hex_id


def binding_source(book, ref):
    """Local expressions use the subject's vocabulary. Stable references carry original roles."""
    if isinstance(ref, str):
        if ref.startswith('⟬'):
            ref = book.lookup([ref])[ref]
        elif ':' in ref:
            return Address.parse(ref), None
        else:
            return None, None  # The plain CLI also accepts an untyped guild ID.
    return ref, book.names(ref)


def relations(target, action, data):
    book = AddressBook()

    def frame(value):
        obj, suffix = book.resolve(value)
        obj = obj.citation
        if obj.kind in 'MFL' and (action == 'relate' or target.origin != obj[:2]):
            raise InvalidRequest('invalid_reference', '请在原公会查找；独立声明对全会公开，不可写入信件、手稿或提案地址。')
        if action == 'find' and obj.origin not in (None, target.origin) and 'scope' not in data:
            raise InvalidRequest('scope_required', '跨公会查找请用 --in 指明愿意向其透露地址的公会。')
        if obj.kind not in text_refs.CROSS_GUILD + 'MFL':
            raise InvalidRequest('invalid_reference', '请使用可提及的原件，或查提及时指定手稿或提案出处。')
        return obj.frame(suffix)

    if action == 'define-relation':
        data['roles'] = []
        for role in data.pop('role'):
            name, _, kind = role.partition(':')
            if not name.isidentifier() or kind not in (*text_refs.CROSS_GUILD, 'M', '*', 'text', 'number', 'time'):
                raise InvalidRequest('invalid_fields', '用 --role 原研究:D，类型为可提及的短码字母、*、text、number 或 time。')
            data['roles'].append(dict(name=name, kind=kind))
        return
    if place := data.pop('place', None):
        obj, suffix = book.resolve(place)
        data['scope'] = question.scope_of(obj, suffix)
        target.origin = obj[:2]
    if action == 'ask':
        sql = data['sql']
        origins = {Address.parse(m[1]).origin for m in text_refs.FRAME.finditer(sql)}
        origins.discard(None)
        if target.origin:
            origins.add(target.origin)
        if len(origins) != 1:
            raise InvalidRequest('scope_required', '请用同一公会的短码；查目录时用 --in 指明公会。')
        target.origin = origins.pop()
        return
    if action == 'relations':
        if focus := data.pop('focus', None):
            obj, _ = book.resolve(focus)
            target.origin = target.origin or obj.subject.origin
            if not target.origin:
                raise InvalidRequest('scope_required', '标记没有所属公会。请用 --in 选择查找范围。')
            if obj.kind != 'G':
                data['focus'] = frame(focus)
            elif place:
                raise InvalidRequest('invalid_scope', '浏览公会关系无需 --in。')
        return
    subject, names = binding_source(book, data['relation_id'])
    if subject:
        if target.origin not in (None, subject[:2]):
            raise WrongOrigin
        target.origin = subject[:2]
        if subject.kind == 'K':
            data['relation_id'] = hex_id(subject.object_id)
        elif subject.kind == 'Q' and action == 'find':
            if place:
                raise InvalidRequest('invalid_scope', '用整个问题继续找；问题沿用原来的范围。')
            del data['relation_id']
            data['sql'] = question.application(subject)
        else:
            raise WrongType
    data['bindings'] = []
    for pair in data.pop('pairs'):
        name, _, code = pair.partition('=')
        if not name or not code:
            raise InvalidRequest('invalid_fields', '用 角色=短码 填写，留空的角色不用写。')
        if names:
            name = names.role(name)
        literal = code.startswith(("'", "TIMESTAMP '", '+', '-')) or code[0].isdigit()
        data['bindings'].append(dict(name=name, value=code if literal else frame(code)))
    if 'evidence' in data:
        data['evidence'] = frame(data['evidence'])


def meeting(target, action, data):
    """Only the place selects a credential. A focus never turns a room into a call."""
    places = ('guild_id', 'space_id', 'room_id')
    field = next((k for k in (*places, 'article_id', 'draft_id', 'issue_id', 'promise_id') if k in data), None)
    if 'around' in data:
        if field not in places or 'hidden' in data:
            raise InvalidRequest('invalid_place', '请用 G、S 或 R 指定在哪里相遇。')
        obj, suffix = AddressBook().resolve(data.pop('around'))
        obj = obj.citation
        if obj.kind not in 'ZDFIVMLUHKAQ':
            raise InvalidRequest('invalid_reference', '请指定一件可读的原件或一枚标记。')
        if obj.kind != 'Z' and obj[:2] != target.origin:
            raise WrongOrigin
        data['place'] = {field: data.pop(field), 'around': obj.frame(suffix)}
    elif field and not (action == 'say' and field == 'room_id'):
        data['place'] = {field: data.pop(field)}


def mentions(target, data):
    """Only the search location chooses a credential. Never route via an attachment."""
    refs = [parse_location(value) for value in data.pop('refs')]
    scopes = data.pop('within', [])
    if len(scopes) > 1:
        raise InvalidRequest('scope_required', '每次只选一个 --in 范围。')
    if scopes and parse_location(scopes[0])[1]:
        raise InvalidRequest('invalid_scope', '--in 后请用整件短码。要找某一段的提及，把它放在 mentions 后。')
    targets = AddressBook().resolve_many(refs + [(code, '') for code in scopes])
    if scopes:
        scope, _ = targets.pop()
        target.origin = scope[:2]
        data['scope'] = question.scope_of(scope)
    else:
        origins = {a.subject.origin for a, _ in targets if a.subject.origin}
        if not origins:
            raise InvalidRequest('scope_required', '标记没有所属公会。请用 --in 选择查找范围，标记地址会交给该公会。')
        if len(origins) != 1:
            raise InvalidRequest('scope_required', '目标来自不同公会。请用 --in 指定在哪里找。')
        target.origin = origins.pop()
    data['targets'] = []
    for address, suffix in targets:
        address = address.citation
        if address.kind not in text_refs.CROSS_GUILD + 'M':
            raise InvalidRequest('invalid_reference', '只查正文能提及的对象。自寄信中的提及用 list mail ⟬G1⟭ --keyword 短码。')
        if address.kind == 'M' and address[:2] != target.origin:
            raise InvalidRequest('invalid_reference', '信件和空间留言只在原会话或原空间查找，不跨公会。')
        data['targets'].append(address.frame(suffix))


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
            kind = match[1].upper() if match else None
            # Both marks look like Z. Only Target.expand can distinguish them.
            field = self.fields.get(kind) or (self.fields.get('O') if kind == 'Z' else None)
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
