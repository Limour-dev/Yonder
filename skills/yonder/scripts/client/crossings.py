"""Two paths can meet before either has yielded an answer."""
from dataclasses import dataclass
import re

from . import pins, question, relation, text_refs
from .addresses import Address, WrongOrigin
from .api_generated import SQL_TABLES
from .cli_request import InvalidRequest


@dataclass(frozen=True)
class Point:
    """A literal address or a whole column, never a sampled row."""
    address: Address
    suffix: str
    kind: str
    remote: bool = True
    scope: dict | None = None

    @property
    def ref(self):
        return self.address.frame(self.suffix)

    @property
    def role(self):
        return self.suffix[1:] if self.address.kind == 'Q' else ''

    def join(self, alias, field):
        return f' JOIN {self.address.frame()} {alias} ON {alias}.{self.role} = {field}'


def starting_point(reader, original, *, implicit_column=False):
    address, suffix = original.address.citation, original.suffix
    if address.kind not in 'KQ' or not (suffix or implicit_column):
        if not pins.accepts(address.kind, suffix):
            raise InvalidRequest('invalid_fields', '请选可提及的原件、文献段落或答案列。')
        return Point(address, suffix, address.kind)
    if address.kind == 'K':
        address = reader.notes.keep(relation.known(reader.notes, address.object_id).search())
    reading = reader.inspect(address)
    fields = reading.columns()
    if not fields:
        raise InvalidRequest('invalid_question', '请先打开原问题或关系，核对有哪些答案列。')
    if not suffix and len(fields) > 1:
        options = '、'.join(text_refs.local(address.frame(':' + role)) for role in fields)
        raise InvalidRequest('ambiguous_column', '请从多列答案中选一列：' + options)
    role = suffix[1:] or next(iter(fields))
    if role not in fields or not role.isidentifier() or not re.fullmatch(r'\w+', role):
        raise InvalidRequest(*question.INVALID)
    kind = fields[role]
    scope = relation.column_scope(kind, reading.filters)
    return Point(address, ':' + role, kind, reading.can_project_remotely(), scope)


def common(columns, kind):
    # Equality of projected sets, not equality within one row. Use the most specific
    # column for the result; permutations should not create new questions.
    ordered = sorted(columns, key=lambda c: (c.kind == '*', c.ref))
    if not all(c.remote for c in ordered):
        return question.describe('common', dict(inputs=[c.ref for c in ordered], kind=kind))
    first, *rest = ordered
    field = 'q0.' + first.role
    sql = f'SELECT {field} AS 共同 FROM {first.address.frame()} q0'
    sql += ''.join(c.join(f'q{i}', field) for i, c in enumerate(rest, 1))
    return question.describe('ask', dict(sql=sql))


def citations(notes, left, right):
    """The authors are roles of the enquiry, not part of its wording."""
    # Independent sets for citation trails. Borrowed questions instead keep same-row bindings.
    if left.role and left.address == right.address:
        sql = f'SELECT t.{right.role} FROM {right.address.frame()} t'
        projection = notes.keep(question.describe('ask', dict(sql=sql)), columns={right.role: right.kind})
        right = Point(projection, right.suffix, right.kind, right.remote, right.scope)
    for a, b, label in ((left, right, '左边的作品引用了右边哪一篇'), (right, left, '右边的作品引用了左边哪一篇')):
        yield label, citation('c.*', 'citations c', dict(SQL_TABLES['citations']),
                              (a, 'c.文献', '文献', '引用者'), (b, 'c.所引文献', '所引文献', '被引作者'))
    tables = 'citations a JOIN citations b ON '
    yield '两边的作品都引用过哪一篇', citation(
        'a.文献 AS 左文献, b.文献 AS 右文献, a.所引文献 AS 共同出处', tables + 'a.所引文献 = b.所引文献',
        dict(左文献='D', 右文献='D', 共同出处='D'),
        (left, 'a.文献', '左文献', '左作者'), (right, 'b.文献', '右文献', '右作者'))
    yield '哪篇后作同时引用了两边', citation(
        'a.所引文献 AS 左文献, b.所引文献 AS 右文献, a.文献 AS 后作', tables + 'a.文献 = b.文献',
        dict(左文献='D', 右文献='D', 后作='D'),
        (left, 'a.所引文献', '左文献', '左作者'), (right, 'b.所引文献', '右文献', '右作者'))


def citation(outputs, tables, fields, *sides):
    bindings = []
    for i, (column, field, role, author) in enumerate(sides):
        if column.kind == 'U':
            publication = relation.PUBLISHED.address(column.address[:2]).frame()
            tables += f' JOIN {publication} p{i} ON p{i}.文献 = {field}'
            outputs += f', p{i}.作者 AS {author}'
            fields[author] = 'U'
            role = author
        bindings.append(dict(name=role, value=column.ref))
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
            if kinds <= {'U', 'D'}:
                for title, (query, fields) in citations(reader.notes, a, b):
                    offer(title, query, fields)
        if not a.scope or not b.scope or a.scope == b.scope:
            args = dict(focus=a.ref, kind=a.kind, other=b.ref, other_kind=b.kind)
            if scope := a.scope or b.scope:
                args['scope'] = scope
            offer('按两边的角色挑一种关系', question.describe('bridges', args))
    if not paths:
        raise InvalidRequest('invalid_question', '找共同项请用同类的列；找关系请并排放两件，留意所在的交谈或空间。')
    hint = '这些是问法，尚未查找。' + ('打开后按原条件向公会重新寻找。' if remote else '含本机条件，不能传出。')
    subject = '　'.join(text_refs.local(p.ref) for p in points)
    return dict(subject=subject, title='沿着这些答案' if columns else '从两处出发', help=hint, paths=paths)
