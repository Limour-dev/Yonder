"""Optional Linux accelerator. Only load the library shipped alongside this Skill."""
from array import array
from functools import cache
from itertools import chain
from pathlib import Path
import sys


@cache
def library():
    if sys.platform != 'linux':
        return None
    return load(Path(__file__).resolve().parents[1] / 'cq' / 'libcq.so')


def load(path):
    try:
        if not path.is_file():
            return None
        from ctypes import CDLL, POINTER, c_double, c_int, c_size_t
        lib = CDLL(str(path))
        common = [POINTER(c_int), c_size_t, c_int, POINTER(c_int)]
        lib.cq_reduce_v1.argtypes = [*common, c_int, c_double]
        lib.cq_order_v1.argtypes = [*common, c_double]
        return lib
    except (ImportError, OSError, AttributeError):
        return None


def pack(head, rows):
    # Dense variables and ordered constants occupy disjoint ranges. Only IDs cross the ABI.
    terms = set(chain(head, chain.from_iterable(xs for _, xs in rows)))
    constants = sorted(x for x in terms if isinstance(x, str))
    ids = {x: i for i, x in enumerate(terms.difference(constants))}
    variables = len(ids)
    ids.update((x, i) for i, x in enumerate(constants, variables))
    data = array('i', [variables, len(head)])
    data.extend(map(ids.__getitem__, head))
    predicates = {}
    for p, xs in rows:
        data.append(predicates.setdefault(p, len(predicates)))
        data.append(len(xs))
        data.extend(map(ids.__getitem__, xs))
    return data


def search(head, rows, deadline, *, targets=None, execution=False):
    """Return a completed map/order or None to use Python. Never retry a timeout."""
    # Below eight rows the packing cost typically exceeds the search itself.
    if len(rows) < 8:
        return None
    lib = library()
    if lib is None:
        return None
    from ctypes import c_int
    data = pack(head, rows)
    n = len(rows)
    output = (c_int * n)()
    args = ((c_int * len(data)).from_buffer(data), len(data), n, output)
    if targets is None:
        status = lib.cq_order_v1(*args, deadline)
    else:
        if len(targets) != n:
            return None
        output[:] = targets
        status = lib.cq_reduce_v1(*args, execution, deadline)
    if status < 0:
        return None
    if targets is not None:
        targets[:] = output
    if status:
        raise TimeoutError
    return output
