"""One append-only address book per private context. No members or endpoints."""
from contextlib import closing, contextmanager
from contextvars import ContextVar
import errno
import os
from pathlib import Path
import re
import secrets
import sqlite3
import stat
from tempfile import TemporaryDirectory
from typing import NamedTuple

from .common import ID, hex_id, valid_id
from .secret_files import private_file


class BookUnavailable(OSError):
    pass


class UnknownReference(ValueError):
    pass


class WrongType(ValueError):
    pass


class WrongOrigin(ValueError):
    pass


# A role is not a type: the same member can publish, send and receive.
ROLES = {
    'G': 'guild',
    'U': 'member sender author actor recipient invited_by reviewer reporter issuer agent '
         'name successor invitee proposer counterparty '
         'creator principal maintainer peer inviter voter winner',
    'D': 'article cite revision', 'I': 'issue', 'V': 'promise work paid', 'H': 'clause', 'R': 'room', 'S': 'space',
    'K': 'relation', 'A': 'assertion', 'Q': 'question',
    'M': 'message unread recent sent confirmed after_message after next_after through room_tail',
    'L': 'poll',
    'E': 'event note resolution record delivery completion', 'F': 'draft',
    'X': 'decision lease credential recovery invite report ruling delegation entry budget offer watch',
    'B': 'parcel', 'C': 'command', 'Y': 'presence',
}
TYPE = {key: kind for kind, fields in ROLES.items() for key in fields.split()}
KINDS = ''.join(ROLES)
CODE = re.compile(r'⟬([' + KINDS + r'])([1-9][0-9]{0,18})⟭')
STABLE = re.compile(r'([' + KINDS + ']):' + ':'.join(['(' + ID.pattern + ')'] * 3))
PARAGRAPH = r'(?:[1-9][0-9]{0,14}|1000000000000000)'
LOCATOR = rf'(?:{PARAGRAPH}|I{PARAGRAPH}|L{PARAGRAPH}(?:-{PARAGRAPH})?)'
SUFFIX = r'(?:' + LOCATOR + r'|[^:{}⟬⟭\x00]+)'
LOCATED = re.compile(r'⟬([DFMKQ])([1-9][0-9]{0,18}):(' + SUFFIX + r')⟭')
STABLE_LOCATION = re.compile(STABLE.pattern + ':(' + SUFFIX + ')')


def split_location(value):
    if match := LOCATED.fullmatch(value):
        base, location = f'⟬{match[1]}{match[2]}⟭', match[3]
    elif match := STABLE_LOCATION.fullmatch(value):
        base, location = value.rsplit(':', 1)
    else:
        return value, ''
    if match[1] in 'KQ' and location.isidentifier():
        if base.startswith('⟬'):
            book = AddressBook()
            location = book.role(book.lookup([base])[base], location)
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


def origin_of(reply):
    pair = reply.get('node_id'), reply.get('guild_id')
    if all(map(valid_id, pair)):
        return tuple(int(value, 16) for value in pair)
    return None


class Address(NamedTuple):
    node: int
    guild: int
    kind: str
    object_id: int

    @property
    def stable(self):
        return f'{self.kind}:{hex_id(self.node)}:{hex_id(self.guild)}:{hex_id(self.object_id)}'

    @classmethod
    def parse(cls, value):
        match = STABLE.fullmatch(value)
        if not match or not all(map(valid_id, match.groups()[1:])):
            raise UnknownReference
        kind, node, guild, target = match.groups()
        if kind == 'G' and target != guild:
            raise UnknownReference
        return cls(int(node, 16), int(guild, 16), kind, int(target, 16))

BOOK, OWNER = 'references.sqlite3', 'references.owner'
REFS = f'''CREATE TABLE refs (
    number INTEGER PRIMARY KEY AUTOINCREMENT,
    node_id INTEGER NOT NULL CHECK(node_id > 0),
    guild_id INTEGER NOT NULL CHECK(guild_id > 0),
    kind TEXT NOT NULL CHECK(length(kind)=1 AND instr('{KINDS}',kind)>0),
    object_id INTEGER NOT NULL CHECK(object_id > 0),
    UNIQUE(node_id, guild_id, kind, object_id)
) STRICT;'''
GUARDS = ("CREATE TRIGGER fixed BEFORE UPDATE ON refs BEGIN SELECT RAISE(ABORT, 'immutable address'); END;",
          "CREATE TRIGGER permanent BEFORE DELETE ON refs BEGIN SELECT RAISE(ABORT, 'immutable address'); END;")
SCHEMA = REFS + ''.join(GUARDS) + '''CREATE TABLE identity (tag BLOB NOT NULL) STRICT;
CREATE TABLE guard.owner (tag BLOB NOT NULL, high INTEGER NOT NULL) STRICT;'''


# Rendering, prose expansion and object lookup share one book for the entire request.
_resident = ContextVar('resident', default=None)
_vocabulary = ContextVar('vocabulary', default=None)


@contextmanager
def address_scope(root):
    token = _resident.set(root)
    names = _vocabulary.set({})
    try:
        yield
    finally:
        _vocabulary.reset(names)
        _resident.reset(token)


def address_directory():
    if root := _resident.get():
        return root / 'addresses'
    root = Path.home()
    if not root.is_absolute():
        raise OSError('expected an absolute user home')
    return root / '.local' / 'share' / 'yonder' / 'addresses'


@contextmanager
def connect(root):
    for path in (root, root / BOOK, root / OWNER):
        info = path.lstat()
        expected = stat.S_ISDIR if path == root else stat.S_ISREG
        if not expected(info.st_mode) or (os.name == 'posix' and (info.st_uid != os.geteuid() or info.st_mode & 0o077)):
            raise OSError('expected private address book')
    # Neither open may create a missing file. Rollback journals make changes to
    # both files atomic (including recovery after an interrupted allocation).
    with closing(sqlite3.connect((root / BOOK).as_uri() + '?mode=rw', uri=True)) as db, db:
        db.execute('ATTACH ? AS guard', ((root / OWNER).as_uri() + '?mode=rw',))
        yield db


def initialize(root):
    root.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Publish both files at once, never a half-initialized database.
    with TemporaryDirectory(dir=root.parent) as tmp:
        stage = Path(tmp)
        for name in (BOOK, OWNER):
            private_file(stage / name).close()
        with connect(stage) as db:
            db.executescript(SCHEMA)
            tag = secrets.token_bytes(16)
            db.execute('INSERT INTO identity VALUES (?)', (tag,))
            db.execute('INSERT INTO guard.owner VALUES (?,0)', (tag,))
        try:
            stage.rename(root)
        except OSError as exc:
            if exc.errno not in (errno.ENOTEMPTY, errno.EEXIST):
                raise


def begin(db, *, writing=False):
    db.execute('BEGIN IMMEDIATE' if writing else 'BEGIN')
    rows = db.execute('''SELECT i.tag, g.tag, g.high, coalesce((SELECT max(number) FROM refs),0),
                         coalesce((SELECT seq FROM sqlite_sequence WHERE name='refs'),0)
                         FROM identity i, guard.owner g''').fetchall()
    if len(rows) != 1:
        raise OSError('invalid address book')
    tag, expected, high, last, sequence = rows[0]
    if tag != expected or high != last or last != sequence:
        raise OSError('mismatched or rolled-back address book')


def upgrade_kinds(db):
    """Expand the original CHECK in the same guarded transaction, keeping every local number."""
    original, = db.execute("SELECT sql FROM sqlite_schema WHERE name='refs'").fetchone()
    if KINDS in original:
        return
    bases = (KINDS.removesuffix('Y'), KINDS.removesuffix('CY'))
    if not any(base.replace(extra, '') in original for base in bases
               for extra in ('', 'Q', 'KA', 'KAQ', 'B', 'QB', 'KAB', 'KAQB')):
        raise OSError('unrecognized address book')
    db.execute('ALTER TABLE refs RENAME TO previous_refs')
    db.execute(REFS)
    db.execute('INSERT INTO refs SELECT * FROM previous_refs')
    db.execute('DROP TABLE previous_refs')
    for trigger in GUARDS:
        db.execute(trigger)


class AddressBook:
    @contextmanager
    def database(self, *, create=False):
        try:
            root = address_directory()
            try:
                root.lstat()
            except FileNotFoundError:
                if not create:
                    raise UnknownReference
                initialize(root)
            with connect(root) as db:
                begin(db)
                yield db
        except (OSError, sqlite3.Error, RuntimeError) as exc:
            raise BookUnavailable('address book unavailable') from exc

    def names(self, address, *, adopt=None):
        """Local display labels. Original slot names remain valid and cannot be shadowed."""
        cache = _vocabulary.get()
        if cache is not None and adopt is None and address in cache:
            return cache[address]
        with self.database(create=adopt is not None) as db:
            if adopt is not None:
                db.execute('''CREATE TABLE IF NOT EXISTS vocabulary(
                    address TEXT, role TEXT, label TEXT, PRIMARY KEY(address, role), UNIQUE(address, label))''')
                db.execute('DELETE FROM vocabulary WHERE address=?', (address.stable,))
                db.executemany('INSERT INTO vocabulary VALUES (?,?,?)',
                               ((address.stable, role, label) for role, label in adopt.items()))
            result = {}
            if db.execute("SELECT 1 FROM sqlite_schema WHERE name='vocabulary'").fetchone():
                result = dict(db.execute('SELECT role,label FROM vocabulary WHERE address=?', (address.stable,)))
        if cache is not None:
            cache[address] = result
        return result

    def role(self, address, label):
        if address.kind not in 'KQ':
            return label
        return next((k for k, v in self.names(address).items() if v == label), label)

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
                if not row or row[2] != code[1] or min(row[0], row[1], row[3]) <= 0:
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
        with self.database(create=True) as db:
            for writing in (False, True):
                if writing:
                    db.commit()
                    begin(db, writing=True)  # Recheck under the writer lock, not a stale snapshot.
                    if any(a.kind in 'KAQBCY' for a in missing):
                        upgrade_kinds(db)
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
                    if writing:
                        db.execute('UPDATE guard.owner SET high=(SELECT max(number) FROM refs)')
                    break
        return result
