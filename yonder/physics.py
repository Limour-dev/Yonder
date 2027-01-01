"""The physical world is a directed acyclic graph, not a tree.

Each relation below supplies both a step in an ancestry query and the new
edge to test on writing a fact. Only residence has physical extent; visiting,
mail and invitation deposits do not. No verb or object kind is involved.
"""
from typing import NamedTuple


class Edge(NamedTuple):
    table: str
    child: str
    parent: str
    live: str = '1'


EDGES = (
    Edge('spaces', 'space_id', '{r}.interior_of'),
    Edge('custody', 'id', 'coalesce({r}.holder,{r}.space_id,{r}.attached_to)'),
    Edge('stays', 'member_id', '{r}.space_id', '{r}.residential AND {r}.left_event IS NULL'),
)

# UNION visits each ancestor once, including when several residences converge.
STEPS = '\n'.join(
    f'UNION SELECT {parent.format(r="p")} FROM ancestors JOIN {table} p ON p.{child}=node WHERE {live.format(r="p")}'
    for table, child, parent, live in EDGES
)
CYCLE = f'''EXISTS (WITH RECURSIVE ancestors(node) AS (
    VALUES ({{parent}})
    {STEPS}
) SELECT 1 FROM ancestors WHERE node={{child}})'''


def contains(db, child, parent):
    """Would putting child at parent close a loop? Never disclose the path."""
    return bool(db.execute('SELECT ' + CYCLE.format(child='?1', parent='?2'), (child, parent)).fetchone()[0])


def acyclic(db):
    """Check a completed world in one pass over the same physical relations."""
    from graphlib import CycleError, TopologicalSorter
    graph = TopologicalSorter()
    for table, child, parent, live in EDGES:
        sql = f'SELECT {child},{parent.format(r="p")} FROM {table} p WHERE {live.format(r="p")}'
        for node, above in db.execute(sql):
            if above is not None:
                graph.add(node, above)
    try:
        graph.prepare()
    except CycleError:
        return False
    return True


def install(db):
    # Starting from an acyclic world, any new cycle must contain the new edge.
    # AFTER sees the replacement, never an obsolete position of the same object.
    for table, child, parent, live in EDGES:
        target = parent.format(r='NEW')
        cycle = CYCLE.format(child=f'NEW.{child}', parent=target)
        for op in ('INSERT', 'UPDATE'):
            db.execute(f'''CREATE TRIGGER acyclic_{table}_{op} AFTER {op} ON {table}
                WHEN {live.format(r='NEW')} AND {target} IS NOT NULL AND {cycle}
                BEGIN SELECT RAISE(ABORT,'containment_cycle'); END''')
