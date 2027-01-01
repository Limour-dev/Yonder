"""Personal paths are named openings in existing questions, not copies of them."""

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
    if data['action'] in ('pins', 'carried', 'carry-reference'):
        guild, _ = book.resolve(data['guild_id'])
        if guild.kind != 'G':
            raise WrongType
        notes = visits.at(guild.origin).reader(local=True).notes
        if data['action'] == 'carried':
            return dict(guild_id=data['guild_id'], items=[text_refs.local(frame) for frame in notes.carried()])
        if data['action'] == 'carry-reference':
            address, suffix = book.resolve(data['display_ref'])
            frame = address.citation.frame(suffix)
            ref = text_refs.local(frame)
            notes.carry(frame, release=data['off'])
            return dict(guild_id=data['guild_id'], reference=ref, carried=not data['off'])
        items = [dict(column=text_refs.local(Address.parse(key).frame(':' + role)), kind=kind, title=title)
                 for key, role, kind, title in notes.pins()]
        return dict(guild_id=data['guild_id'], items=items)

    title = data['caption']
    if data['off']:
        if title is not None:
            raise InvalidRequest('invalid_fields', '取消收藏时不必填写称呼。')
    elif not title or not title.strip() or not title.replace('　', ' ').isprintable():
        raise InvalidRequest('invalid_fields', '请给收藏取个单行称呼。')
    form, suffix = book.resolve(data['column'])
    column = text_refs.local(form.frame(suffix))
    if data.get('place') is not None:
        here, location = book.resolve(data['place'])
        question.scope_of(here, location)
        if form.kind not in 'DFM':
            raise InvalidRequest('invalid_fields', '请选一篇文献、手稿或一封信作入口，也可以只选其中一段。')
        notes = visits.at(here.origin).reader(local=True).notes
        changed = notes.pin(form, suffix, form.kind, title, beside=here)
        result = dict(work=column, scope=text_refs.local(here.frame()))
        return result | (dict(removed=changed) if data['off'] else dict(title=title))
    if form.kind != 'Q' or not suffix:
        raise InvalidRequest('invalid_fields', '收藏问法请选问题的角色；收藏入口用 --in 指明放在哪里。')
    reader = visits.at(form[:2]).reader(local=True)
    role = suffix[1:]
    if data['off']:
        return dict(column=column, removed=reader.notes.pin(form, role))
    reading = reader.inspect(form)
    kind = openings(reading, reading.columns()).get(role)
    if not kind:
        raise InvalidRequest('invalid_fields', '请选能在公会接着问、尚未填写的角色。已填的角色可先留空。')
    reader.notes.pin(form, role, kind, title)
    return dict(column=column, kind=kind, title=title)


def guides(notes, place):
    """Going back to a place offers the address, never a saved copy or a visit."""
    here = text_refs.local(place.frame())
    for key, suffix, _, title in notes.pins(beside=place):
        work = text_refs.local(Address.parse(key).frame(suffix))
        yield dict(title='我的入口 · ' + title, work=work, ref=f'yonder list methods {work} --in {here}')


def shelf_path(*refs):
    using = ' '.join(text_refs.local(ref) for ref in refs)
    return dict(title='去书架找合用的问法', ref='yonder list methods --for ' + using)


def paths(notes, kind, value):
    """Offer the same Q as hand filling. Do not open the template, even to check availability."""
    for key, role, target, title in notes.pins(kind):
        if relation.compatible(kind, target):
            form = Address.parse(key)
            result = apply(notes, form, {role: value})
            yield dict(title=title, via=text_refs.local(form.frame(':' + role)),
                       using=text_refs.local(value), ref=text_refs.local(result.frame()))


def apply(notes, form, values):
    """A borrowed path and a personal one lead to exactly the same question."""
    bindings = [dict(name=role, value=value) for role, value in values.items()]
    return notes.keep(relation.constrained('ask', dict(sql=question.application(form)), bindings, values))


def pairings(notes, form, fields, *points):
    """Offer complete fits, not a factorial expansion of interchangeable choices.

    For each feasible input/role edge give one witness, filling the remaining
    roles by augmenting paths. Never bind the same opening twice.
    """
    if len(points) > len(fields):
        return
    choices = [[r for r, k in fields.items() if relation.compatible(k, p.kind)] for p in points]
    shown = set()
    for fixed, options in enumerate(choices):
        for role in options:
            if (fixed, role) in shown:
                continue
            owners = {role: fixed}
            for start in range(len(points)):
                if start == fixed:
                    continue
                queue, parent = [start], {start: None, fixed: None}
                for i in queue:
                    for r in choices[i]:
                        if r not in owners:
                            while i is not None:
                                owners[r] = i
                                i, r = parent[i] or (None, None)
                            break
                        j = owners[r]
                        if j not in parent:
                            parent[j] = i, r
                            queue.append(j)
                    else:
                        continue
                    break
                else:
                    break
            else:
                roles = sorted(owners, key=owners.get)
                shown.update(enumerate(roles))
                values = {r: points[i].ref for i, r in enumerate(roles)}
                key = frozenset(values.items())
                if key not in shown:
                    shown.add(key)
                    result = apply(notes, form, values)
                    yield roles, dict(via=[form.frame(':' + r) for r in roles], ref=result.frame())


def paired_paths(notes, left, right):
    """Two bookmarks suffice. Neither looking them up nor fitting them opens the template."""
    by_form = {}
    kinds = ('*',) if '*' in (left.kind, right.kind) else dict.fromkeys((left.kind, right.kind))
    for target in kinds:
        for key, role, kind, title in notes.pins(target):
            by_form.setdefault(key, {})[role] = (kind, title)
    for key, entries in by_form.items():
        fields = {name: kind for name, (kind, _) in entries.items()}
        for (a, b), pair in pairings(notes, Address.parse(key), fields, left, right):
            yield dict(title=entries[a][1] + ' · ' + entries[b][1],
                       via=[text_refs.local(v) for v in pair['via']],
                       using=[text_refs.local(left.ref), text_refs.local(right.ref)],
                       ref=text_refs.local(pair['ref']))
