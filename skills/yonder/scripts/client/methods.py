"""A collection is the work itself. Only a reader's explicit choice can supply an input."""
import re

from . import brief, cli_forms, crossings, pins, question, relation, text_refs
from .cli_request import InvalidRequest
from .reading import Original


def entries(work, body, kinds):
    """First occurrence of each opening, with a way back to the author's words."""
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
        for form, role in text_refs.openings(line):
            if form.kind not in kinds or (form, role) in seen:
                continue
            seen.add((form, role))
            suffix = work.suffix or (f':L{number}' if letter else f':{paragraph}')
            excerpt = text_refs.clip(line, 100)
            yield form, role, dict(via=form.frame(':' + role if role else ''), source=work.address.frame(suffix),
                                   excerpt=excerpt, clipped=excerpt != line)


def try_command(reader, address, point, item):
    """Offer the reader a spelling, not a saved copy of a stranger's letter."""
    if address.origin != reader.origin:
        item['reason'] = 'other_guild'
        return
    try:
        form = reader.command(address)
    except InvalidRequest:
        item['reason'] = 'unavailable'
        return
    targets = list(cli_forms.openings(form, point.kind))
    if targets:
        item['targets'] = targets
    else:
        item['reason'] = 'type_mismatch'


def try_roles(reader, points, entries, page):
    """Read each signature once. Only roles actually cited in this selection can be paired."""
    groups = {}
    for form, role, item in entries:
        if form.kind == 'C':
            try_command(reader, form, points[0], item)
            continue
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


def try_scope(reader, here, scope, entries):
    # A cited Q already has its own conditions. Never reinterpret a subject as a place.
    for address, _, item in entries:
        if address.origin != reader.origin:
            item['reason'] = 'other_guild'
        elif address.kind == 'K':
            rel = relation.known(reader.notes, address.object_id)
            if rel.supports(scope):
                item['ref'] = reader.notes.keep(rel.search(scope=scope)).frame()
            else:
                item['reason'] = 'wrong_scope'
        else:
            try:
                command = reader.command(address)
            except InvalidRequest:
                item['reason'] = 'unavailable'
                continue
            if isinstance(command, cli_forms.CommandForm) and (role := command.place_role(here.kind)):
                # Offer the ordinary preview. Only choosing it makes a local copy of a received form.
                item.update(role=role, title=command.definition.title, effect=command.effect(here.kind))
            else:
                item['reason'] = 'wrong_scope'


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
        scope = question.scope_of(here.address, here.suffix)
        reader = visits.at(here.address.origin).reader(local=True)
    if inputs:
        origins = {o.address.subject.origin for o in inputs if o.address.subject.origin}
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
    # Consulting a guide elsewhere is not a visit to the original or to the chosen place.
    status, result = work.read(visits, output, visit=place is None)
    if status != 200:
        return status, result
    if result.get('body') == {'faded': True}:
        raise InvalidRequest('faded', '原文已消逝，无法翻看里面的问法。')
    if 'body' not in result:
        raise InvalidRequest('unavailable', '当前读不到正文，无法翻看里面的问法。')
    kinds = 'KC' if place is not None else 'Q'
    if place is None and (not inputs or len(points) == 1 and points[0].role):
        kinds = 'QC'
    roles = list(entries(work, result['body'], kinds))
    page = dict(work=work.address.frame(work.suffix), items=[item for _, _, item in roles])
    if result.get('nearby'):
        page['nearby'] = result['nearby']
    if place is not None:
        # The author's introduction is part of the entrance. Keep the selected prose
        # intact and separate from the actions and scope supplied by the reader.
        page.update(scope=here.address.frame(), body=result['body'])
        if work.address.kind == 'D':
            # The text itself can be the subject, even if it offers no methods.
            query = question.describe('mentions', dict(targets=[page['work']], scope=scope))
            page['mentions'] = reader.notes.keep(query).frame()
            if work.address.origin != reader.origin:
                page['cross_guild'] = True
        try_scope(reader, here.address, scope, roles)
    elif inputs:
        if len(points) == 1:
            page['using'] = points[0].ref
        else:
            page.update(using=[p.ref for p in points], pairs=[])
        try_roles(reader, points, roles, page)
    return 200, brief.References(work.address[:2]).shorten(page)
