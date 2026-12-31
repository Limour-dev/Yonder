"""Offer ways to use two paths, without reading a page of answers."""
from pathlib import Path

from . import pins, question, relation, text_refs
from .addresses import WrongOrigin
from .api_generated import SQL_TABLES
from .cli_request import InvalidRequest
from .crossings import Point, common, starting_point
from .ydr import Module


def citations(notes, left, right):
    """Follow citations between two documents or two columns of documents."""
    # Independent sets for citation trails. Borrowed questions instead keep same-row bindings.
    if left.role and left.address == right.address:
        sql = f'SELECT t.{right.role} FROM {right.address.frame()} t'
        projection = notes.keep(question.describe('ask', dict(sql=sql)), columns={right.role: right.kind})
        right = Point(projection, right.suffix, right.kind, right.remote)
    for a, b, label in ((left, right, '左边的作品引用了右边哪一篇'), (right, left, '右边的作品引用了左边哪一篇')):
        yield label, citation('c.*', 'citations c', dict(SQL_TABLES['citations']),
                              (a, '文献'), (b, '所引文献'))
    for title, file, column in (('两边的作品都引用过哪一篇', 'common-source.ydr', '共同出处'),
                                ('哪篇后作同时引用了两边', 'common-reader.ydr', '后作')):
        path = Path(__file__).parent.parent / 'stdlib' / file
        module = Module(path.read_text(encoding='utf-8'), file, notes.origin)
        query = module.bind(module.evaluate(), dict(左文献=left, 右文献=right))
        yield title, (query, dict.fromkeys(('左文献', '右文献', column), 'D'))


def citation(outputs, tables, fields, *sides):
    bindings = [dict(name=role, value=column.ref) for column, role in sides]
    return relation.constrained('ask', dict(sql=f'SELECT {outputs} FROM {tables}'), bindings, fields), fields


def meet(reader, originals):
    if any(o.address.subject.origin not in (None, reader.origin) for o in originals):
        raise WrongOrigin
    points = [starting_point(reader, o, implicit_column=True) for o in originals]
    columns = all(p.role for p in points)
    if not columns and len(points) != 2:
        raise InvalidRequest('invalid_question', '并排放两件原件或答案列；找多处的共同项请都用答案列。')
    paths = []

    def offer(title, query, fields=None):
        addr = reader.notes.keep(query, columns=fields)
        paths.append(dict(title=title, ref=text_refs.local(addr.frame())))

    kinds = {p.kind for p in points}
    remote = all(p.remote for p in points)
    if columns and all(relation.compatible(a, b) for a in kinds for b in kinds):
        kind = next(iter(kinds - {'*'}), '*')
        label = {'U': '共同的人', 'D': '共同的文献'}.get(kind, '共同出现的值')
        offer(label, common(points, kind), {'共同': kind} if remote else None)
    if len(points) == 2:
        a, b = points
        if remote and kinds <= pins.INPUTS:
            paths.extend(pins.paired_paths(reader.notes, a, b))
            paths.append(pins.shelf_path(a.ref, b.ref))
        if remote and not kinds & relation.SCALARS:
            label = '同一条记录里，两边各是什么角色'
            if columns:
                sql = (f'SELECT a.{a.role} AS 左项, c.左角色, c.关系, c.右角色, b.{b.role} AS 右项 FROM connections c'
                       + a.join('a', 'c.左项') + b.join('b', 'c.右项'))
                offer(label, question.describe('ask', dict(sql=sql)),
                      dict(左项=a.kind, 左角色='text', 关系=dict(SQL_TABLES['connections'])['关系'], 右角色='text', 右项=b.kind))
            else:
                fields = dict(SQL_TABLES['connections'])
                bindings = [dict(name='左项', value=a.ref), dict(name='右项', value=b.ref)]
                offer(label, relation.constrained('ask', dict(sql='SELECT * FROM connections'), bindings, fields), fields)
            if kinds == {'D'}:
                for title, (query, fields) in citations(reader.notes, a, b):
                    offer(title, query, fields)
    if not paths:
        raise InvalidRequest('invalid_question', '找共同项请用同类的列；找关系请并排放两件，留意所在的交谈或空间。')
    hint = '这些是问法，尚未查找。' + ('打开后按原条件向公会重新寻找。' if remote else '含本机条件，不能传出。')
    subject = '　'.join(text_refs.local(p.ref) for p in points)
    return dict(subject=subject, title='沿着这些答案' if columns else '从两处出发', help=hint, paths=paths)
