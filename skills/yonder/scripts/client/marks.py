"""What this member has read. A turn owns its place and its choice of edition."""
from contextlib import contextmanager
from dataclasses import dataclass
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

    @property
    def cursor(self):
        return json.loads(self.previous) if self.previous is not None else None

    def leave(self, seen, cursor):
        seen.append(partial(self.advance, cursor))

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


def space_version(db, scope, action, data):
    """Read the guard inside the transaction reserving a new write, never on retry."""
    observations(db)
    source, target = ('backup', data['offer_id']) if action == 'use-backup' else ('space', data['space_id'])
    row = db.execute('SELECT version FROM observed WHERE target=?', (index(scope, source, target),)).fetchone()
    if not row:
        raise InvalidRequest('observation_required', 'inspect space on this device first; nothing sent')
    return row[0]


@dataclass(frozen=True)
class Marks:
    home: Path
    scope: bytes
    resolve: Callable[[Path], str | None] | None = None

    @cached_property
    def turn(self):
        return self.resolve(self.home) if self.resolve else None

    def page(self, action, filters, resume=False):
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
        return Bookmark(path, query, previous)

    def edition(self, kind, target):
        return index(self.scope, kind, [self.turn, target])

    def revise(self, action, data):
        if action not in ('edit-issue', 'edit-clause', 'fill-clause', 'delete-clause') or 'revision_id' in data:
            return
        kind = action.split('-')[1]
        key = self.edition(kind, data[kind + '_id'])
        with private_database(self.home / 'writes.sqlite3') as db:
            observations(db)
            row = db.execute('SELECT version FROM observed WHERE target=?', (key,)).fetchone()
        if not row or not row[0]:
            raise InvalidRequest('observation_required', '请先打开原件核对。读过不同版本时，请在原件后写明选定的版本短码。')
        data['revision_id'] = hex_id(row[0])

    def observe(self, action, result, output):
        """A list can teach a way back, but only an original can supply an edit guard."""
        if action in ('issue', 'clause') and valid_id(result.get('revision_id')):
            key = self.edition(action, result[action + '_id'])
            rows = [(key, int(result['revision_id'], 16))]
            output.seen.append(partial(self.save, rows, ambiguous=not self.turn))
        elif action == 'space':
            rows = [(index(self.scope, 'space', result['space_id']), result['version'])]
            if backup := result.get('backup'):
                rows.append((index(self.scope, 'backup', backup['offer_id']), result['version']))
            output.seen.append(partial(self.save, rows))
        if self.scope and output.view in ('scene', 'brief'):
            provenance.collect(self.home, self.scope, action, result, output.seen)

    def save(self, rows, *, ambiguous=False):
        with private_database(self.home / 'writes.sqlite3') as db:
            observations(db)
            if ambiguous:
                # Without a turn a conflicting edition might be another reader's choice.
                db.executemany('''INSERT INTO observed VALUES (?,?) ON CONFLICT(target)
                                  DO UPDATE SET version=NULL WHERE version IS NOT excluded.version''', rows)
            else:
                db.executemany('INSERT OR REPLACE INTO observed(target,version) VALUES (?,?)', rows)
