"""Reader-scoped joins, with set boundaries at counts and unions."""
from dataclasses import dataclass, field, replace
import json
from decimal import Decimal
import sqlite3
from time import monotonic

from . import mentions, references, relations, statements
from .parameters import page_size
from .store import Problem


CATALOG = {
    'roles': {'关系': '*', '序号': 'number', '角色': 'text', '类型': 'text'},
    'bindings': {'记录': 'text', '关系': 'value', '角色': 'text', '对象': 'value', '出处': '*', '声明者': 'U'},
    'connections': {'关系': 'value', '左角色': 'text', '左项': 'value', '右角色': 'text', '右项': 'value', '出处': '*'},
    **{name: view.roles for name, view in relations.VIEWS.items()},
    'citations': {'文献': 'D', '所引文献': 'D', '所引位置': 'D'},
}


def record(key, event, occurrence):
    return "'" + f'{key}:{event}:{occurrence}'.replace("'", "''") + "'"


def witness(key, event, proof):
    source = proof['source']
    path = dict(sources=[source.wire().decode()])
    if key in relations.VIEWS:
        path['occurrence'] = proof['occurrence']
    else:
        offset = proof['occurrence']
        path['claim'] = dict(at=source.claim(event, offset).wire().decode(), source=path['sources'][0],
                             record=record(key.address[3], event, offset), definition=key.wire().decode(),
                             author_id=proof['author_id'], written_at=proof['written_at'])
    return path


@dataclass
class Source:
    key: references.Reference | str
    walk: relations.Walk

    @property
    def roles(self):
        return CATALOG[self.key] if isinstance(self.key, str) else self.walk.roles(self.key)

    @property
    def predicate(self):
        return json.dumps([self.key, self.walk.scope])

    @property
    def located(self):
        return self.key not in (relations.PUBLISHED, relations.REVISED)

    def records(self, wanted):
        """Metadata is finite: enumerate visible base records, never registered expressions."""
        walk = self.walk
        if self.key in relations.VIEWS:
            for event, values, proof in walk.facts(self.key, wanted):
                yield event, list(values.values()), witness(self.key, event, proof)
            return
        if self.key == 'roles':
            for row in walk.db.execute('SELECT * FROM ' + walk.catalog, walk.params):
                key = row['definition_id']
                ref = walk.local(row['kind'], key)
                for index, (role, kind) in enumerate(statements.role_map(json.loads(row['roles'])).items(), 1):
                    yield key, [ref, str(index), f"'{role}'", f"'{kind}'"], dict(sources=[ref.wire().decode()])
            return
        if self.key == 'citations':
            # Join works, but retain the exact address cited and the passage that cited it.
            if walk.scope[0] not in ('G', 'D'):
                return
            sql = "SELECT DISTINCT article_id FROM readable_works JOIN mentions ON event_id=article_id WHERE kind='D'"
            if walk.sources.single:
                sql += ' AND article_id=:single'
            for event, in walk.db.execute(sql + ' AND reader=:actor', dict(actor=walk.actor, single=walk.sources.single)):
                doc = walk.local('D', event)
                locate = mentions.location(walk.db, event, 'D')
                for offset, target, whole in mentions.positions(walk.db, event, None):
                    if target.address[0] == 'D':
                        source = references.Reference(doc.address, locate(offset).number)
                        yield event, [doc, whole, target], dict(sources=[source.wire().decode()])
            return
        if self.key == 'bindings':
            # Opening one quotation should not materialize unrelated originals.
            ref = wanted.get('出处')
            position = ref.position if ref else None
            sql = 'SELECT definition_id,kind FROM ' + walk.catalog
            params = walk.params
            if position:
                if ref.address[1:3] != walk.origin or not walk.sources.visible(position[0]):
                    return
                sql += ' WHERE definition_id IN (SELECT definition_id FROM text_claims WHERE event_id=? AND offset=?)'
                params = (*params, *position)
            elif relation := wanted.get('关系'):
                sql += ' WHERE definition_id=?'
                params = (*params, relation.address[3])
            for key, kind in walk.db.execute(sql, params):
                for event, values, proof in walk.claims(key, position):
                    definition = walk.local(kind, key)
                    path = witness(definition, event, proof)
                    claim = path['claim']
                    for name, value in values.items():
                        yield event, [claim['record'], definition, f"'{name}'", value,
                                      proof['source'].claim(event, proof['occurrence']), walk.local('U', proof['author_id'])], path
            if not position and '关系' not in wanted:
                # A guild source has a SQL name, never a work address or a resident claim.
                for key in relations.VIEWS:
                    for event, values, proof in walk.facts(key, {}):
                        if proof['author_id'] is None:  # An automatic release has no resident declarant.
                            continue
                        identity = record(key, event, proof['occurrence'])
                        for name, value in values.items():
                            yield event, [identity, f"'{key}'", f"'{name}'", value, proof['source'],
                                          walk.local('U', proof['author_id'])], witness(key, event, proof)

    def proof(self, event, position):
        if self.key in (relations.PUBLISHED, relations.REVISED):
            return dict(sources=[self.walk.local('D', event).wire().decode()])
        row = self.walk.sources.visible(event)
        proof = self.walk.proof(event, row, position)
        return witness(self.key, event, proof)


def source(walk, key):
    return Source(key, walk)


def facts(origin, fields, items):
    """Project a page of a reader-authorized search into Q rows and witnesses."""
    for item in items:
        row = {role: references.Reference((kind, *origin, item[field]), None)
               for role, (kind, field) in fields.items()}
        source = item.get('source') or next(iter(row.values())).wire().decode()
        path = [source, *item.get('witnesses', ())]
        yield row, tuple(dict.fromkeys(path))


def wire(value):
    return value if isinstance(value, str) else value.wire().decode().removeprefix('\0')


def frame(value):
    return '\0' + value if value.startswith('{') else value

def scalar_order(a, b):
    # Wire values are canonical, but lexical order misorders 10, fractions of
    # a second, and the closing quote of text. Never round through SQLite REAL.
    def key(v):
        if v.startswith("'"):
            return v[1:-1].replace("''", "'")
        if v.startswith('TIMESTAMP '):
            return v[11:-2]
        return Decimal(v)
    x, y = key(a), key(b)
    return (x > y) - (x < y)


def ordered(value, kind):
    return value + ' COLLATE q_scalar' if kind in statements.SCALARS else value


@dataclass(eq=False)
class Union:
    key: int
    # Earlier expression, cited Q frame, member output positions in union order.
    branches: list[tuple[int, str, list[int]]]


@dataclass
class Plan:
    db: sqlite3.Connection
    program: list
    query: object
    deadline: float
    materialized: dict = field(default_factory=dict)
    args: dict = field(default_factory=dict, init=False)
    evidence: bool = False

    def param(self, value):
        name = f'p{len(self.args)}'
        self.args[name] = value
        return ':' + name

    def local(self, kind, field):
        prefix = self.param('{%s:%016x:%016x:' % (kind, *self.query.origin))
        return f"{prefix}||printf('%016x}}',{field})"

    def native(self, atom):
        key, walk = atom.source.key, atom.source.walk
        if key in (relations.PUBLISHED, relations.REVISED):
            tables = 'published a'
            values = [self.local('U', 'a.author'), self.local('D', 'a.article_id')]
            if key == relations.REVISED:
                tables += " JOIN expression_links ON expression=a.article_id AND predicate='修订'"
                values = [values[1], self.local('D', 'target')]
            where = '1' if walk.scope[0] in ('G', 'D') else '0'
            allowed = f' (SELECT article_id FROM readable_works WHERE reader={self.param(walk.actor)})'
            where += ' AND a.article_id IN' + allowed
            if walk.scope[0] == 'S':
                where = walk.sources.contains('a.article_id', self.param)
            if key == relations.REVISED:
                where += ' AND target IN' + allowed
            if walk.sources.single:
                where += ' AND a.article_id=' + self.param(walk.sources.single)
            proof = 'a.article_id e,0 pos'
        else:
            # Use the very same audience predicates as reading the original. Correlate
            # every arm to the claim event, including revisions.
            tables = 'text_claims claim'
            visible = walk.sources.contains('claim.event_id', self.param)
            where = f'claim.definition_id={self.param(key.address[3])} AND {visible}'
            proof = 'claim.event_id e,claim.offset pos'
            values = []
            for i, (name, col) in enumerate(atom.columns.items()):
                offset = f'json_extract(claim.bindings,{self.param("$." + name)})'
                if self.query.kinds[col] in statements.SCALARS:
                    values.append(offset)
                else:
                    m = f'm{i}'
                    tables += f' JOIN mentions {m} ON {m}.event_id=claim.event_id AND {m}.offset={offset}'
                    target = f'''coalesce((SELECT question_id FROM question_aliases,world g
                        WHERE {m}.kind='Q' AND g.node_id={m}.node_id AND g.guild_id={m}.guild_id
                        AND alias_id={m}.object_id),{m}.object_id)'''
                    values.append(f"printf('{{%s:%016x:%016x:%016x%s}}',{m}.kind,{m}.node_id,{m}.guild_id,"
                                  f"{target},coalesce(':'||coalesce({m}.paragraph,{m}.selection),''))")
        fields = ','.join(f'{v} c{i}' for i, v in enumerate(values))
        return f'(SELECT {proof},{fields} FROM {tables} WHERE {where})'

    def derived(self, child):
        if child not in self.materialized:
            plan = replace(self, query=child, evidence=False)
            # A union already is a distinct answer table. Don't copy it at
            # every nesting level. An enclosing SELECT has its own key.
            atom = child.atoms[0]
            if isinstance(atom.source, Union) and atom.source.key == child.key:
                return plan.union(atom)
            plan.derive()
        return self.materialized[child]

    def union(self, atom):
        # One insertion per member avoids SQLite's compound SELECT limit. Only
        # the union being explained enumerates alternatives; nested uses stay sets.
        union = atom.source
        if union in self.materialized:
            return self.materialized[union]
        explain = self.evidence and self.query.key == union.key
        columns = [f'c{i}' for i in range(len(atom.columns))]
        fields = ','.join(c + ' TEXT' for c in columns)
        key = ','.join(columns + (['pos'] if explain else []))
        name = f'temp.leaf{len(self.materialized)}'
        self.db.execute(f'CREATE TEMP TABLE {name}(e INTEGER,pos TEXT,{fields},PRIMARY KEY({key})) WITHOUT ROWID')
        self.materialized[union] = name
        # On a single outer occurrence, filter each projected member before
        # inserting. Never narrow a shared input or the rows consumed by a count.
        push = self.query is self.program[-1] and len(self.query.atoms) == 1
        for index, ref, projection in union.branches:
            if monotonic() > self.deadline:
                raise Problem('resource_unavailable', 'not enough resources for this query', 503)
            child = self.derived(self.program[index])
            selected = [f'c{i}' for i in projection]
            branch = replace(self)
            where = branch.conditions(dict(zip(atom.columns.values(), selected))) if push else ''
            # Downstream evidence can open the union to see *all* alternatives.
            source = ref if self.query.key == union.key else mentions.frame(self.query.origin, 'Q', union.key)
            proof = branch.param(json.dumps(dict(sources=[source])))
            sql = f"INSERT INTO {name} SELECT 0,{proof},{','.join(selected)} FROM {child} WHERE {where or '1'}"
            self.db.execute(sql + ' ON CONFLICT DO NOTHING', branch.args)
        return name

    def table(self, atom):
        if isinstance(atom.source, Union):
            return self.union(atom)
        if isinstance(atom.predicate, int):
            return self.derived(atom.source)
        if isinstance(atom.source, Source) and (isinstance(atom.source.key, references.Reference)
                                                or atom.source.key in (relations.PUBLISHED, relations.REVISED)):
            return self.native(atom)
        if isinstance(atom.source, Source) and atom.source.key == 'connections':
            # Share the linear binding index. Let SQLite restrict the two sides before
            # pairing them; the same original can contain many unrelated declarations.
            source = Source('bindings', atom.source.walk)
            table = self.leaf(source.predicate, len(CATALOG['bindings']), source.records({}))
            return f'''(SELECT a.e,a.pos,a.c1 c0,a.c2 c1,a.c3 c2,b.c2 c3,b.c3 c4,a.c4 c5
                        FROM {table} a JOIN {table} b ON a.c0=b.c0 AND a.c3<>b.c3)'''
        # Search ports with their own semantics (e.g. excerpts, keyword searches)
        # stream one visible leaf into SQLite, not a list per intermediate question.
        if isinstance(atom.source, Source):
            # Narrow the passage scan only when there are no other aliases of this leaf.
            wanted = {}
            if atom.source.key in (relations.MENTIONED, 'bindings') and len(self.query.atoms) == 1:
                roles = {v: k for k, v in atom.columns.items()}
                for a, b, _ in self.query.tests:
                    if isinstance(a, int) != isinstance(b, int):
                        col, value = (a, b) if isinstance(a, int) else (b, a)
                        if value.startswith('\0'):
                            wanted[roles[col]] = mentions.parse(value, source=True)
            rows = atom.source.records(wanted)
            if wanted:
                # A sibling count may scan this same relation with different restrictions.
                return self.leaf((atom.predicate, tuple(sorted(wanted.items()))), len(atom.columns), rows)
        else:
            rows = atom.source()
        return self.leaf(atom.predicate, len(atom.columns), rows)

    def leaf(self, predicate, width, rows):
        if predicate not in self.materialized:
            name = f'temp.leaf{len(self.materialized)}'
            columns = ','.join(f'c{i} TEXT' for i in range(width))
            self.db.execute(f'CREATE TEMP TABLE {name}(e INTEGER,pos TEXT,{columns})')
            self.materialized[predicate] = name
            marks = ','.join('?' for _ in range(width + 2))
            self.db.executemany(f'INSERT INTO {name} VALUES({marks})',
                                ((event, json.dumps(path), *map(wire, vals)) for event, vals, path in rows))
        return self.materialized[predicate]

    def inputs(self):
        sources, columns, proofs = [], {}, []
        for i, atom in enumerate(self.query.atoms):
            sources.append(f'{self.table(atom)} r{i}')
            columns.update({col: f'r{i}.c{j}' for j, col in enumerate(atom.columns.values())})
            proofs.extend([f'r{i}.e', f'r{i}.pos'])

        sql = ' FROM ' + ','.join(sources)
        if tests := self.conditions(columns):
            sql += ' WHERE ' + tests
        return sql, columns, proofs

    def conditions(self, columns):
        def term(v):
            return columns[v] if isinstance(v, int) else self.param(v.removeprefix('\0'))

        tests = []
        for a, b, parts in self.query.tests:
            x, y = term(a), term(b)
            test = f'{x}={y}'
            if parts:
                # A wire address without its leading NUL has 54 characters, including braces.
                test = f"({test} OR (length({y})=54 AND substr({y},1,1)='{{' AND substr({x},1,53)||'}}'={y}))"
            tests.append(test)
        for a, op, b, kind in self.query.comparisons:
            left = term(a) if op in ('!=', '<>') else ordered(term(a), kind)
            tests.append(f'{left} {op} {term(b)}')
        return ' AND '.join(tests)

    def derive(self):
        # A referenced Q contributes one row per distinct answer, not one per
        # possible proof. A direct source retains every occurrence.
        query = self.query
        inputs, columns, _ = self.inputs()
        for index, argument in query.counts.items():
            what = '*' if argument is None else 'DISTINCT ' + columns[argument]
            columns[index] = f'CAST(count({what}) AS TEXT)'
        for index, (fn, argument) in query.extrema.items():
            columns[index] = f'{fn}({ordered(columns[argument], query.kinds[argument])})'
        if query.group_by:
            inputs += ' GROUP BY ' + ','.join(columns[i] for i in query.group_by)
        if query.extrema:
            # There is no NULL term in Q. Empty inputs have no extreme.
            inputs += ' HAVING count(*)>0'
        fields = ','.join(f'{columns[col]} c{i}' for i, col in enumerate(query.head.values()))
        # No single record proves a count (in particular, zero). Cite the method.
        proof = self.param(json.dumps(dict(sources=[mentions.frame(query.origin, 'Q', query.key)])))
        name = f'temp.leaf{len(self.materialized)}'
        sql = f'CREATE TEMP TABLE {name} AS SELECT DISTINCT 0 e,{proof} pos,{fields}{inputs}'
        if query.order:
            ranked = self.ranked(fields, inputs, columns, query.head, '0 e,' + proof + ' pos')
            names = ','.join(f'c{i}' for i in range(len(query.head)))
            sql = f'CREATE TEMP TABLE {name} AS SELECT e,pos,{names} FROM ({ranked})'
        self.db.execute(sql, self.args)
        self.materialized[query] = name

    def ranked(self, fields, inputs, columns, head, proof, tie=None):
        # Order witnesses before projection: SELECT 谁 ... ORDER BY 时间 DESC
        # chooses each person's latest occurrence, including its actual evidence.
        keys = [ordered(columns[i], self.query.kinds[i]) + ' ' + direction for i, direction in self.query.order]
        outputs = ','.join(columns[i] for i in head.values())
        order = ','.join([*keys, *([tie] if tie else []), outputs])
        sql = (f'SELECT {fields},{proof},row_number() OVER (PARTITION BY {outputs} ORDER BY {order}) witness,'
               f'row_number() OVER (ORDER BY {order}) ordinal{inputs}')
        sql = f'SELECT * FROM ({sql}) WHERE witness=1 ORDER BY ordinal'
        if self.query.top:
            sql += ' LIMIT ' + self.param(self.query.top)
        return sql

    def rows(self, head, limit, skip, *, evidence=False):
        self.evidence = evidence
        inputs, columns, proofs = self.inputs()
        outputs = ','.join(columns[col] for col in head.values())
        # Pick one complete witness per tuple, never independent minima from
        # different proofs. Page *after* choosing, or older claims can reappear.
        order = 'r0.e DESC,' + ','.join(proofs[1:])
        first = self.query.atoms[0].source
        # A role projection can collapse several tuples supported by the same method.
        distinct = evidence and isinstance(first, Union) and self.query.key == first.key and len(head) < len(self.query.head)
        sql = ('SELECT DISTINCT ' if distinct else 'SELECT ') + outputs + ',' + ','.join(proofs)
        if not evidence:
            sql += f',row_number() OVER (PARTITION BY {outputs} ORDER BY {order}) AS witness'
        sql += inputs
        if self.query.order and (not evidence or self.query.top):
            ranked = self.ranked(outputs, inputs, columns, head, ','.join(proofs), order)
            sql = f'SELECT * FROM ({ranked}) ORDER BY ordinal'
        elif evidence:
            keys = [ordered(columns[i], self.query.kinds[i]) + ' ' + d for i, d in self.query.order]
            sql += ' ORDER BY ' + ','.join([*keys, order, outputs])
        else:
            sql = f'SELECT * FROM ({sql}) WHERE witness=1'
            sql += ' ORDER BY e DESC,pos,' + ','.join(str(i + 1) for i in range(len(head)))
        if limit is not None:
            sql += f' LIMIT {self.param(limit + 1)} OFFSET {self.param(skip)}'
        for row in self.db.execute(sql, self.args):
            path, claims = {}, {}
            for atom, event, pos in zip(self.query.atoms, row[len(head)::2], row[len(head)+1::2]):
                proof = json.loads(pos) if isinstance(pos, str) else atom.source.proof(event, pos)
                path.update(dict.fromkeys(proof['sources']))
                if claim := proof.get('claim'):
                    claims[claim['at']] = claim
            bindings = [dict(name=name, value=frame(v)) for name, v in zip(head, row)]
            first, *rest = path
            answer = dict(bindings=bindings, source=first) | (dict(witnesses=rest) if rest else {})
            if claims:
                answer['claims'] = list(claims.values())
            yield answer


class Fingerprint:
    def __init__(self, call):
        from hashlib import sha256
        self.digest = sha256()
        self.count = 0
        self.feed([call.actor, call.data['question_id'], call.data.get('scope'), call.data.get('role')])

    def feed(self, value):
        self.digest.update(json.dumps(value, sort_keys=True, ensure_ascii=False).encode())
        self.digest.update(b'\n')

    def add(self, bindings):
        self.feed(bindings)
        self.count += 1

    def result(self):
        return dict(state=self.digest.hexdigest(), count=self.count)

def evaluate(call, program, head):
    deadline = monotonic() + 5
    plan = Plan(call.db, program, program[-1], deadline)
    call.db.create_collation('q_scalar', scalar_order)
    call.db.set_progress_handler(lambda: monotonic() > deadline, 10000)
    limit, skip = page_size(call.data), call.data['before']
    try:
        if call.action == 'wait-query':
            observation = Fingerprint(call)
            for row in plan.rows(head, None, 0):
                observation.add(row['bindings'])
            return observation.result()
        page = list(plan.rows(head, limit, skip, evidence=call.data.get('evidence', False)))
        return dict(items=page[:limit], next_before=skip + limit if len(page) > limit else None)
    except (sqlite3.OperationalError, sqlite3.DataError) as err:
        if not any(word in str(err) for word in ('interrupt', 'too many', 'too large', 'too deep', 'at most', 'maximum', 'too big')):
            raise
        raise Problem('resource_unavailable', 'not enough resources for this query', 503) from None
    finally:
        call.db.set_progress_handler(None, 0)
        call.db.create_collation('q_scalar', None)
        for name in plan.materialized.values():
            call.db.execute(f'DROP TABLE IF EXISTS {name}')
