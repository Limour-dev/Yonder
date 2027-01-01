"""Bounded, device-side CQ search. Only occurrence indices travel back to the guild."""
from collections import defaultdict
from hashlib import sha256
from itertools import chain, count
from time import monotonic
from typing import NamedTuple

from . import cq_native
from .common import encode


SECONDS = 5.0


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
        # Planner scratch memory, not an arity or join limit on the question.
        if 512 * len(atoms) + 160 * width_used + 96 * len(parts) > 12 << 20:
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


def check(deadline):
    if monotonic() >= deadline:
        raise TimeoutError


def retraction(drop, body, choices, fixed, uses, deadline, *, local):
    """Only atoms mentioning a moved variable need a new witness. All other
    occurrences stay put. Fix the image pointwise as we choose it.
    """
    result = {}

    def visit(pending, env):
        i = min(pending, key=lambda k: (len(choices[body[k][0]]), k))
        p, xs = body[i]
        for j in choices[p]:
            check(deadline)
            if j == drop or j == i:
                continue
            ys = body[j][1]
            new = env.copy()
            if not all(new.setdefault(y, y) == y for y in ys):
                continue
            if not all((new.setdefault(x, y) if isinstance(x, int) else x) == y for x, y in zip(xs, ys)):
                continue
            result[i] = j
            rest = pending - {i}
            for x, y in zip(xs, ys):
                if x != y and x not in env:
                    rest.update(uses[x])
            rest.difference_update(result)
            if not rest or not local and visit(rest, new):
                return True
            del result[i]
        return False

    if visit({drop}, {x: x for x in fixed}):
        return result


def reduce_graph(graph, targets, deadline, *, execution):
    """Compose each successful fold immediately, including on a later timeout."""
    if cq_native.search(graph.head, graph.atoms, deadline, targets=targets, execution=execution) is not None:
        return
    fixed = set(graph.head)
    if execution:
        fixed.update(graph.atoms[0][1])
    body = {i: graph.atoms[i] for i, j in enumerate(targets) if i == j}
    choices = defaultdict(dict)
    uses = defaultdict(set)
    for i, (p, xs) in body.items():
        for x in xs:
            uses[x].add(i)
        choices[p][i] = None
    # Exhaust easy wins across the whole query before a hard branch eats the budget.
    for local in (True, False):
        for i in reversed(tuple(body)):
            check(deadline)
            if i not in body or (execution and not i) or len(choices[body[i][0]]) == 1:
                continue
            step = retraction(i, body, choices, fixed, uses, deadline, local=local)
            if not step:
                continue
            targets[:] = [step.get(j, j) for j in targets]
            for j in step:
                p, xs = body.pop(j)
                for x in set(xs):
                    uses[x].remove(j)
                del choices[p][j]


def canonical(head, body, deadline, permutation=None):
    """Least first-occurrence labeling of the core. Explore every tied prefix."""
    def label(terms, names):
        return tuple((0, names.setdefault(x, len(names))) if isinstance(x, int) else (1, x) for x in terms)

    def visit(atoms, env):
        # Predicate order is already known. Only a tie in the next label branches.
        prefix, chosen = [], []
        while atoms:
            pred = atoms[-1][0]
            best, ties = None, []
            for i in range(len(atoms) - 1, -1, -1):
                if atoms[i][0] != pred:
                    break
                check(deadline)
                names = env.copy()
                candidate = label(atoms[i][1], names)
                if best is None or candidate < best:
                    best, ties = candidate, []
                if candidate == best:
                    ties.append((i, names))
            prefix.append((pred, best))
            if len(ties) > 1:
                def branch(i, names):
                    suffix, selection = visit(atoms[:i] + atoms[i+1:], names)
                    return suffix, [atoms[i], *selection]
                suffix, selection = min((branch(i, names) for i, names in ties), key=lambda pair: pair[0])
                return prefix + suffix, chosen + selection
            (i, env), = ties
            chosen.append(atoms.pop(i))
        return prefix, chosen

    names = {}
    output = label(head, names)
    atoms = sorted(set(body), key=lambda a: a[0])
    order = cq_native.search(head, atoms, deadline)
    if order is not None:
        chosen = [atoms[i] for i in order]
        form = [(p, label(ts, names)) for p, ts in chosen]
    else:
        atoms.reverse()
        form, chosen = visit(atoms, names)
    if permutation is not None:
        indices = {a: i for i, a in enumerate(a for a in body if a[0] != 'part')}
        permutation.extend(indices[a] for a in chosen if a[0] != 'part')
    return output, form


class Plan(NamedTuple):
    # Execution keeps the first witness. Equivalence need not, and may be unknown.
    reductions: list | None = None
    mathematical_id: str | None = None
    certificate: dict | None = None


def plan(origin, outline, cache):
    # Counts observe multiplicity. The guild accepts no set-reduction proof for such a program.
    if any(node.get(k) for node in outline for k in ('counts', 'extrema', 'order', 'comparisons')):
        return Plan()
    until = monotonic() + SECONDS
    identity = certificate = None

    earlier, proofs = [], []
    for index, node in enumerate(outline):
        # Reserve time for the caller's folds. Unused time flows to later nodes.
        remaining = len(outline) - index
        deadline = until
        if remaining > 1:
            now = monotonic()
            deadline = now + (until - now) / remaining
        try:
            graph = expand(node, earlier)
        except OverflowError:
            return Plan()
        key = sha256(encode([origin, node['kinds'], graph])).digest()
        saved = cache(key)
        if saved:
            targets, complete, identity, *extra = saved
            witness = extra[0] if extra else None
            targets = targets.copy()
        else:
            targets, complete, identity = list(range(len(graph.atoms))), graph.empty, None
            witness = None
        if not graph.empty and not complete:
            try:
                reduce_graph(graph, targets, deadline, execution=True)
                complete = True
            except (TimeoutError, RecursionError):
                pass
        # Parts are tests, not leaf occurrences. The guild maps them by the same substitution.
        proof = [j for j, (p, _) in zip(targets, graph.atoms) if p != 'part']
        proofs.append(proof if any(i != j for i, j in enumerate(proof)) else [])
        image = tuple(a for i, a in enumerate(graph.atoms) if targets[i] == i)
        earlier.append(Graph(graph.head, image, graph.empty))
        if remaining == 1 and (identity is None or not graph.empty and witness is None):
            try:
                if graph.empty:
                    form = ['empty', sorted({p for p, _ in image if p != 'part'})]
                else:
                    # The primary proof is an execution detail, not part of mathematical identity.
                    core = targets.copy()
                    reduce_graph(graph, core, deadline, execution=False)
                    order = []
                    form = canonical(graph.head, [a for i, a in enumerate(graph.atoms) if core[i] == i], deadline, order)
                    leaves = core[:len(proof)]
                    witness = [leaves if any(i != j for i, j in enumerate(leaves)) else [], order]
                identity = sha256(encode(['cq1', origin, node['kinds'], form])).hexdigest()
            except (TimeoutError, RecursionError):
                pass
        if remaining == 1 and witness:
            final, order = witness
            certificate = dict(reductions=[*proofs[:-1], final], order=order)
        state = [targets, complete, identity, witness]
        if state != saved:
            cache(key, state)
    return Plan(proofs if any(proofs) else None, identity, certificate)
