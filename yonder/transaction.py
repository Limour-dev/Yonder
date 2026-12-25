"""One SQLite write transaction and its post-commit snapshot invalidations."""

from enum import Enum, auto
from functools import cached_property


class Source(Enum):
    TASK = auto()
    ROOM = auto()
    SPACE = auto()
    CREDENTIAL = auto()
    BLOCKS = auto()
    UNREAD = auto()
    DISCUSSION = auto()


class Transaction:
    """Only the connection is reused. Uncommitted hints die with this transaction."""

    def __init__(self, db, on_commit):
        self._db = db
        self._on_commit = on_commit
        self._changes = set()
        self.mailbox = db.mailbox
        self.temporary = False
        self.execute = db.execute
        self.executemany = db.executemany
        self.execute('BEGIN IMMEDIATE')

    @cached_property
    def mailbox_bytes(self):
        # Sample current headroom once per temporary write, not once per node
        # or once per block. Streaming and admission use the same snapshot.
        return self._db.mailbox_budget()

    @property
    def schema(self):
        return 'live' if self.temporary else 'main'

    def changed(self, source: Source, ref: int | None):
        # Never retain a body, receipt or request data across the thread boundary.
        if not isinstance(source, Source) or (ref is not None and type(ref) is not int):
            raise TypeError('expected a source and an optional integer ID')
        self._changes.add((source, ref))

    def commit(self):
        changes = frozenset(self._changes)
        self._db.commit()
        self._changes.clear()
        if changes and self._on_commit is not None:
            self._on_commit(changes)
