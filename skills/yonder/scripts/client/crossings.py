"""Two paths can meet before either has yielded an answer."""
from dataclasses import dataclass
import re

from . import pins, question, text_refs
from .addresses import Address
from .cli_request import InvalidRequest


@dataclass(frozen=True)
class Point:
    """A literal address or a whole column, never a sampled row."""
    address: Address
    suffix: str
    kind: str
    remote: bool = True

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
    if address.kind != 'Q' or not (suffix or implicit_column):
        if not pins.accepts(address.kind, suffix):
            raise InvalidRequest('invalid_fields', '请选可提及的原件、文献段落或答案列。')
        return Point(address, suffix, address.kind)
    reading = reader.inspect(address)
    fields = reading.columns()
    if not fields:
        raise InvalidRequest('invalid_question', '请先打开原问题，核对有哪些答案列。')
    if not suffix and len(fields) > 1:
        options = '、'.join(text_refs.local(address.frame(':' + role)) for role in fields)
        raise InvalidRequest('ambiguous_column', '请从多列答案中选一列：' + options)
    role = suffix[1:] or next(iter(fields))
    if role not in fields or not role.isidentifier() or not re.fullmatch(r'\w+', role):
        raise InvalidRequest(*question.INVALID)
    kind = fields[role]
    return Point(address, ':' + role, kind, reading.can_project_remotely())


def common(columns, kind):
    # Equality of projected sets, not equality within one row. Use the most specific
    # column for the result; permutations should not create new questions.
    ordered = sorted(columns, key=lambda c: (c.kind == '*', c.ref))
    if not all(c.remote for c in ordered):
        return question.describe('common', dict(inputs=[c.ref for c in ordered], kind=kind))
    return question.describe('ask', dict(sql=common_sql(ordered)))


def common_sql(columns):
    first, *rest = columns
    field = 'q0.' + first.role
    sql = f'SELECT {field} AS 共同 FROM {first.address.frame()} q0'
    return sql + ''.join(c.join(f'q{i}', field) for i, c in enumerate(rest, 1))


def combine(reader, action, members):
    """Members are distinct, ordered by full address and original role, never by local spelling."""
    schemas = {}
    for address, suffix in members:
        if address not in schemas:
            reading = reader.inspect(address)
            if reading.action not in question.PUBLIC:
                raise InvalidRequest(*question.PRIVATE)
            schemas[address] = reading.columns(describe_local=True)
        fields = schemas[address]
        roles = [suffix[1:]] if suffix else fields
        if not roles or any(r not in fields or not r.isidentifier() or not re.fullmatch(r'\w+', r) for r in roles):
            raise InvalidRequest('invalid_question', '请用原问题的问号菜单核对可选的角色。')

    return combine_typed(action, members, schemas)


def combine_typed(action, members, schemas):
    if not members or len({bool(suffix) for _, suffix in members}) != 1:
        raise InvalidRequest(*question.INVALID)
    first, selected = members[0]
    if selected:
        columns = [Point(a, s, schemas[a][s[1:]]) for a, s in members]
        if len({c.kind for c in columns}) != 1:
            raise InvalidRequest('invalid_question', '所选角色的类型不同。请从每题各选一列同类型的答案。')
    else:
        check_rows(schemas[first], schemas.values())

    if len(members) == 1 and (not selected or action == 'union' and list(schemas[first]) == ['合并']):
        return 'ask', dict(original=first)
    if action == 'union':
        return 'union', dict(members=[a.frame(s) for a, s in members])
    sql = common_sql(columns) if selected else intersection_sql(members, schemas[first])
    return 'ask', dict(sql=sql)


def check_rows(fields, schemas):
    for other in schemas:
        if other.keys() != fields.keys():
            raise InvalidRequest('invalid_question', '整题的原角色名不同。本地别名不改原名，请先用 SELECT … AS … 对齐，或各选一列。')
        for role, kind in fields.items():
            if other[role] != kind:
                raise InvalidRequest('invalid_question', f'「{role}」的类型不同（{kind}、{other[role]}）。请选同类型的答案。')


def intersection_sql(members, fields):
    first, _ = members[0]
    # One alias per whole tuple. Independent column membership would lose co-occurrence.
    roles = sorted(fields)
    outputs = ', '.join('q0.' + role for role in roles)
    sql = f'SELECT {outputs} FROM {first.frame()} q0'
    for i, (address, _) in enumerate(members[1:], 1):
        tests = ' AND '.join(f'q{i}.{r} = q0.{r}' for r in roles)
        sql += f' JOIN {address.frame()} q{i} ON {tests}'
    return sql
