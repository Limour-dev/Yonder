"""Reader-scoped joins, with set boundaries at the inputs and outputs of counts."""
from dataclasses import dataclass
import json
import sqlite3
from time import monotonic

from . import mentions, references, relations, statements
from .parameters import page_size
from .store import Problem


CATALOG = {
    'roles': {'关系': 'K', '序号': 'number', '角色': 'text', '类型': 'text'},
    'bindings': {'记录': 'text', '关系': 'K', '角色': 'text', '对象': '*', '出处': '*', '声明者': 'U'},
    'connections': {'关系': 'K', '左角色': 'text', '左项': '*', '右角色': 'text', '右项': '*', '出处': '*'},
    'citations': {'文献': 'D', '所引文献': 'D', '所引位置': 'D'},
}


@dataclass
class Source:
    key: int | str
    walk: relations.Walk

    @property
    def predicate(self):
        return json.dumps([self.key, self.walk.scope])

    @property
    def located(self):
        return self.key not in (relations.PUBLISHED, relations.REVISED)

    def records(self, wanted):
        """Metadata is finite: enumerate visible base records, never registered expressions."""
        walk = self.walk
        if self.key in statements.BUILTINS:
            for event, values, proof in walk.records(self.key, wanted, relations.MAX_ID):
                yield event, list(values.values()), [proof['source'].wire().decode(), None]
            return
        if self.key == 'roles':
            for key, roles in walk.db.execute('SELECT relation_id, roles FROM ' + statements.catalog()):
                ref = walk.local('K', key)
                for index, (role, kind) in enumerate(json.loads(roles).items(), 1):
                    yield key, [ref, str(index), f"'{role}'", f"'{kind}'"], (ref.wire().decode(),)
            return
        if self.key == 'citations':
            # Join works, but retain the exact address cited and the passage that cited it.
            if walk.scope[0] not in ('G', 'D'):
                return
            sql = "SELECT DISTINCT article_id FROM articles JOIN mentions ON event_id=article_id WHERE kind='D'"
            if walk.sources.single:
                sql += ' AND article_id=:single'
            for event, in walk.db.execute(sql, dict(single=walk.sources.single)):
                doc = walk.local('D', event)
                locate = mentions.location(walk.db, event, 'D')
                for offset, _, target, whole in mentions.positions(walk.db, event, None):
                    if target.address[0] == 'D':
                        source = references.Reference(doc.address, locate(offset).number if offset is not None else None)
                        yield event, [doc, whole, target], (source.wire().decode(),)
            return
        if self.key == 'bindings':
            for key, in walk.db.execute('SELECT relation_id FROM ' + statements.catalog()):
                for event, values, proof in walk.records(key, {}, relations.MAX_ID):
                    index = values['原文献'].address[3] if key == relations.REVISED else 0
                    # Event IDs are unique within the origin. An occurrence, not a row number,
                    # identifies one declaration even if other records disappear.
                    record = f"'{key}:{event}:{proof.get('occurrence', index)}'"
                    for name, ref in values.items():
                        if isinstance(ref, references.Reference):
                            yield event, [record, walk.local('K', key), f"'{name}'", ref, proof['source'],
                                          walk.local('U', proof['author_id'])], (proof['source'].wire().decode(),)
            return
        for event, values, proof in walk.links(wanted, relations.MAX_ID):
            yield event, list(values.values()), [proof['source'].wire().decode(), proof.get('note_number'), proof['occurrence']]

    def proof(self, event, position):
        if self.key in (relations.PUBLISHED, relations.REVISED):
            return (self.walk.local('D', event).wire().decode(),)
        row = self.walk.sources.visible(event)
        proof = self.walk.proof(event, row, position, None)
        return (proof['source'].wire().decode(),)


def source(call, key, wanted=None):
    return Source(key, relations.scope(call, key, wanted or {}))


def wire(value):
    return value if isinstance(value, str) else value.wire().decode().removeprefix('\0')


def frame(value):
    return '\0' + value if value.startswith('{') else value


class Plan:
    def __init__(self, db, query, materialized=None):
        self.db, self.query = db, query
        self.args = {}
        self.materialized = {} if materialized is None else materialized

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
            tables = 'articles a'
            values = [self.local('U', 'a.author'), self.local('D', 'a.article_id')]
            if key == relations.REVISED:
                tables += ' JOIN article_relations USING(article_id)'
                values = [values[1], self.local('D', 'source_id')]
            where = '1' if walk.scope[0] in ('G', 'D') else '0'
            if walk.sources.single:
                where += ' AND a.article_id=' + self.param(walk.sources.single)
            proof = 'a.article_id e,0 pos'
        else:
            # Use the very same audience predicates as reading the original. Correlate
            # every arm to the claim event, including revisions and temporary mail.
            tables = 'text_claims claim'
            visible = walk.sources.contains('claim.event_id', self.param)
            where = f'claim.relation_id={self.param(key)} AND {visible}'
            proof = 'claim.event_id e,claim.offset pos'
            values = []
            for i, (name, col) in enumerate(atom.columns.items()):
                offset = f'json_extract(claim.bindings,{self.param("$." + name)})'
                if self.query.kinds[col] in statements.SCALARS:
                    values.append(offset)
                else:
                    m = f'm{i}'
                    tables += f' JOIN mentions {m} ON {m}.event_id=claim.event_id AND {m}.offset={offset}'
                    target = f'''coalesce((SELECT question_id FROM question_aliases,genesis g
                        WHERE {m}.kind='Q' AND g.node_id={m}.node_id AND g.guild_id={m}.guild_id
                        AND alias_id={m}.object_id),{m}.object_id)'''
                    values.append(f"printf('{{%s:%016x:%016x:%016x%s}}',{m}.kind,{m}.node_id,{m}.guild_id,"
                                  f"{target},coalesce(':'||coalesce({m}.paragraph,{m}.selection),''))")
        fields = ','.join(f'{v} c{i}' for i, v in enumerate(values))
        return f'(SELECT {proof},{fields} FROM {tables} WHERE {where})'

    def table(self, atom):
        if isinstance(atom.predicate, int):
            child = atom.source
            if child not in self.materialized:
                Plan(self.db, child, self.materialized).derive()
            return self.materialized[child]
        if (isinstance(atom.source, Source) and isinstance(atom.source.key, int)
                and atom.source.key != relations.MENTIONED and atom.source.key not in statements.BUILTINS):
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
            if atom.source.key == relations.MENTIONED and len(self.query.atoms) == 1:
                roles = {v: k for k, v in atom.columns.items()}
                for a, b, _ in self.query.tests:
                    if isinstance(a, int) != isinstance(b, int):
                        col, value = (a, b) if isinstance(a, int) else (b, a)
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

        def term(v):
            return columns[v] if isinstance(v, int) else self.param(v.removeprefix('\0'))

        tests = []
        for a, b, parts in self.query.tests:
            x, y = term(a), term(b)
            test = f'{x}={y}'
            if parts:
                # A wire address without its leading NUL has 54 characters, including braces.
                test = f"({test} OR (length({y})=54 AND substr({x},1,53)||'}}'={y}))"
            tests.append(test)
        sql = ' FROM ' + ','.join(sources)
        if tests:
            sql += ' WHERE ' + ' AND '.join(tests)
        return sql, columns, proofs

    def derive(self):
        # A referenced Q contributes one row per distinct answer, not one per
        # possible proof. A direct K or catalog leaf retains every occurrence.
        query = self.query
        inputs, columns, _ = self.inputs()
        for index, argument in query.counts.items():
            what = '*' if argument is None else 'DISTINCT ' + columns[argument]
            columns[index] = f'CAST(count({what}) AS TEXT)'
        if query.group_by:
            inputs += ' GROUP BY ' + ','.join(columns[i] for i in query.group_by)
        fields = ','.join(f'{columns[col]} c{i}' for i, col in enumerate(query.head.values()))
        # No single record proves a count (in particular, zero). Cite the method.
        proof = self.param(json.dumps([mentions.frame(query.origin, 'Q', query.key)]))
        name = f'temp.leaf{len(self.materialized)}'
        sql = f'CREATE TEMP TABLE {name} AS SELECT DISTINCT 0 e,{proof} pos,{fields}{inputs}'
        self.db.execute(sql, self.args)
        self.materialized[query] = name

    def rows(self, head, limit, skip, *, evidence=False, ceiling=None):
        facts = ceiling is not None
        inputs, columns, proofs = self.inputs()
        outputs = ','.join(columns[col] for col in head.values())
        # Pick one complete witness per tuple, never independent minima from
        # different proofs. Page *after* choosing, or older claims can reappear.
        order = 'r0.e DESC,' + ','.join(proofs[1:])
        sql = f'SELECT {outputs},' + ','.join(proofs)
        if not evidence:
            sql += f',row_number() OVER (PARTITION BY {outputs} ORDER BY {order}) AS witness'
        sql += inputs
        if evidence:
            sql += f' ORDER BY {order},{outputs}'
        else:
            sql = f'SELECT * FROM ({sql}) WHERE witness=1'
            if facts:
                sql += ' AND e<=' + self.param(ceiling)
            sql += ' ORDER BY e DESC,pos,' + ','.join(str(i + 1) for i in range(len(head)))
        sql += f' LIMIT {self.param(limit + 1)} OFFSET {self.param(skip)}'
        for row in self.db.execute(sql, self.args):
            path = {}
            for atom, event, pos in zip(self.query.atoms, row[len(head)::2], row[len(head)+1::2]):
                refs = json.loads(pos) if isinstance(pos, str) else atom.source.proof(event, pos)
                if isinstance(atom.source, Source) and (atom.source.key == relations.MENTIONED or atom.source.key in statements.BUILTINS):
                    refs = refs[:1]
                path.update(dict.fromkeys(refs))
            bindings = [dict(name=name, value=frame(v)) for name, v in zip(head, row)]
            first, *rest = path
            answer = dict(bindings=bindings, source=first) | (dict(witnesses=rest) if rest else {})
            if facts:
                walk = self.query.atoms[0].source.walk
                event, pos = row[len(head):len(head)+2]
                info = walk.sources.visible(event)
                answer.update(author_id=info['author_id'], written_at=info['written_at'], source_kind=info['kind'])
                if isinstance(pos, str) and (note := json.loads(pos)[1]) is not None:
                    answer['note_number'] = note
                answer['event'] = event
            yield answer


def facts(call, query, definition):
    # A direct find also describes the representative original and its author.
    walk = query.atoms[0].source.walk
    result = evaluate(call, query, query.head, facts=True)
    result.update(relation=relations.describe(definition), scope=mentions.frame(walk.origin, *walk.scope))
    return result


def evaluate(call, query, head, *, facts=False):
    plan = Plan(call.db, query)
    deadline = monotonic() + 5
    call.db.set_progress_handler(lambda: monotonic() > deadline, 10000)
    limit, skip = page_size(call.data), call.data['before']
    try:
        if facts:
            ceiling, skipped = map(int, skip.split(':')) if skip else (relations.MAX_ID, 0)
            page = list(plan.rows(head, limit, skipped, ceiling=ceiling))
            last, count = ceiling, skipped
            for item in page[:limit]:
                event = item.pop('event')
                count = count + 1 if last == event else 1
                last = event
            return dict(items=page[:limit], next_before=f'{last}:{count}' if len(page) > limit else None)
        page = list(plan.rows(head, limit, skip, evidence=call.data.get('evidence', False)))
        return dict(items=page[:limit], next_before=skip + limit if len(page) > limit else None)
    except (sqlite3.OperationalError, sqlite3.DataError) as err:
        if not any(word in str(err) for word in ('interrupt', 'too many', 'too large', 'too deep', 'at most', 'maximum', 'too big')):
            raise
        raise Problem('resource_unavailable', 'not enough resources for this query', 503) from None
    finally:
        call.db.set_progress_handler(None, 0)
        for name in plan.materialized.values():
            call.db.execute(f'DROP TABLE IF EXISTS {name}')
