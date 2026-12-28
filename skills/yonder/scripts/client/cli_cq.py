"""Bounded, device-side CQ search. Only occurrence indices travel back to the guild."""
from collections import Counter, defaultdict
from hashlib import sha256
from itertools import chain, count
from time import monotonic
from typing import NamedTuple

from .common import encode


SECONDS = 2.0


class Graph(NamedTuple):
    head: tuple
    atoms: tuple
    empty: bool


def expand(node, earlier):
    """Freshen reduced dependencies before unifying the caller's equalities."""
    columns, atoms, parts = [], [], []
    variables = count()
    empty = False
    width_used = 0
    for source, width in zip(node['sources'], node['widths'], strict=True):
        if isinstance(source, str):
            terms = tuple(next(variables) for _ in range(width))
            columns.extend(terms)
            atoms.append((source, terms))
            width_used += width
        else:
            child = earlier[source]
            empty |= child.empty
            fresh = defaultdict(variables.__next__)

            def rename(x):
                return fresh[x] if isinstance(x, int) else x

            columns.extend(map(rename, child.head))
            for pred, terms in child.atoms:
                if pred == 'part':
                    parts.append((pred, tuple(map(rename, terms))))
                else:
                    width_used += len(terms)
                    atoms.append((pred, tuple(map(rename, terms))))
        if len(atoms) > 1024 or max(width_used, len(parts)) > 65536:
            raise OverflowError

    parent = {}

    def root(x):
        while x in parent:
            parent[x] = parent.get(parent[x], parent[x])
            x = parent[x]
        return x

    def term(x):
        return root(columns[x]) if isinstance(x, int) else x

    for left, right in node['equal']:
        a, b = term(left), term(right)
        if a != b:
            if isinstance(a, int):
                parent[a] = b
            elif isinstance(b, int):
                parent[b] = a
            else:
                empty = True
    parts.extend(('part', tuple(map(term, pair))) for pair in node['parts'])
    body = tuple((p, tuple(map(root, ts))) for p, ts in chain(atoms, parts))
    return Graph(tuple(map(term, node['head'])), body, empty)


def fold_leaf(drop, body, choices, fixed, uses, check):
    pred, terms = body[drop]
    # A private existential can be folded without searching the rest of the body.
    shared = {x: x for x in terms if uses[x] > 1 or x in fixed}
    for j in choices[pred]:
        check()
        if j == drop:
            continue
        env = shared.copy()
        if all((env.setdefault(x, y) if isinstance(x, int) else x) == y for x, y in zip(terms, body[j][1])):
            return {drop: j}


def retraction(drop, body, choices, fixed, check):
    """An image can always be chosen pointwise fixed (take a power of an
    endomorphism). Bind target terms to themselves as soon as we choose them.
    """
    order = [drop, *sorted(body.keys() - {drop}, key=lambda i: len(choices[body[i][0]]))]
    result = {}

    def visit(k, env):
        if k == len(order):
            return True
        i = order[k]
        p, xs = body[i]
        for j in chain((i,), (other for other in choices[p] if other != i)):
            check()
            if j == drop:
                continue
            ys = body[j][1]
            new = env.copy()
            if (all(new.setdefault(y, y) == y for y in ys)
                    and all((new.setdefault(x, y) if isinstance(x, int) else x) == y for x, y in zip(xs, ys))):
                result[i] = j
                if visit(k + 1, new):
                    return True
        return False

    if visit(0, {x: x for x in fixed}):
        return result
    return None


def reduce_graph(graph, targets, check, *, execution):
    """Compose each successful fold immediately, including on a later timeout."""
    fixed = set(graph.head)
    if execution:
        fixed.update(graph.atoms[0][1])
    body = {i: graph.atoms[i] for i, j in enumerate(targets) if i == j}
    choices = defaultdict(dict)
    uses = Counter()
    for i, (p, xs) in body.items():
        uses.update(set(xs))
        choices[p][i] = None
    # Exhaust easy wins across the whole query before a hard branch eats the budget.
    for local in (True, False):
        for i in reversed(tuple(body)):
            check()
            if i not in body or (execution and not i) or len(choices[body[i][0]]) == 1:
                continue
            step = (fold_leaf(i, body, choices, fixed, uses, check) if local else
                    retraction(i, body, choices, fixed, check))
            if not step:
                continue
            targets[:] = [step.get(j, j) for j in targets]
            for j, dest in step.items():
                if dest != j:
                    p, xs = body.pop(j)
                    uses.subtract(set(xs))
                    del choices[p][j]


def canonical(head, body, check):
    """Least first-occurrence labeling of the core. Explore every tied prefix."""
    def label(terms, names):
        return tuple((0, names.setdefault(x, len(names))) if isinstance(x, int) else (1, x) for x in terms)

    def visit(atoms, env):
        if not atoms:
            return ()
        best, ties = None, []
        for atom in atoms:
            check()
            names = env.copy()
            candidate = atom[0], label(atom[1], names)
            if best is None or candidate < best:
                best, ties = candidate, []
            if candidate == best:
                ties.append((atom, names))
        return (best, *min(visit(atoms - {a}, names) for a, names in ties))

    names = {}
    return label(head, names), visit(set(body), names)


def plan(origin, outline, cache):
    until = monotonic() + SECONDS

    def check():
        if monotonic() >= until:
            raise TimeoutError

    earlier, proofs = [], []
    for node in outline:
        try:
            graph = expand(node, earlier)
        except OverflowError:
            return None, None
        key = sha256(encode([origin, node['kinds'], graph])).digest()
        saved = cache(key)
        if saved:
            targets, complete, identity = saved
            targets = targets.copy()
        else:
            targets, complete, identity = list(range(len(graph.atoms))), graph.empty, None
        if not graph.empty and not complete:
            try:
                reduce_graph(graph, targets, check, execution=True)
                complete = True
            except (TimeoutError, RecursionError):
                pass
        # Parts are tests, not leaf occurrences. The guild maps them by the same substitution.
        proof = [j for j, (p, _) in zip(targets, graph.atoms) if p != 'part']
        proofs.append(proof if any(i != j for i, j in enumerate(proof)) else [])
        image = tuple(a for i, a in enumerate(graph.atoms) if targets[i] == i)
        earlier.append(Graph(graph.head, image, graph.empty))
        if node is outline[-1] and identity is None:
            try:
                if graph.empty:
                    form = ['empty', sorted({p for p, _ in image if p != 'part'})]
                else:
                    # The primary proof is an execution detail, not part of mathematical identity.
                    core = targets.copy()
                    reduce_graph(graph, core, check, execution=False)
                    form = canonical(graph.head, [a for i, a in enumerate(graph.atoms) if core[i] == i], check)
                identity = sha256(encode(['cq1', origin, node['kinds'], form])).hexdigest()
            except (TimeoutError, RecursionError):
                pass
        state = [targets, complete, identity]
        if state != saved:
            cache(key, state)
    return proofs if any(proofs) else None, identity
