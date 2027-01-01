"""Temporary, bidirectional names for complete addresses in one private context."""
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
import os
from pathlib import Path
import re
import secrets
from types import MappingProxyType
from typing import NamedTuple

from .cache import private_database
from .common import ID, hex_id, valid_id


class UnknownReference(ValueError):
    pass


class WrongType(ValueError):
    pass


class WrongOrigin(ValueError):
    pass


# Only known roles name objects. Never turn an unfamiliar *_member_id into a person.
ROLES = {
    'G': 'guild_id context_guild_id',
    'U': 'owner_id member_id member_ids audience_ids sender sender_id author author_id actor actor_u recipient recipient_id invited_by '
         'reviewer_id reviewer_ids issuer counterparty_id creator_id peer_id source_author_id on_sender_id unless_sender_id '
         'context_member_id holder_id',
    'D': 'article_id source_article_id on_article_id first_revision_id revision_id',
    'V': 'promise_id promise_ids subject_promise_id work_id paid_ids',
    'R': 'inlet_id audience_id room_id room_ids dm_room_id context_room_id sheet_room_ids',
    'S': 'space_id space_ids via_space_id from_space_id outside_space_id', 'Q': 'question_id',
    'M': 'message_id message_ids replies_to after after_id after_message_id first_message_id last_unread_id '
         'next_after_id through_id resolve_through_id room_tail_id notification_message_id',
    'E': 'event_id event_ids arrangement_id use_id round_id closing_event_id seed_event_id resolution_id delivery_id completion_id release_id grant_id',
    'F': 'draft_id draft_ids cited_draft_id common_draft_id compare_draft_id compare_path_draft_ids '
         'parent_draft_id path_draft_ids source_draft_id',
    'X': 'credential_id revoked_credential_id recovery_id invite invite_id watch_id',
    'O': 'object_id object_ids source_id resource_id from_object_id via_object_id attached_to content_id destination_id key_id unlocks_id',
    'B': 'parcel_id', 'C': 'command_id', 'Y': 'presence_id',
}
TYPE = {key: kind for kind, fields in ROLES.items() for key in fields.split()}
ORIGINAL_KINDS = 'MFDVE'  # Whole authored originals accepted by --original, subject to guild checks.
KINDS = ''.join(ROLES) + 'Z'  # No API field identifies a mark by object_id alone.
TAGS = KINDS + 'z'  # Object marks occupy a disjoint wire namespace, but display and behave as Z.
CODE = re.compile(r'⟬([' + KINDS + r'])([1-9][0-9]{0,18})⟭')
STABLE = re.compile(r'([' + TAGS + ']):' + ':'.join(['(' + ID.pattern + ')'] * 3))
PARAGRAPH = r'(?:[1-9][0-9]{0,14}|1000000000000000)'
LOCATOR = rf'(?:{PARAGRAPH}|I{PARAGRAPH}|L{PARAGRAPH}(?:-{PARAGRAPH})?)'
SUFFIX = r'(?:' + LOCATOR + r'|[^:{}⟬⟭\x00]+)'
LOCATED = re.compile(r'⟬([DFMQUZV])([1-9][0-9]{0,18}):(' + SUFFIX + r')⟭')
STABLE_LOCATION = re.compile(STABLE.pattern + ':(' + SUFFIX + ')')


def parse_location(value):
    """Check the spelling without consulting the current resident's address book."""
    if match := LOCATED.fullmatch(value):
        base, location = f'⟬{match[1]}{match[2]}⟭', match[3]
    elif match := STABLE_LOCATION.fullmatch(value):
        base, location = value.rsplit(':', 1)
    else:
        return value, ''
    if match[1] == 'Q' and location.isidentifier():
        return base, ':' + location
    if match[1] in 'DMFUZzV' and re.fullmatch(r'@[0-7][0-9a-f]{15}\.[0-7][0-9a-f]{15}', location):
        return base, ':' + location
    if not re.fullmatch(LOCATOR, location):
        raise UnknownReference
    if match[1] not in ('DFM' if location.isdigit() else 'M'):
        raise UnknownReference
    if '-' in location:
        first, last = location[1:].split('-')
        if int(first) > int(last):
            raise UnknownReference
    return base, ':' + location


class Vocabulary:
    """Two directions for a single Q. Original roles always name themselves."""
    def __init__(self, labels):
        self.labels = MappingProxyType(labels)
        self.roles = MappingProxyType({label: role for role, label in labels.items()})

    def label(self, role):
        return self.labels.get(role, role)

    def role(self, label):
        return self.roles.get(label, label)


def origin_of(reply):
    pair = reply.get('node_id'), reply.get('guild_id')
    if all(map(valid_id, pair)):
        return tuple(int(value, 16) for value in pair)
    return None


class Address(NamedTuple):
    node: int
    guild: int
    tag: str
    object_id: int

    @property
    def kind(self):
        return self.tag.upper()

    @property
    def subject(self):
        """A birth mark names an O, not evidence that it exists or can be moved."""
        return self._replace(tag='O') if self.tag == 'z' else self

    @property
    def citation(self):
        """The address a reference carries, never a transfer of custody."""
        return self._replace(tag='z') if self.tag == 'O' else self

    @classmethod
    def mark(cls):
        # All three words form a single opaque name, not a routing destination.
        a, b, c = (1 + secrets.randbelow(2**63 - 1) for _ in range(3))
        return cls(a, b, 'Z', c)

    @property
    def origin(self):
        return None if self.kind == 'Z' else self[:2]

    @property
    def stable(self):
        return f'{self.tag}:{hex_id(self.node)}:{hex_id(self.guild)}:{hex_id(self.object_id)}'

    def frame(self, suffix=''):
        return '\0{' + self.stable + suffix + '}'

    @classmethod
    def parse(cls, value):
        match = STABLE.fullmatch(value)
        if not match or not all(map(valid_id, match.groups()[1:])):
            raise UnknownReference
        kind, node, guild, target = match.groups()
        if kind == 'G' and target != guild:
            raise UnknownReference
        return cls(int(node, 16), int(guild, 16), kind, int(target, 16))


def record_kind(record, field):
    if field in ('source', 'destination') and record.get(field + '_kind') in ('U', 'O', 'V'):
        return record[field + '_kind']
    if field == 'revision_id' and 'restricted' in record:
        return 'E'
    if field in ('authority_id', 'actor_id'):
        return 'U'
    if field == 'name':
        # A default name repeats the speaker's own ID. A nickname, column
        # or blank that happens to look like someone else's ID is still text.
        return 'U' if record[field] in (record.get('sender'), record.get('member_id')) else None
    return TYPE.get(field)


def address_in(origin, record, field, value=None):
    if value is None:
        value = record.get(field)
    if valid_id(value) and (kind := record_kind(record, field)):
        return Address(*origin, kind, int(value, 16))
    return None


def located(ref, location):
    """Only a short code wears its location inside the brackets."""
    if not location:
        return ref
    if CODE.fullmatch(ref):
        return f'{ref[:-1]}:{location}⟭'
    return f'{ref}:{location}'


BOOK = 'references.sqlite3'
REFS = f'''CREATE TABLE IF NOT EXISTS refs (
    number INTEGER PRIMARY KEY,
    node_id INTEGER NOT NULL CHECK(node_id > 0),
    guild_id INTEGER NOT NULL CHECK(guild_id > 0),
    kind TEXT NOT NULL CHECK(length(kind)=1 AND instr('{TAGS}',kind)>0),
    object_id INTEGER NOT NULL CHECK(object_id > 0),
    UNIQUE(node_id, guild_id, kind, object_id)
) STRICT;'''


# Rendering, prose expansion and object lookup share one book for the entire request.
_resident = ContextVar('resident', default=None)
_vocabulary = ContextVar('vocabulary', default=None)


@contextmanager
def address_scope(root):
    with ExitStack() as stack:
        token = _resident.set((root, stack))
        names = _vocabulary.set({})
        try:
            yield
        finally:
            _vocabulary.reset(names)
            _resident.reset(token)


def address_directory():
    if (scope := _resident.get()) and scope[0]:
        return scope[0] / 'cache'
    root = Path.home()
    if not root.is_absolute():
        raise OSError('expected an absolute user home')
    return root / '.local' / 'share' / 'yonder' / 'cache'


class AddressBook:
    @contextmanager
    def database(self):
        path = address_directory() / BOOK
        with private_database(path) as db:
            # A request can look up arguments and prose at different times.
            # Pin the open file, not any numbering across requests.
            if scope := _resident.get():
                stack = scope[1]
                if not hasattr(stack, 'book'):
                    stack.book = stack.enter_context(path.open('rb'))
                if not os.path.samestat(os.fstat(stack.book.fileno()), path.lstat()):
                    raise UnknownReference
            db.execute(REFS)
            db.execute('BEGIN')
            yield db

    def names(self, address, *, adopt=None):
        """Local display labels. Original slot names remain valid and cannot be shadowed."""
        cache = _vocabulary.get()
        if cache is not None and adopt is None and address in cache:
            return cache[address]
        with self.database() as db:
            if adopt is not None:
                db.execute('''CREATE TABLE IF NOT EXISTS vocabulary(
                    address TEXT, role TEXT, label TEXT, PRIMARY KEY(address, role), UNIQUE(address, label))''')
                db.execute('DELETE FROM vocabulary WHERE address=?', (address.stable,))
                db.executemany('INSERT INTO vocabulary VALUES (?,?,?)',
                               ((address.stable, role, label) for role, label in adopt.items()))
            result = {}
            if db.execute("SELECT 1 FROM sqlite_schema WHERE name='vocabulary'").fetchone():
                result = dict(db.execute('SELECT role,label FROM vocabulary WHERE address=?', (address.stable,)))
        vocabulary = Vocabulary(result)
        if cache is not None:
            cache[address] = vocabulary
        return vocabulary

    def resolve_many(self, locations, *, local_only=False):
        """Only a short code uses this home's vocabulary. Stable roles travel as written."""
        codes = {base for base, _ in locations if local_only or base.startswith('⟬')}
        addresses = self.lookup(codes)
        resolved = []
        for base, suffix in locations:
            if base not in addresses:
                resolved.append((Address.parse(base), suffix))
                continue
            address = addresses[base]
            if suffix and address.kind == 'Q':
                suffix = ':' + self.names(address).role(suffix[1:])
            resolved.append((address, suffix))
        return resolved

    def resolve(self, ref):
        return self.resolve_many([parse_location(ref)])[0]

    def display_suffix(self, address, suffix):
        if suffix and address.kind == 'Q':
            return ':' + self.names(address).label(suffix[1:])
        return suffix

    def lookup(self, codes):
        numbers = {}
        for code in codes:
            match = CODE.fullmatch(code)
            if not match or (number := int(match[2])) >= 2**63:
                raise UnknownReference
            numbers[code] = number
        if not numbers:
            return {}
        result = {}
        with self.database() as db:
            for code, number in numbers.items():
                row = db.execute('SELECT node_id,guild_id,kind,object_id FROM refs WHERE number=?', (number,)).fetchone()
                if not row or row[2].upper() != code[1] or min(row[0], row[1], row[3]) <= 0:
                    raise UnknownReference
                if row[2] == 'G' and row[1] != row[3]:
                    raise UnknownReference
                result[code] = Address(*row)
        return result

    def intern(self, addresses):
        missing = dict.fromkeys(addresses)
        result = {}
        if not missing:
            return result
        with self.database() as db:
            for writing in (False, True):
                if writing:
                    db.commit()
                    db.execute('BEGIN IMMEDIATE')  # Recheck under the writer lock.
                    if any(a.tag not in TAGS or len(a.tag) != 1 for a in missing):
                        raise WrongType
                for address in list(missing):
                    if address.kind == 'G' and address.guild != address.object_id:
                        raise UnknownReference
                    row = db.execute('''SELECT number FROM refs WHERE node_id=? AND guild_id=?
                                        AND kind=? AND object_id=?''', address).fetchone()
                    if row:
                        number, = row
                    elif writing:
                        number = db.execute('INSERT INTO refs VALUES (NULL,?,?,?,?)', address).lastrowid
                    else:
                        continue
                    result[address] = f'⟬{address.kind}{number}⟭'
                    del missing[address]
                if not missing:
                    break
        return result
