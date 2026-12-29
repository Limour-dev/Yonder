"""Two paths can meet before either has yielded an answer."""
from dataclasses import dataclass
import re

from . import question, relation, text_refs
from .addresses import Address, WrongOrigin
from .api_generated import SQL_TABLES
from .cli_request import InvalidRequest
from .common import encode, hex_id


@dataclass(frozen=True)
class Column:
    address: Address
    role: str
    kind: str
    remote: bool
    scope: dict | None

    @property
    def ref(self):
        return self.address.frame(':' + self.role)

    def join(self, alias, field):
        return f' JOIN {self.address.frame()} {alias} ON {alias}.{self.role} = {field}'


def column(reader, address, suffix):
    if address.kind == 'K':
        address = reader.notes.keep(relation.known(reader.notes, address.object_id).search())
    status, reading = reader.resolve(hex_id(address.object_id))
    if status != 200:
        raise InvalidRequest('unavailable', '原信或定义已不可读。')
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
    return Column(address, role, kind, reading.can_project_remotely(), scope)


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


def works(column, side, field):
    if column.kind == 'D':
        return column.join(side, field)
    publication = relation.PUBLISHED.address(column.address[:2]).frame()
    return (f' JOIN {publication} p{side} ON p{side}.文献 = {field}'
            + column.join(side, f'p{side}.作者'))


def citations(left, right):
    for a, b, label in ((left, right, '左边的作品引用了右边哪一篇'), (right, left, '右边的作品引用了左边哪一篇')):
        sql = ('SELECT c.* FROM citations c' + works(a, 'a', 'c.文献') + works(b, 'b', 'c.所引文献'))
        yield label, sql, dict(SQL_TABLES['citations'])
    sql = ('SELECT a.文献 AS 左文献, b.文献 AS 右文献, a.所引文献 AS 共同出处 '
           'FROM citations a JOIN citations b ON a.所引文献 = b.所引文献'
           + works(left, 'x', 'a.文献') + works(right, 'y', 'b.文献'))
    yield '两边的作品都引用过哪一篇', sql, {'左文献': 'D', '右文献': 'D', '共同出处': 'D'}
    sql = ('SELECT a.所引文献 AS 左文献, b.所引文献 AS 右文献, a.文献 AS 后作 '
           'FROM citations a JOIN citations b ON a.文献 = b.文献'
           + works(left, 'x', 'a.所引文献') + works(right, 'y', 'b.所引文献'))
    yield '哪篇后作同时引用了两边', sql, {'左文献': 'D', '右文献': 'D', '后作': 'D'}


def meet(reader, originals):
    if any(o.address[:2] != reader.origin for o in originals):
        raise WrongOrigin
    columns = [column(reader, o.address, o.suffix) for o in originals]
    paths = []

    def offer(title, query, fields=None):
        addr = reader.notes.keep(query)
        if fields:
            # As for an unopened K, its signature is known without fetching any rows.
            schema = [dict(name=k, kind=v) for k, v in fields.items()]
            reader.notes.store('columns:' + query.key, encode(schema).decode(), {})
        paths.append(dict(title=title, ref=text_refs.local(addr.frame())))

    kinds = {c.kind for c in columns}
    remote = all(c.remote for c in columns)
    if all(relation.compatible(a, b) for a in kinds for b in kinds):
        kind = next(iter(kinds - {'*'}), '*')
        label = {'U': '共同的人', 'D': '共同的文献'}.get(kind, '共同出现的值')
        offer(label, common(columns, kind), {'共同': kind} if remote else None)
    if len(columns) == 2:
        a, b = columns
        if remote and not kinds & relation.SCALARS:
            sql = (f'SELECT a.{a.role} AS 左项, c.左角色, c.关系, c.右角色, b.{b.role} AS 右项 FROM connections c'
                   + a.join('a', 'c.左项') + b.join('b', 'c.右项'))
            offer('同一条记录里，两边各是什么角色', question.describe('ask', dict(sql=sql)),
                  dict(左项=a.kind, 左角色='text', 关系='K', 右角色='text', 右项=b.kind))
            if kinds <= {'U', 'D'}:
                for title, sql, fields in citations(a, b):
                    offer(title, question.describe('ask', dict(sql=sql)), fields)
        if not a.scope or not b.scope or a.scope == b.scope:
            args = dict(focus=a.ref, kind=a.kind, other=b.ref, other_kind=b.kind)
            if scope := a.scope or b.scope:
                args['scope'] = scope
            offer('按两边的角色挑一种关系', question.describe('bridges', args))
    if not paths:
        raise InvalidRequest('invalid_question', '找共同项请用同类的列；找关系请并排放两列，留意所在的交谈或空间。')
    hint = '这些是问法，尚未查找。' + ('打开后按原条件向公会重新寻找。' if remote else '含本机条件，不能传出。')
    return dict(subject='　'.join(text_refs.local(c.ref) for c in columns), title='沿着这些答案', help=hint, paths=paths)
