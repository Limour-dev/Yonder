"""Failure reporting shared by the read-only ledger replays."""


class AuditError(ValueError):
    """Only fixed diagnostics and numeric positions; never include receipt contents."""


def require(ok, problem, seq=None):
    if not ok:
        raise AuditError(problem if seq is None else f'{problem} at transfer {seq}')


class Records:
    """Match append-only rows to events in order, selecting only the required columns."""

    def __init__(self, db, columns):
        self.rows = {table: db.execute(f'SELECT {fields} FROM {table} ORDER BY rowid')
                     for table, fields in columns.items()}

    def record(self, table, *expected):
        row = next(self.rows[table], None)
        require(row is not None and tuple(row) == expected, table + ' record')

    def check_exhausted(self):
        for table, rows in self.rows.items():
            require(next(rows, None) is None, 'unexpected ' + table)
