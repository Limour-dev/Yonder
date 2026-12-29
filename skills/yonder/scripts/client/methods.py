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


def try_roles(reader, points, entries, page):
    """Read each signature once. Only roles actually cited in this selection can be paired."""
    groups = {}
    for form, role, item in entries:
        groups.setdefault(form, {})[role] = item
    for form, items in groups.items():
        reason = 'other_guild'
        fields = None
        if form[:2] == reader.origin:
            try:
                reading = reader.inspect(form)
                fields = pins.openings(reading, reading.columns())
            except InvalidRequest:
                reason = 'unavailable'
        offered = {}
        for role, item in items.items():
            if fields is None:
                item['reason'] = reason
            elif role not in fields:
                item['reason'] = 'not_open'
            elif not any(relation.compatible(p.kind, fields[role]) for p in points):
                item['reason'] = 'type_mismatch'
            elif len(points) == 1:
                item['ref'] = pins.apply(reader.notes, form, {role: points[0].ref}).frame()
            else:
                offered[role] = fields[role]
                item['reason'] = 'unpaired'
        if offered:
            for a, b, pair in pins.pairings(reader.notes, form, offered, *points):
                items[a].pop('reason', None)
                items[b].pop('reason', None)
                page['pairs'].append(pair)


def browse(visits, output, ref, using):
    work = Original.resolve(ref)
    if work.address.kind not in 'DFM':
        raise InvalidRequest('invalid_fields', '请选一篇文献、手稿或一封信，也可以只选其中一段。')
    if using and len(using) > 2:
        raise InvalidRequest('invalid_fields', '--for 后放一件或两件原件或答案列。')
    inputs = [Original.resolve(code) for code in using or ()]
    if len({o.address[:2] for o in inputs}) > 1:
        raise brief.WrongOrigin
    status, result = work.read(visits, output)
    if status != 200:
        return status, result
    if 'body' not in result:
        raise InvalidRequest('unavailable', '当前读不到正文，无法翻看里面的问法。')
    roles = list(entries(work, result['body']))
    page = dict(work=work.address.frame(work.suffix), items=[item for _, _, item in roles])
    if result.get('nearby'):
        page['nearby'] = result['nearby']
    if inputs:
        reader = visits.at(inputs[0].address[:2]).reader(local=True)
        points = [crossings.starting_point(reader, o) for o in inputs]
        if not all(p.remote and p.kind in pins.INPUTS for p in points):
            raise InvalidRequest('invalid_fields', '请选能在公会接着问的答案列。')
        if len(points) == 1:
            page['using'] = points[0].ref
        else:
            page.update(using=[p.ref for p in points], pairs=[])
        try_roles(reader, points, roles, page)
    return 200, brief.References(work.address[:2]).shorten(page)
