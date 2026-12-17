"""Failure reporting shared by the read-only ledger replays."""


class AuditError(ValueError):
    """Only fixed diagnostics and numeric positions; never include receipt contents."""


def require(ok, problem, seq=None):
    if not ok:
        raise AuditError(problem if seq is None else f'{problem} at transfer {seq}')
