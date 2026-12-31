"""Apply named arguments to a Q without changing its audience."""
from . import question, text_refs
from .addresses import AddressBook, WrongOrigin
from .cli_request import InvalidRequest
from .common import hex_id

INVALID = ('invalid_form', '请核对问题的角色、值和所属公会；不可重复填写。')
SCALARS = {'text', 'number', 'time'}


def compatible(left, right):
    return left == right or 'value' in (left, right) or '*' in (left, right) and not {left, right} & SCALARS


def constrained(action, args, bindings, fields):
    names = {p['name'] for p in bindings}
    if len(names) != len(bindings) or fields and not names <= fields.keys():
        raise InvalidRequest(*INVALID)
    return question.describe(action, args | dict(bindings=sorted(bindings, key=lambda p: p['name'])))


def bind(notes, address, pairs, page_size=5):
    if address.kind != 'Q' or address.origin != notes.origin:
        raise WrongOrigin
    book = AddressBook()
    names = book.names(address)
    bindings = []
    for pair in pairs:
        name, _, value = pair.partition('=')
        if not name or not value:
            raise InvalidRequest(*INVALID)
        if not (value.startswith(("'", "TIMESTAMP '", '+', '-')) or value[0].isdigit()):
            obj, suffix = book.resolve(value)
            obj = obj.citation
            if obj.origin not in (None, notes.origin):
                raise WrongOrigin
            if obj.kind not in text_refs.CROSS_GUILD + 'MF':
                raise InvalidRequest(*INVALID)
            value = obj.frame(suffix)
        bindings.append(dict(name=names.role(name), value=value))
    if saved := notes.stored(hex_id(address.object_id)):
        source, args = question.Question(saved[0]).unpack()
        if source in question.TABLES:
            query = constrained(source, args, args.get('bindings', []) + bindings, question.TABLES[source])
            return notes.keep(query, page_size)
    query = constrained('ask', dict(sql=question.application(address)), bindings, {})
    return notes.keep(query, page_size)
