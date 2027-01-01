"""Positive, typed, ordered-head conjunctive queries. No physical SQL names here."""
from dataclasses import dataclass

from lark import Lark, UnexpectedInput

from . import references, statements
from .store import Problem


LOCATED = {kind.upper() for kind in references.CLAIM_SOURCES} | {'Q', '*', 'value'}


def compatible(a, b):
    # Only reflective columns range over both addresses and typed literals.
    return (a == b or 'value' in (a, b)
            or '*' in (a, b) and a not in statements.SCALARS and b not in statements.SCALARS)


INVALID = ('invalid_question', 'check the SELECT, role names, aliases, types and scope')
LIMIT = ('resource_unavailable', 'query exceeds this node’s evaluation budget', 503)
# Only a frame or a named logical view can introduce a relation. No SQLite dialect fallback.
SQL = Lark(r'''
    ?start: query ";"?
    query: "select"i "distinct"i? outputs "from"i source join* ["where"i conditions] [grouping]
    outputs: item ("," item)*
    item: "*" | NAME "." "*" -> star | column ["as"i NAME]
        | _COUNT "(" ("*" | "distinct"i column) ")" "as"i NAME -> count
    grouping: _GROUP_BY column ("," column)*
    _COUNT.1: /count(?=\s*\()/i
    _GROUP_BY.1: /group\s+by\b/i
    source: (FRAME | NAME) ["as"i? NAME]
    join: "inner"i? "join"i source "on"i conditions
    conditions: predicate ("and"i predicate)*
    ?predicate: term "=" term -> equal
              | column "in"i "(" query ")" -> member
              | "(" conditions ")"
    ?term: column | FRAME | STRING | NUMBER | "timestamp"i STRING -> stamp
    column: NAME ["." NAME]
    FRAME: /\x00\{[^\x00{}]+\}/
    STRING: /'(?:[^'\x00]|'')*'/
    NUMBER: /[+-]?[0-9]+(?:\.[0-9]+)?/
    NAME: /[^\W\d]\w*/
    %ignore /\s+/
''', parser='lalr', maybe_placeholders=False)


def parse(sql):
    try:
        return SQL.parse(sql)
    except UnexpectedInput as err:
        raise Problem('invalid_question', f'unsupported relational SQL at {err.line}:{err.column}') from None


def reference(value):
    frame = references.SOURCE_FRAME.fullmatch(value.encode())
    if not frame:
        raise Problem(*INVALID)
    return references.from_frame(frame)


@dataclass(frozen=True)
class Atom:
    predicate: str | int  # Integers refer to earlier queries in a dependency program.
    columns: dict[str, int]
    source: object


class Query:
    """Each FROM occurrence introduces fresh variables. Constants are canonical wire strings."""
    def __init__(self, origin, key=None):
        self.key = key
        self.origin = origin
        self.atoms = []
        self.kinds = []
        self.located = set()
        self.tests = []
        self.head = {}
        self.group_by = []
        self.counts = {}  # Fresh output column -> distinct input column, or None for every match.

    def reserve(self, *, atoms=0, fields=0, tests=0):
        # Estimated working set of expanded occurrences, including column
        # maps, integers, equality tuples and temporary lookup tables.
        size = (512 * (len(self.atoms) + atoms) + 160 * (len(self.kinds) + fields)
                + 96 * (len(self.tests) + tests))
        if size > 12 << 20:
            raise Problem(*LIMIT)

    def atom(self, predicate, roles, source, *, located=True):
        self.reserve(atoms=1, fields=len(roles))
        columns = {}
        for name, kind in roles.items():
            index = len(self.kinds)
            columns[name] = index
            self.kinds.append(kind)
            if located and kind in LOCATED:
                self.located.add(index)
        self.atoms.append(Atom(predicate, columns, source))
        return columns

    def include(self, index, child):
        columns = self.atom(index, child.schema(), child, located=False)
        self.located.update(columns[name] for name, col in child.head.items() if col in child.located)
        return columns

    def schema(self):
        return {name: self.kinds[i] for name, i in self.head.items()}

    def compare(self, left, right, *, fill=False):
        def kind(term):
            if isinstance(term, int):
                return self.kinds[term]
            if term.startswith('\0'):
                return reference(term).kind
            return statements.scalar(term).kind

        a, b = kind(left), kind(right)
        if not compatible(a, b):
            raise Problem(*INVALID)
        # Unlocated bindings include parts. SQL equality is always exact.
        parts = fill and left in self.located and b in LOCATED and (
            isinstance(right, int) or not reference(right).locator)
        self.reserve(tests=1)
        self.tests.append((left, right, parts))

    def select(self, tree, resolve, *, nested=False):
        outputs, first, *rest = tree.children
        counting = any(item.data == 'count' for item in outputs.children)
        if counting and nested:
            raise Problem(*INVALID)
        tables = {}

        def introduce(source):
            key, *alias = map(str, source.children)
            name = alias[0] if alias else key
            if name in tables:
                raise Problem(*INVALID)
            tables[name] = resolve(key)

        def term(node):
            if isinstance(node, str):
                value = str(node)
                if value.startswith('\0'):
                    reference(value)
                    return value
                return statements.scalar(value).literal
            if node.data == 'stamp':
                return statements.scalar('TIMESTAMP ' + node.children[0]).literal
            *prefix, name = map(str, node.children)
            candidates = [cols[name] for alias, cols in tables.items() if name in cols and (not prefix or prefix[0] == alias)]
            if len(candidates) != 1:
                raise Problem(*INVALID)
            return candidates[0]

        def where(node):
            if node.data == 'conditions':
                for child in node.children:
                    where(child)
                return
            a, b = node.children
            if node.data == 'member':
                # Flattening IN preserves existence, not the number of matches.
                if counting:
                    raise Problem(*INVALID)
                sub = self.select(b, resolve, nested=True)
                if len(sub) != 1:
                    raise Problem(*INVALID)
                self.compare(term(a), next(iter(sub.values())))
            else:
                self.compare(term(a), term(b))

        introduce(first)
        for clause in rest:
            if clause.data == 'grouping':
                if not counting:
                    raise Problem(*INVALID)
                self.group_by = list(map(term, clause.children))
                continue
            if clause.data == 'join':
                source, clause = clause.children
                introduce(source)
            where(clause)
        head = {}
        for item in outputs.children:
            if item.data == 'count':
                *argument, alias = item.children
                index = len(self.kinds)
                self.reserve(fields=1)
                self.counts[index] = term(argument[0]) if argument else None
                self.kinds.append('number')
                pairs = [(str(alias), index)]
            elif item.data == 'star':
                alias = str(item.children[0])
                if alias not in tables:
                    raise Problem(*INVALID)
                pairs = tables[alias].items()
            elif not item.children:
                pairs = (pair for cols in tables.values() for pair in cols.items())
            else:
                column, *alias = item.children
                pairs = [(str(alias[0] if alias else column.children[-1]), term(column))]
            for name, index in pairs:
                if name in head or not name.isidentifier():
                    raise Problem(*INVALID)
                head[name] = index
        if counting and set(head.values()) - self.counts.keys() - set(self.group_by):
            raise Problem(*INVALID)
        return head

    def outline(self):
        return dict(sources=[a.predicate for a in self.atoms], widths=[len(a.columns) for a in self.atoms],
                    head=list(self.head.values()), kinds=list(self.schema().values()),
                    **(dict(group_by=self.group_by, counts=list(self.counts.values())) if self.counts else {}),
                    equal=[[a, b] for a, b, part in self.tests if not part],
                    parts=[[a, b] for a, b, part in self.tests if part])

    def instantiate(self, earlier):
        """Inline already verified children, freshening every occurrence independently."""
        # A count consumes whole answer sets, never inlined derivations.
        if self.counts or all(isinstance(a.predicate, str) for a in self.atoms):
            return self
        result = Query(self.origin, self.key)

        def copy(atom, owner):
            roles = {name: owner.kinds[i] for name, i in atom.columns.items()}
            fresh = result.atom(atom.predicate, roles, atom.source, located=False)
            result.located.update(fresh[name] for name, i in atom.columns.items() if i in owner.located)
            return fresh

        columns = {}
        for atom in self.atoms:
            if isinstance(atom.predicate, str) or earlier[atom.predicate].counts:
                output = copy(atom, self)
            else:
                child = earlier[atom.predicate]
                fresh = {}
                for leaf in child.atoms:
                    cols = copy(leaf, child)
                    fresh.update(zip(leaf.columns.values(), cols.values()))
                result.import_tests(child, fresh)
                output = {name: fresh[i] for name, i in child.head.items()}
            columns.update(zip(atom.columns.values(), output.values()))
        result.import_tests(self, columns)
        result.head = {name: columns[i] for name, i in self.head.items()}
        return result

    def import_tests(self, query, columns):
        self.reserve(tests=len(query.tests))
        self.tests.extend((columns.get(a, a), columns.get(b, b), part) for a, b, part in query.tests)

    def equality(self):
        """Represent each exact equality class by its literal, if any."""

        parent = {}

        def root(v):
            while v in parent:
                parent[v] = parent.get(parent[v], parent[v])
                v = parent[v]
            return v

        for a, b, parts in self.tests:
            if parts:
                continue
            x, y = root(a), root(b)
            if x != y:
                if isinstance(x, int):
                    parent[x] = y
                elif isinstance(y, int):
                    parent[y] = x
                else:
                    raise Problem(*INVALID)
        return root

    def signature(self, order):
        """Check a proposed leaf ordering, not a client-supplied digest. After
        quotienting by equality, first occurrences fix the variable bijection.
        """
        if sorted(order) != list(range(len(self.atoms))):
            raise Problem(*INVALID)
        root = self.equality()
        names = {}

        def label(term):
            value = root(term)
            return names.setdefault(value, len(names)) if isinstance(value, int) else value

        head = [(name, self.kinds[i], i in self.located, label(i)) for name, i in self.head.items()]
        body = [(a.predicate, tuple(map(label, a.columns.values()))) for a in (self.atoms[j] for j in order)]
        parts = {(label(a), label(b)) for a, b, part in self.tests if part}
        return head, body, parts

    def retract(self, targets, *, execution=True):
        """Only execution fixes leaf zero (primary proof and page order)."""
        if not targets:
            return
        if len(targets) != len(self.atoms) or execution and targets[0] != 0:
            raise Problem(*INVALID)
        columns = {}
        for atom, j in zip(self.atoms, targets):
            if not 0 <= j < len(targets) or targets[j] != j or atom.predicate != self.atoms[j].predicate:
                raise Problem(*INVALID)
            columns.update(zip(atom.columns.values(), self.atoms[j].columns.values(), strict=True))

        root = self.equality()
        parts = {(root(a), root(b)) for a, b, part in self.tests if part}
        if any(root(columns[i]) != root(i) for i in self.head.values()):
            raise Problem(*INVALID)
        tests = {}
        for a, b, part in self.tests:
            x, y = columns.get(a, a), columns.get(b, b)
            # Every projected constraint must already hold in the original. Conversely,
            # copying each retained witness to its preimages satisfies every original test.
            if part:
                if (root(x), root(y)) not in parts:
                    raise Problem(*INVALID)
            elif root(x) != root(y):
                raise Problem(*INVALID)
            if part or x != y:
                tests[x, y, part] = None
        self.tests = list(tests)
        self.head = {name: columns[i] for name, i in self.head.items()}
        self.atoms = [a for i, a in enumerate(self.atoms) if targets[i] == i]
