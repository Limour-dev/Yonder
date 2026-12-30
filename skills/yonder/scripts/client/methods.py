"""A collection is the work itself. Only a reader's explicit choice can supply an input."""
import re

from . import brief, cli_refs, crossings, pins, question, relation, text_refs
from .cli_request import InvalidRequest
from .reading import Original


def entries(work, body, kind):
    """First occurrence of each Q role or whole K, with a way back to the author's words."""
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
        for form, role in text_refs.references(line, kind):
            if bool(role) != (kind == 'Q') or (form, role) in seen:
                continue
            seen.add((form, role))
            suffix = work.suffix or (f':L{number}' if letter else f':{paragraph}')
            excerpt = text_refs.clip(line, 100)
            yield form, role, dict(via=form.frame(':' + role if role else ''), source=work.address.frame(suffix),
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


def discover(visits, output, reader, points, resume):
    # The reusable shelf question knows types, not the reader's observations or column definitions.
    kinds = [p.kind for p in points]
    shelf = reader.notes.keep(question.describe('search', dict(method_inputs=sorted(kinds))))
    status, result = Original(shelf).read(visits, output, resume=resume)
    if status != 200:
        return status, result
    # A book fits either order. Show the example in the order the reader brought the two inputs.
    if kinds != sorted(kinds):
        for item in result['items']:
            item['method_roles'].reverse()
    result['using'] = [p.ref for p in points]
    return status, brief.References(reader.origin).render('search', result, business=True)


def try_scope(reader, scope, entries):
    # Only bare relations take a new scope. A cited Q already has its own conditions.
    for form, _, item in entries:
        if form.origin != reader.origin:
            item['reason'] = 'other_guild'
            continue
        rel = relation.known(reader.notes, form.object_id)
        if rel is relation.EFFECTS or (rel in (relation.PUBLISHED, relation.REVISED)
                                      and scope != 'guild' and 'article_id' not in scope):
            item['reason'] = 'wrong_scope'
            continue
        item['ref'] = reader.notes.keep(rel.search(scope=scope)).frame()


def browse(visits, output, ref, using, resume=False, place=None):
    if not ref and not using:
        raise InvalidRequest('invalid_fields', '选一篇来翻，或用 --for 带一两件原件或答案列去书架找问法。')
    if ref and resume:
        raise InvalidRequest('no_next_page', '一篇里的问法已列全。去书架找问法时才用 --next。')
    if using and len(using) > 2:
        raise InvalidRequest('invalid_fields', '--for 后放一件或两件原件或答案列。')
    inputs = [Original.resolve(code) for code in using or ()]
    work = Original.resolve(ref) if ref else None
    if work and work.address.kind not in 'DFM':
        raise InvalidRequest('invalid_fields', '请选一篇文献、手稿或一封信，也可以只选其中一段。')
    if place is not None:
        here = Original.resolve(place)
        scope = cli_refs.search_scope(here.address, here.suffix)
        reader = visits.at(here.address.origin).reader(local=True)
    if inputs:
        origins = {o.address.origin for o in inputs if o.address.origin}
        if len(origins) > 1:
            raise brief.WrongOrigin
        origin = next(iter(origins), work.address.origin if work else None)
        if not origin:
            raise InvalidRequest('scope_required', '标记没有所属公会。请在 --for 前指定收录问法的文献。')
        reader = visits.at(origin).reader(local=True)
        points = [crossings.starting_point(reader, o) for o in inputs]
        if not all(p.remote and p.kind in pins.INPUTS for p in points):
            raise InvalidRequest('invalid_fields', '请选能在公会接着问的答案列。')
        if not ref:
            return discover(visits, output, reader, points, resume)
    status, result = work.read(visits, output)
    if status != 200:
        return status, result
    if 'body' not in result:
        raise InvalidRequest('unavailable', '当前读不到正文，无法翻看里面的问法。')
    roles = list(entries(work, result['body'], 'K' if place is not None else 'Q'))
    page = dict(work=work.address.frame(work.suffix), items=[item for _, _, item in roles])
    if result.get('nearby'):
        page['nearby'] = result['nearby']
    if place is not None:
        page['scope'] = here.address.frame()
        try_scope(reader, scope, roles)
    elif inputs:
        if len(points) == 1:
            page['using'] = points[0].ref
        else:
            page.update(using=[p.ref for p in points], pairs=[])
        try_roles(reader, points, roles, page)
    return 200, brief.References(work.address[:2]).shorten(page)
