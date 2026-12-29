"""A visit binds one credential to its own endpoint. An address is never a credential."""
from dataclasses import dataclass
from functools import cached_property

from . import cli_forms, client_rpc, desk, guilds, letters, memory_client, relay_client, turns, wait_client
from .addresses import WrongOrigin, origin_of
from .client_paths import MemberPaths, private_scope
from .common import COMMAND_WRITES
from .identity import Member
from .marks import Marks


@dataclass(frozen=True)
class Visit:
    paths: MemberPaths
    member: Member | None
    expected: tuple[int, int] | None = None
    owner: str | None = None
    roll: guilds.Roll | None = None
    port: int | None = None
    url: str | None = None
    foreground: bool = True

    @cached_property
    def marks(self):
        # An arrangement acts on earlier consent, never on behalf of a present turn.
        return Marks(self.paths.home, self.scope, turns.current if self.foreground else None)

    @classmethod
    def registered(cls, roll, pair, *, pin=None):
        # A mapped identity carries its own endpoint and pin, never CLI overrides.
        paths, member, owner = roll.load(pair, owner=pin)
        return cls(paths, member, pair, owner, roll, foreground=pin is None)

    @cached_property
    def resolution(self):
        return client_rpc.connection(self.paths, self.member.connection if self.member else {}, self.port, self.url)

    @property
    def connection(self):
        status, route = self.resolution
        if status != 200:
            raise WrongOrigin
        return route

    @cached_property
    def scope(self):
        return private_scope(self.member, self.connection[3]) if self.member else None

    @cached_property
    def membership(self):
        return client_rpc.send(*self.connection[:3], self.member, 'me', {}, '')

    def current_origin(self):
        # Neither a matching URL nor a valid key proves we reached the right guild.
        pair = guilds.verified(self.membership, self.owner)
        if self.expected and self.expected != pair:
            raise WrongOrigin
        return pair

    def reader(self, *, local=False):
        # Exploring a locally held definition needs neither a connection nor a cursor.
        scope = None if local else self.scope
        return cli_forms.Reader(self.paths.home, scope, self.member, self.send, self.expected or self.current_origin())

    def foreign_reader(self, address):
        if not self.roll:
            return None
        try:
            other = Visit.registered(self.roll, address[:2])
        except guilds.MissingMembership:
            return None  # Permanent addresses can travel without membership.
        other.current_origin()
        return other.reader()

    def mail_context(self, action, result):
        """These bookmarks and notifications belong to this identity, not to the guild."""
        if action == 'wake':
            rooms = desk.bookmarks(self.paths.home, self.scope)
            if rooms is None:
                result['sheet_error'] = True
            elif rooms:
                result['sheet_room_ids'] = rooms
        if action in ('wake', 'dm'):
            result.update(wait_client.available(self.paths.home, self.scope))
        if action == 'inbox':
            wait_client.describe(self.paths.home, self.scope, result['items'])

    def send(self, identity, action, data, key, **options):
        # Only unaddressed credential operations (join, rotation, recovery) may
        # supply a different signer. A local form waits until here to verify.
        if self.expected:
            if identity is not self.member or not identity:
                raise WrongOrigin
            self.current_origin()
        if action == 'parcel':
            return relay_client.parcels(identity, self.connection[:3], self.current_origin(), data | dict(operation='inspect'))
        if (action in COMMAND_WRITES or action == 'say') and action != 'register-question':
            if refs := letters.attachments(data, options.get('source')):
                data = letters.attach(action, data, refs, self.reader(), self.foreign_reader)
        status, result = client_rpc.send(*self.connection[:3], identity, action, data, key, **options)
        if status == 200 and self.expected and origin_of(result) != self.expected:
            raise WrongOrigin
        if status == 200 and action == 'message' and result.get('memory_id'):
            return memory_client.open_letter(self.paths.home, result, data.get('paragraph'))
        return status, result


class Visits:
    """Only this invocation may reuse a membership, once per destination."""
    def __init__(self, roll, paths, port, url):
        self.roll, self.paths = roll, paths
        self.port, self.url = port, url
        self._visits = {}

    @cached_property
    def single(self):
        return self.paths.load()

    def destination(self, chosen, required, pin):
        # An attachment can constrain an explicit key, never choose from the roll.
        if (self.roll.root and not chosen) or (chosen and chosen != required):
            raise WrongOrigin
        if pin is not None:
            if not self.roll.root:
                raise WrongOrigin
            return Visit.registered(self.roll, chosen, pin=pin)
        return self.at(required)

    def at(self, pair):
        if pair not in self._visits:
            if self.roll.root:
                if not pair:
                    raise WrongOrigin
                visit = Visit.registered(self.roll, pair)
            else:
                if pair and not self.single:
                    raise WrongOrigin
                visit = Visit(self.paths, self.single, pair, port=self.port, url=self.url)
            self._visits[pair] = visit
        return self._visits[pair]
