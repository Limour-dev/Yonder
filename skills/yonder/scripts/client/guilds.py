"""The local roll binds a resident's private names to verified memberships, never to projects."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re

from .addresses import Address, AddressBook, WrongOrigin, WrongType, origin_of
from .brief import private_database
from .client_paths import MemberPaths
from .common import unique_fields, valid_id
from .secret_files import StateConflict, check_directory, resident_home


def destination(target, data):
    field = 'destination' if 'destination' in data else 'guild_id'
    if field not in data:
        return
    code = data.pop(field)
    address = AddressBook().lookup([code])[code]
    if field == 'destination' and address.kind == 'S':
        data['space_id'] = f'{address.object_id:016x}'
    elif address.kind != 'G':
        raise WrongType
    target.origin = address[:2]


def keys(variable):
    """A host grants one identity per origin. Reject even duplicate JSON keys."""
    try:
        entries = json.loads(os.environ.get(variable, '{}'), object_pairs_hook=unique_fields)
    except (ValueError, RecursionError) as exc:
        raise WrongOrigin from exc
    if not isinstance(entries, dict):
        raise WrongOrigin
    result = {}
    for name, path in entries.items():
        node, _, guild = name.partition(':')
        if not valid_id(node) or not valid_id(guild) or not isinstance(path, str) or not Path(path).is_absolute():
            raise WrongOrigin
        result[int(node, 16), int(guild, 16)] = path
    return result


def listing(origins, names=None):
    addresses = [Address(node, guild, 'G', guild) for node, guild in origins]
    codes = list(AddressBook().intern(addresses).values())
    result = {'guilds': codes}
    if names:
        result['names'] = dict(zip(codes, names, strict=True))
    return 200, result


def verified(reply, expected=None):
    status, identity = reply
    pair = origin_of(identity) if status == 200 else None
    if not pair or (expected is not None and identity.get('member_id') != expected):
        raise WrongOrigin
    return pair


def local_name(name):
    if not isinstance(name, str) or not re.fullmatch(r'[\w-]{1,64}', name):
        raise StateConflict('use 1–64 letters, digits, _ or - for --as')
    return name


class Roll:
    def __init__(self):
        self.root = resident_home()
        self.grants = keys('YONDER_GUILD_KEYS') if 'YONDER_GUILD_KEYS' in os.environ else None
        self.mapped = self.root is not None or self.grants is not None

    @contextmanager
    def database(self):
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        check_directory(self.root)
        with private_database(self.root / 'guilds.sqlite3') as db:
            db.execute('''CREATE TABLE IF NOT EXISTS stays (
                name TEXT PRIMARY KEY, endpoint TEXT UNIQUE NOT NULL,
                node INTEGER, guild INTEGER, member TEXT, UNIQUE(node,guild))''')
            yield db

    def listing(self):
        if self.grants is not None:
            return listing(self.grants)
        with self.database() as db:
            rows = db.execute('SELECT node,guild,name FROM stays WHERE member IS NOT NULL ORDER BY name').fetchall()
        return listing([(n, g) for n, g, _ in rows], [local_name(name) for _, _, name in rows])

    def paths(self, name):
        folder = self.root / 'guilds'
        check_directory(folder)
        return MemberPaths.select(None, folder / local_name(name) / 'member.key')

    def reserve(self, name, endpoint):
        # Persist the retry destination before generating keys or spending an invitation.
        with self.database() as db:
            db.execute('INSERT OR IGNORE INTO stays(name,endpoint) VALUES (?,?)', (name, endpoint))
            row = db.execute('SELECT member FROM stays WHERE name=? AND endpoint=?', (name, endpoint)).fetchone()
            if not row or row[0] is not None:
                raise StateConflict('name or endpoint already used; check guilds before joining')
        (self.root / 'guilds').mkdir(mode=0o700, exist_ok=True)

    def record(self, name, reply):
        node, guild = verified(reply)
        member = reply[1].get('member_id')
        if not valid_id(member):
            raise WrongOrigin
        with self.database() as db:
            changed = db.execute('''UPDATE OR IGNORE stays SET node=?,guild=?,member=?
                                    WHERE name=? AND member IS NULL''', (node, guild, member, name))
            if not changed.rowcount:
                raise StateConflict('membership already recorded; check guilds, do not rejoin')

    def load(self, pair, *, reading=False):
        path = keys('YONDER_READ_KEYS').get(pair) if reading else None
        expected = None
        if path is None and self.grants is not None:
            path = self.grants.get(pair)
            if path is None:
                raise WrongOrigin
        if path is not None:
            paths = MemberPaths.select(None, path)
        elif self.root is not None:
            with self.database() as db:
                row = db.execute('SELECT name,member FROM stays WHERE node=? AND guild=?', pair).fetchone()
            if not row or not valid_id(row[1]):
                raise WrongOrigin
            name, expected = row
            paths = self.paths(name)
        else:
            return None
        member = paths.load()
        if not member or not ('origin' in member.connection or 'port' in member.connection):
            raise WrongOrigin
        return paths, member, expected
