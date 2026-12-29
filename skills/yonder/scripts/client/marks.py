"""What this member has read. A turn owns its place and its choice of edition."""
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import cached_property, partial
import json
from pathlib import Path
from typing import Callable

from . import provenance
from .brief import private_database
from .cli_request import InvalidRequest
from .common import encode, hex_id, index, valid_id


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
    db.execute('CREATE TABLE IF NOT EXISTS observed (target BLOB PRIMARY KEY, version INTEGER)')


@dataclass(frozen=True)
class Observation:
    """Where to look for a missing condition, not permission to look again on retry."""
    target: bytes
    field: str

    def read(self, db):
        observations(db)
        row = db.execute('SELECT version FROM observed WHERE target=?', (self.target,)).fetchone()
        if row and type(row[0]) is int and (self.field == 'version' or row[0] > 0):
            return row[0]
        if self.field == 'revision_id':
            raise InvalidRequest('observation_required', '请先打开原件核对。读过不同版本时，请在原件后写明选定的版本短码。')
        raise InvalidRequest('observation_required', 'inspect space on this device first; nothing sent')

    def fields(self, version):
        if type(version) is not int:
            raise OSError('missing guard')
        return {self.field: hex_id(version) if self.field == 'revision_id' else version}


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

    def edition(self, kind, target):
        return index(self.scope, kind, [self.turn, target])

    def condition(self, action, data):
        if 'version' in data and data['version'] is None:
            source, target = ('backup', data['offer_id']) if action == 'use-backup' else ('space', data['space_id'])
            return Observation(index(self.scope, source, target), 'version')
        if action in ('edit-issue', 'edit-clause', 'fill-clause', 'delete-clause') and 'revision_id' not in data:
            kind = action.split('-')[1]
            return Observation(self.edition(kind, data[kind + '_id']), 'revision_id')

    def revise(self, action, data):
        """A preview has no pending decision. Use the reader's current edition."""
        if condition := self.condition(action, data):
            with private_database(self.home / 'writes.sqlite3') as db:
                data.update(condition.fields(condition.read(db)))

    def observe(self, action, result, seen, *, local):
        """A list can teach a way back, but only an original can supply an edit guard."""
        if action in ('issue', 'clause') and valid_id(result.get('revision_id')):
            key = self.edition(action, result[action + '_id'])
            rows = [(key, int(result['revision_id'], 16))]
            seen.append(partial(self.save, rows, ambiguous=not self.turn))
        elif action == 'space':
            rows = [(index(self.scope, 'space', result['space_id']), result['version'])]
            if backup := result.get('backup'):
                rows.append((index(self.scope, 'backup', backup['offer_id']), result['version']))
            seen.append(partial(self.save, rows))
        if self.scope and local:
            provenance.collect(self.home, self.scope, action, result, seen)

    def save(self, rows, *, ambiguous=False):
        with private_database(self.home / 'writes.sqlite3') as db:
            observations(db)
            if ambiguous:
                # Without a turn a conflicting edition might be another reader's choice.
                db.executemany('''INSERT INTO observed VALUES (?,?) ON CONFLICT(target)
                                  DO UPDATE SET version=NULL WHERE version IS NOT excluded.version''', rows)
            else:
                db.executemany('INSERT OR REPLACE INTO observed(target,version) VALUES (?,?)', rows)
