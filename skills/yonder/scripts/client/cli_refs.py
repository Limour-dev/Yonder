"""Object arguments for the Skill and the plain CLI (whose raw IDs carry no type)."""
import argparse

from . import question, text_refs
from .addresses import Address, AddressBook, CODE, STABLE, WrongOrigin, parse_location
from .brief import kind_of
from .cli_request import InvalidRequest


def question_scope(target, data):
    book = AddressBook()
    if place := data.pop('place', None):
        obj, suffix = book.resolve(place)
        data['scope'] = question.scope_of(obj, suffix)
        target.origin = obj[:2]
    origins = {Address.parse(m[1]).origin for m in text_refs.FRAME.finditer(data['sql'])}
    origins.discard(None)
    if target.origin:
        origins.add(target.origin)
    if len(origins) != 1:
        raise InvalidRequest('scope_required', '请用同一公会的短码；查目录时用 --in 指明公会。')
    target.origin = origins.pop()


def members(target, data):
    refs = [data.pop('first'), *data.pop('others')]
    members = AddressBook().resolve_many([parse_location(ref) for ref in refs])
    if any(a.kind != 'Q' for a, _ in members):
        raise InvalidRequest('wrong_reference_type', '请给出两个或更多问题 Q，或各选一列。')
    if len({a.origin for a, _ in members}) != 1:
        raise WrongOrigin
    if len({bool(suffix) for _, suffix in members}) != 1:
        raise InvalidRequest('invalid_question', '请都用整题，或每题都选一列，如 ⟬Q8:作者⟭ ⟬Q9:读者⟭。')
    target.origin = members[0][0].origin
    data['members'] = sorted(set(members))


def meeting(target, action, data):
    """Only the place selects a credential. A focus never turns a room into a call."""
    places = ('guild_id', 'space_id', 'room_id')
    field = next((k for k in (*places, 'article_id', 'draft_id', 'promise_id', 'object_id', 'message_id', 'event_id') if k in data), None)
    if 'meeting_mark' in data:
        obj, suffix = AddressBook().resolve(data.pop('meeting_mark'))
        if obj.kind != 'Z' or suffix or field not in (None, 'guild_id') or 'around' in data:
            raise InvalidRequest('invalid_place', '请指定独立标记 Z 和所在公会。')
        data.pop('guild_id', None)
        data['place'] = {'mark': obj.frame('')}
    elif 'around' in data:
        if field not in places:
            raise InvalidRequest('invalid_place', '请用 G、S 或 R 指定在哪里相遇。')
        obj, suffix = AddressBook().resolve(data.pop('around'))
        obj = obj.citation
        if obj.kind not in 'ZDFVMUQ':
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


def promise_refs(parser, *, skill):
    if skill:
        parser.add_argument('targets', action=TypedRefs, default=argparse.SUPPRESS,
                            fields=('guild_id', 'space_id', 'subject_promise_id'), metavar='⟬G1⟭|⟬S2⟭|⟬V6⟭',
                            hint='请给出公会、空间或承诺的引用。')
    else:
        object_arg(parser, 'space_id', skill=skill)
        object_arg(parser, 'subject_promise_id', skill=skill)
