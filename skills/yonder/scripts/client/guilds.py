"""Discover guilds from the resident's portable identities."""
from functools import cached_property
import re

from .addresses import Address, AddressBook, WrongOrigin, WrongType, origin_of
from . import cli_credentials
from .cache import directory_lock, private_database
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
        if root:
            root.mkdir(mode=0o700, parents=True, exist_ok=True)
            check_directory(root)

    def invitations(self):
        return private_database(self.root / 'cache/invitations.sqlite3')

    @property
    def folder(self):
        folder = self.root / 'guilds'
        check_directory(folder)
        return folder

    @cached_property
    def identities(self):
        folder = self.folder
        if not folder.exists():
            return {}
        result = {}
        for entry in sorted(folder.iterdir()):
            paths = self.paths(entry.name)
            if member := paths.load():
                result[entry.name] = member
        return result

    @property
    def memberships(self):
        result = {}
        for name, member in self.identities.items():
            if (identity := member.membership) is None:
                continue  # A credential may exist before a successful join.
            if not isinstance(identity, dict) or type(identity.get('visitor')) is not bool:
                raise WrongOrigin
            pair = verified((200, identity))
            if pair in result or not valid_id(identity.get('member_id')):
                raise WrongOrigin
            result[pair] = name, identity['member_id'], identity['visitor']
        return result

    def listing(self, visit=None):
        # A portable key with only a connection (or a lost join reply): ask
        # the guild, never spend an invitation or generate another identity.
        for name, member in self.identities.items():
            if visit and member.membership is None and member.connection:
                reply = visit(self.paths(name), member).membership
                if reply[0] == 200:
                    self.record(name, member, reply)
                elif reply[0] != 401:
                    return reply
        rows = [(*pair, name) for pair, (name, _, _) in self.memberships.items()]
        visitors = {name for name, _, visitor in self.memberships.values() if visitor}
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
        return MemberPaths.select(None, self.folder / local_name(name) / 'member.key')

    def register(self, name, settings, lock):
        self.folder.mkdir(mode=0o700, exist_ok=True)
        paths = self.paths(name)
        with directory_lock(self.folder, exclusive=True):
            self.__dict__.pop('identities', None)
            for alias, member in self.identities.items():
                config = member.connection
                if alias == name or (config.get('port'), config.get('origin')) == (settings.get('port'), settings.get('origin')):
                    raise StateConflict('name or endpoint already used; check list guilds before joining')
            member = cli_credentials.register(paths, None, settings, lock)
            self.__dict__.pop('identities', None)
            return member

    def record(self, name, signer, reply):
        pair = verified(reply)
        item = reply[1]
        if not valid_id(item.get('member_id')):
            raise WrongOrigin
        with directory_lock(self.folder, exclusive=True):
            self.__dict__.pop('identities', None)
            member = self.identities[name]
            if member.handle != signer.handle or member.connection != signer.connection:
                raise WrongOrigin
            known = self.memberships.get(pair)
            if known and known[:2] != (name, item['member_id']):
                raise WrongOrigin
            identity = {k: item[k] for k in ('node_id', 'guild_id', 'member_id')}
            identity['visitor'] = bool(item.get('visitor'))
            prior = member.membership
            if prior and not known:
                raise WrongOrigin
            if prior != identity:
                member.extensions['connection']['membership'] = identity
                cli_credentials.update_file(member, self.paths(name).key)

    def registration(self, pair):
        if not (row := self.memberships.get(pair)):
            raise MissingMembership
        return self.paths(row[0]), row[1]

    def load(self, pair, *, owner=None):
        paths, expected = self.registration(pair)
        member = self.identities[paths.home.name]
        if not member or not ('origin' in member.connection or 'port' in member.connection):
            raise WrongOrigin
        # An arrangement belongs to the exact identity and connection it was granted for.
        if owner is not None and owner != (pair, expected, member.connection):
            raise WrongOrigin
        return paths, member, expected
