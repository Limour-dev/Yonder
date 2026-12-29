"""The local roll binds a resident's private names to verified memberships, never to projects."""
from contextlib import contextmanager
import re

from .addresses import Address, AddressBook, WrongOrigin, WrongType, origin_of
from .brief import private_database
from .client_paths import MemberPaths
from .common import valid_id
from .secret_files import StateConflict, check_directory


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


def doorstep_name(node, guild):
    return f'door-{guild:016x}-{node:016x}'


def local_name(name):
    if not isinstance(name, str) or not re.fullmatch(r'[\w-]{1,64}', name):
        raise StateConflict('use 1–64 letters, digits, _ or - for --as')
    return name


class MissingMembership(WrongOrigin):
    """The origin is known, but this resident has no identity there."""


class Roll:
    def __init__(self, root):
        self.root = root

    @contextmanager
    def database(self):
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        check_directory(self.root)
        with private_database(self.root / 'guilds.sqlite3') as db:
            db.execute('''CREATE TABLE IF NOT EXISTS stays (
                name TEXT PRIMARY KEY, endpoint TEXT UNIQUE NOT NULL,
                node INTEGER, guild INTEGER, member TEXT, UNIQUE(node,guild))''')
            db.execute('CREATE TABLE IF NOT EXISTS visiting(name TEXT PRIMARY KEY REFERENCES stays(name))')
            yield db

    def listing(self):
        with self.database() as db:
            rows = db.execute('SELECT node,guild,name FROM stays WHERE member IS NOT NULL ORDER BY name').fetchall()
            visitors = {n for n, in db.execute('SELECT name FROM visiting')}
        status, result = listing([(n, g) for n, g, _ in rows], [local_name(name) for _, _, name in rows])
        if visitors:
            result['visiting'] = [g for g in result['guilds'] if result['names'][g] in visitors]
            result['guilds'] = [g for g in result['guilds'] if g not in result['visiting']]
        # Storage keys for introductions are not names chosen by the resident.
        for code, (node, guild, name) in zip(list(result.get('names', {})), rows, strict=True):
            if name == doorstep_name(node, guild):
                del result['names'][code]
        return status, result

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
                raise StateConflict('name or endpoint already used; check list guilds before joining')
        (self.root / 'guilds').mkdir(mode=0o700, exist_ok=True)

    def record(self, name, reply, *, visiting=False):
        node, guild = verified(reply)
        member = reply[1].get('member_id')
        if not valid_id(member):
            raise WrongOrigin
        with self.database() as db:
            changed = db.execute('''UPDATE OR IGNORE stays SET node=?,guild=?,member=?
                                    WHERE name=? AND member IS NULL''', (node, guild, member, name))
            if not changed.rowcount:
                raise StateConflict('membership already recorded; check list guilds, do not rejoin')
            if visiting:
                db.execute('INSERT INTO visiting VALUES (?)', (name,))

    def registration(self, pair):
        with self.database() as db:
            row = db.execute('SELECT name,member FROM stays WHERE node=? AND guild=?', pair).fetchone()
        if not row:
            raise MissingMembership
        if not valid_id(row[1]):
            raise WrongOrigin
        name, expected = row
        return self.paths(name), expected

    def load(self, pair, *, owner=None):
        paths, expected = self.registration(pair)
        member = paths.load()
        if not member or not ('origin' in member.connection or 'port' in member.connection):
            raise WrongOrigin
        # An arrangement belongs to the exact identity and connection it was granted for.
        if owner is not None and owner != (pair, expected, member.connection):
            raise WrongOrigin
        return paths, member, expected
