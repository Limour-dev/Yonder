"""Per-turn bookmarks and observed space stays."""
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import cached_property, partial
import json
from pathlib import Path
from typing import Callable

from .brief import private_database
from .cli_request import InvalidRequest
from .common import encode, index


class NoNextPage(ValueError):
    pass


@dataclass(frozen=True)
class Bookmark:
    path: Path
    query: bytes
    previous: bytes | None
    seen: list = field(repr=False, compare=False)

    @property
    def cursor(self):
        return json.loads(self.previous) if self.previous is not None else None

    def leave(self, cursor):
        self.seen.append(partial(self.advance, cursor))

    def advance(self, cursor):
        """Only after delivery, and only if nobody has already turned this page."""
        try:
            with pages(self.path) as db:
                db.execute('BEGIN IMMEDIATE')
                if self.previous is None:
                    db.execute('DELETE FROM pages WHERE query=?', (self.query,))
                elif not db.execute('DELETE FROM pages WHERE query=? AND cursor=?', (self.query, self.previous)).rowcount:
                    return
                if cursor:
                    db.execute('INSERT INTO pages VALUES (?,?)', (self.query, encode(cursor)))
                    db.execute('''DELETE FROM pages WHERE rowid <= (
                        SELECT rowid FROM pages ORDER BY rowid DESC LIMIT 1 OFFSET 256)''')
        except OSError:
            pass  # next_before remains usable manually.


@contextmanager
def pages(path):
    with private_database(path) as db:
        db.execute('CREATE TABLE IF NOT EXISTS pages (query BLOB PRIMARY KEY, cursor BLOB)')
        yield db


def observations(db):
    db.execute('CREATE TABLE IF NOT EXISTS observed (target BLOB PRIMARY KEY, membership_id TEXT)')


@dataclass(frozen=True)
class Observation:
    """Where to look for a missing condition, not permission to look again on retry."""
    target: bytes

    def read(self, db):
        observations(db)
        row = db.execute('SELECT membership_id FROM observed WHERE target=?', (self.target,)).fetchone()
        if row:
            return row[0]
        raise InvalidRequest('observation_required', 'inspect space on this device first; nothing sent')

    def fields(self, membership_id):
        if not membership_id:
            raise OSError('missing guard')
        return {'membership_id': membership_id}


@dataclass(frozen=True)
class Marks:
    home: Path
    scope: bytes
    resolve: Callable[[Path], str | None] | None = None

    @cached_property
    def turn(self):
        return self.resolve(self.home) if self.resolve else None

    def page(self, action, filters, resume=False, *, seen):
        """Only the fingerprint of the expanded filters belongs in the bookmark."""
        scope = self.scope + (encode(self.turn) if self.turn else b'')
        query = index(scope, action, filters)
        path = self.home / 'references.sqlite3'
        previous = None
        if resume:
            with pages(path) as db:
                row = db.execute('SELECT cursor FROM pages WHERE query=?', (query,)).fetchone()
                if not row:
                    raise NoNextPage
                previous, = row
        return Bookmark(path, query, previous, seen)


    def condition(self, action, data):
        if action == 'leave-space' and data.get('membership_id') is None:
            return Observation(index(self.scope, 'space', data['space_id']))

    def observe(self, action, result, seen):
        """Only a delivered original can supply an edit guard."""
        if action == 'space':
            rows = [(index(self.scope, 'space', result['space_id']), result['membership_id'])]
            seen.append(partial(self.save, rows))

    def save(self, rows):
        with private_database(self.home / 'writes.sqlite3') as db:
            observations(db)
            db.executemany('INSERT OR REPLACE INTO observed(target,membership_id) VALUES (?,?)', rows)
