"""Personal paths: a name for asking an existing question from one particular role."""
from . import question, relation, text_refs
from .addresses import Address, AddressBook, WrongType
from .cli_request import InvalidRequest
from .connections import PARTICIPANTS


INPUTS = PARTICIPANTS | relation.SCALARS | {'*'}


def accepts(kind, suffix):
    return kind in PARTICIPANTS and (not suffix or kind == 'D')


def openings(reading, fields):
    """Applying a Q uses it as a table. Never forward a local filter to make that work."""
    if not reading.can_project_remotely():
        return {}
    filled = {p['name'] for p in reading.filters.get('bindings', [])}
    return {name: kind for name, kind in fields.items() if kind in INPUTS and name not in filled}


def suggestions(reading, fields, refs, suffix):
    """Show one example on the whole question, the chosen role on its own page."""
    available = openings(reading, fields)
    for role, ref in zip(fields, refs, strict=True):
        if role in available and (not suffix or role == suffix[1:]):
            yield dict(title='收藏问法 · 角色和称呼自选', ref=f'yonder pin {ref} 称呼')
            return


def manage(visits, data):
    book = AddressBook()
    if data['action'] == 'pins':
        guild, _ = book.resolve(data['guild_id'])
        if guild.kind != 'G':
            raise WrongType
        notes = visits.at(guild[:2]).reader(local=True).notes
        items = [dict(column=text_refs.local(Address.parse(key).frame(':' + role)), kind=kind, title=title)
                 for key, role, kind, title in notes.pins()]
        return dict(guild_id=data['guild_id'], items=items)

    form, suffix = book.resolve(data['column'])
    if form.kind != 'Q' or not suffix:
        raise InvalidRequest('invalid_fields', "请从问题的 '?' 选一个角色，如 ⟬Q8:作者⟭。")
    reader = visits.at(form[:2]).reader(local=True)
    role = suffix[1:]
    column = text_refs.local(form.frame(suffix))
    title = data['caption']
    if data['off']:
        if title is not None:
            raise InvalidRequest('invalid_fields', '取消收藏只写角色短码和 --off。')
        removed = reader.notes.pin(form, role)
        return dict(column=column, removed=removed)
    if not title or not title.strip() or not title.replace('　', ' ').isprintable():
        raise InvalidRequest('invalid_fields', '请给问法取个单行称呼，如 pin ⟬Q8:作者⟭ 共同出处。')
    reading = reader.inspect(form)
    kind = openings(reading, reading.columns()).get(role)
    if not kind:
        raise InvalidRequest('invalid_fields', '请选能在公会接着问、尚未填写的角色。已填的角色可先留空。')
    reader.notes.pin(form, role, kind, title)
    return dict(column=column, kind=kind, title=title)


def paths(notes, kind, value):
    """Offer the same Q as hand filling. Do not open the template, even to check availability."""
    for key, role, target, title in notes.pins(kind):
        if relation.compatible(kind, target):
            form = Address.parse(key)
            result = apply(notes, form, role, target, value)
            yield dict(title=title, via=text_refs.local(form.frame(':' + role)),
                       using=text_refs.local(value), ref=text_refs.local(result.frame()))


def apply(notes, form, role, target, value):
    """A borrowed path and a personal one lead to exactly the same question."""
    binding = dict(name=role, value=value)
    query = relation.constrained('ask', dict(sql=question.application(form)), [binding], {role: target})
    return notes.keep(query)
