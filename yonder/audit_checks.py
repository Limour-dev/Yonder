"""Failure reporting shared by the read-only ledger replays."""

from . import originals


class AuditError(ValueError):
    """Only fixed diagnostics and numeric positions; never include receipt contents."""


def require(ok, problem, seq=None):
    if not ok:
        raise AuditError(problem if seq is None else f'{problem} at transfer {seq}')


def reused(db, event, actor, size, digest):
    """Check the immutable link and wire bytes, independent of today's audience."""
    row = db.execute('''SELECT u.source_id FROM original_uses u
        JOIN events e ON e.id=u.source_id LEFT JOIN original_uses s ON s.event_id=e.id
        WHERE u.event_id=? AND e.actor=? AND u.root_id=coalesce(s.root_id,e.id)''', (event, actor)).fetchone()
    require(row, 'signed original')
    state, = db.execute('SELECT state FROM original_lives WHERE root_id=?', (originals.root(db, event),)).fetchone()
    if state not in ('clearing', 'gone'):
        stored, = db.execute('SELECT sum(length(content)) FROM text_blocks WHERE event_id=?', (event,)).fetchone()
        require(size == stored and originals.text_digest(db, event) == digest, 'signed original')
    return row[0]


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
