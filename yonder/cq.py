"""Positive, typed, ordered-head conjunctive queries. No physical SQL names here."""
from dataclasses import dataclass
from hashlib import sha256
from time import monotonic

from lark import Lark, UnexpectedInput

from . import references, statements
from .common import encode
from .store import Problem


INVALID = ('invalid_question', 'check the SELECT, role names, aliases, types and scope')
LIMIT = ('resource_unavailable', 'query exceeds this node’s evaluation budget', 503)
# Only a frame or a named logical view can introduce a relation. No SQLite dialect fallback.
SQL = Lark(r'''
    ?start: query ";"?
    query: "select"i "distinct"i? outputs "from"i source join* ["where"i conditions]
    outputs: item ("," item)*
    item: "*" | NAME "." "*" -> star | column ["as"i NAME]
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
    predicate: str
    columns: dict[str, int]
    source: object


class Query:
    """Each FROM occurrence introduces fresh variables. Constants are canonical wire strings."""
    def __init__(self, origin):
        self.origin = origin
        self.atoms = []
        self.kinds = []
        self.located = set()
        self.tests = []
        self.head = {}

    def atom(self, predicate, roles, source, *, located=True):
        # Count expanded occurrences, including joins written directly in one SELECT.
        if len(self.atoms) >= 1024 or len(self.kinds) + len(roles) > 65536:
            raise Problem(*LIMIT)
        columns = {}
        for name, kind in roles.items():
            index = len(self.kinds)
            columns[name] = index
            self.kinds.append(kind)
            if located and kind in ('D', 'M', 'F', 'Q', '*'):
                self.located.add(index)
        self.atoms.append(Atom(predicate, columns, source))
        return columns

    def schema(self):
        return {name: self.kinds[i] for name, i in self.head.items()}

    def compare(self, left, right, *, fill=False):
        def kind(term):
            if isinstance(term, int):
                return self.kinds[term]
            if term.startswith('\0'):
                return reference(term).address[0]
            return statements.scalar(term).kind

        a, b = kind(left), kind(right)
        if a != b and ('*' not in (a, b) or a in statements.SCALARS or b in statements.SCALARS):
            raise Problem(*INVALID)
        # Only find's unlocated address pattern includes parts. SQL equality is always exact.
        parts = fill and left in self.located and b in ('D', 'M', 'F', 'Q', '*') and (
            isinstance(right, int) or not reference(right).locator)
        self.tests.append((left, right, parts))

    def select(self, tree, resolve):
        outputs, first, *rest = tree.children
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
                sub = self.select(b, resolve)
                if len(sub) != 1:
                    raise Problem(*INVALID)
                self.compare(term(a), next(iter(sub.values())))
            else:
                self.compare(term(a), term(b))

        introduce(first)
        for clause in rest:
            if clause.data == 'join':
                source, clause = clause.children
                introduce(source)
            where(clause)
        head = {}
        for item in outputs.children:
            if item.data == 'star':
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
        return head

    def identity(self):
        # Keep proofs and execution separate from minimization. Unknown is not inequality.
        try:
            form = self.normal_form()
        except (TimeoutError, RecursionError):
            return None
        return sha256(encode(['cq1', self.origin, list(self.schema().values()), form])).hexdigest()

    def normal_form(self):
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
                    return ['empty', sorted({a.predicate for a in self.atoms})]
        head = tuple(map(root, self.head.values()))
        body = {(a.predicate, tuple(map(root, a.columns.values()))) for a in self.atoms}
        body.update(('part', (root(a), root(b))) for a, b, parts in self.tests if parts)
        return canonical(head, body)


def canonical(head, body):
    """Delete an atom iff there is a head-fixing homomorphism into the remainder.
    Label the core in lexicographically least first-occurrence order, exploring ties.
    """
    until = monotonic() + 0.1

    def check():
        if monotonic() > until:
            raise TimeoutError

    fixed = {x: x for x in head if isinstance(x, int)}

    def maps(atoms, choices, env):
        check()
        if not atoms:
            return True
        pred, terms = atoms[0]
        for target in choices[pred]:
            new = env.copy()
            if all((new.setdefault(x, y) if isinstance(x, int) else x) == y for x, y in zip(terms, target)):
                if maps(atoms[1:], choices, new):
                    return True
        return False

    choices = {}
    for pred, terms in body:
        choices.setdefault(pred, set()).add(terms)
    for atom in tuple(body):
        check()
        pred, terms = atom
        if len(choices[pred]) == 1:
            continue
        choices[pred].remove(terms)
        if maps([atom, *sorted(body - {atom}, key=lambda a: len(choices[a[0]]))], choices, fixed):
            body.remove(atom)
        else:
            choices[pred].add(terms)

    def label(terms, env):
        return tuple((0, env.setdefault(x, len(env))) if isinstance(x, int) else (1, x) for x in terms)

    def visit(atoms, env):
        check()
        if not atoms:
            return ()
        best, ties = None, []
        for atom in atoms:
            names = env.copy()
            candidate = atom[0], label(atom[1], names)
            if best is None or candidate < best:
                best, ties = candidate, []
            if candidate == best:
                ties.append((atom, names))
        return (best, *min(visit(atoms - {a}, names) for a, names in ties))

    names = {}
    return label(head, names), visit(body, names)
