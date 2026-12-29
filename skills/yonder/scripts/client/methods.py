"""A collection is the work itself. Only a reader's explicit choice can supply an input."""
import re

from . import brief, crossings, pins, relation, text_refs
from .cli_request import InvalidRequest
from .reading import Original


def entries(work, body):
    """First occurrence of each role in reading order, with a way back to the author's words."""
    seen = set()
    paragraph, blank = 0, True
    letter = work.address.kind == 'M'
    for number, line in enumerate(re.split(r'\n' if letter else r'\r\n?|\n', body), 1):
        if not line.strip():
            blank = True
            continue
        if blank:
            paragraph += 1
            blank = False
        for form, role in text_refs.references(line, 'Q'):
            if not role or (form, role) in seen:
                continue
            seen.add((form, role))
            suffix = work.suffix or (f':L{number}' if letter else f':{paragraph}')
            excerpt = text_refs.clip(line, 100)
            yield form, role, dict(via=form.frame(':' + role), source=work.address.frame(suffix),
                                   excerpt=excerpt, clipped=excerpt != line)


def starting_point(reader, focus):
    address, suffix = focus.address, focus.suffix
    if address.kind in 'QK' and suffix:
        column = crossings.column(reader, address, suffix)
        if column.remote and column.kind in pins.INPUTS:
            return column.kind, column.ref
    elif pins.accepts(address.kind, suffix):
        return address.kind, address.frame(suffix)
    raise InvalidRequest('invalid_fields', '请选可提及的原件、文献段落或能在公会接着问的答案列。')


def try_roles(reader, kind, value, entries):
    checked = {}
    for form, role, item in entries:
        if form[:2] != reader.origin:
            item['reason'] = 'other_guild'
            continue
        if form not in checked:
            try:
                reading = reader.inspect(form)
                checked[form] = pins.openings(reading, reading.columns())
            except InvalidRequest:
                checked[form] = None
        fields = checked[form]
        if fields is None:
            item['reason'] = 'unavailable'
        elif role not in fields:
            item['reason'] = 'not_open'
        elif not relation.compatible(kind, fields[role]):
            item['reason'] = 'type_mismatch'
        else:
            item['ref'] = pins.apply(reader.notes, form, role, fields[role], value).frame()


def browse(visits, output, ref, using):
    work = Original.resolve(ref)
    if work.address.kind not in 'DFM':
        raise InvalidRequest('invalid_fields', '请选一篇文献、手稿或一封信，也可以只选其中一段。')
    focus = Original.resolve(using) if using is not None else None
    status, result = work.read(visits, output)
    if status != 200:
        return status, result
    if 'body' not in result:
        raise InvalidRequest('unavailable', '当前读不到正文，无法翻看里面的问法。')
    roles = list(entries(work, result['body']))
    page = dict(work=work.address.frame(work.suffix), items=[item for _, _, item in roles])
    if result.get('nearby'):
        page['nearby'] = result['nearby']
    if focus:
        reader = visits.at(focus.address[:2]).reader(local=True)
        kind, page['using'] = starting_point(reader, focus)
        try_roles(reader, kind, page['using'], roles)
    return 200, brief.References(work.address[:2]).shorten(page)
