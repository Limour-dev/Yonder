"""Translate structured identities and prose only at the presentation boundary."""
from contextlib import closing, contextmanager
import hashlib
import os
import sqlite3
import stat

from . import text_refs
from .addresses import (Address, AddressBook, BookUnavailable, SITE_REF, STABLE, TYPE, UnknownReference,
                        WrongOrigin, WrongType, origin_of)
from .cli_output import summary
from .common import ID_ROLES, hex_id, valid_id
from .secret_files import private_file


WARNING = 'address book unavailable; using full IDs'


def kind_of(key, action=None):
    if key == 'revision_id' and action in ('issues', 'issue', 'edit-issue', 'lobby', 'clauses', 'clause',
                                           'edit-clause', 'delete-clause', 'fill-clause'):
        return 'E'
    if key in ('clause_revision_id', 'derived_from'):
        return 'E'
    if key == 'confirmed_by':
        return 'U'
    if key == 'reply_to_id':
        return 'P' if action in ('discussion', 'reply-discussion', 'discussion-post', 'search-discussions',
                                 'discussion-links', 'discussion-unread') else 'M'
    field = key.removesuffix('_ids').removesuffix('_id')
    return TYPE.get(field, TYPE.get(field.rsplit('_', 1)[-1]))


def id_field(key):
    return key.endswith(('_id', '_ids')) or key in ID_ROLES or key in ('confirmed_by', 'derived_from')


def reference(value):
    if not value.startswith('⟬'):
        raise ValueError('expected a local reference such as ⟬D5⟭')
    return value


def resolve(codes):
    addresses = AddressBook().lookup(codes)
    return {'ids': [hex_id(addresses[c].object_id) for c in codes], 'refs': [addresses[c].stable for c in codes]}


class Target:
    """Collect one operation's origin constraints before selecting a credential."""
    def __init__(self):
        self.origin = self.site = None

    def expand(self, data, action=None):
        fields = [(k, v) for k, v in data.items() if id_field(k)]
        codes = {v for _, arg in fields for v in (arg if isinstance(arg, list) else [arg])
                 if isinstance(v, str) and v.startswith('⟬')}
        resolved = AddressBook().lookup(codes)

        def expand(key, value):
            if not isinstance(value, str) or not (value.startswith('⟬') or ':' in value):
                return value
            if match := SITE_REF.fullmatch(value):
                kind, site, target = match.groups()
                if not valid_id(target) or self.site not in (None, site):
                    raise UnknownReference
                self.site = site
            else:
                address = resolved[value] if value.startswith('⟬') else Address.parse(value)
                if self.origin not in (None, address[:2]):
                    raise WrongOrigin
                self.origin = address[:2]
                kind, target = address.kind, hex_id(address.object_id)
            if key != 'object_id' and kind_of(key, action) != kind:
                raise WrongType
            return target

        for key, arg in fields:
            data[key] = [expand(key, v) for v in arg] if isinstance(arg, list) else expand(key, arg)

    def check(self, endpoint, current):
        if self.site and self.site != hashlib.sha256(endpoint.encode()).hexdigest()[:16]:
            raise UnknownReference
        if self.origin and self.origin != current():
            raise WrongOrigin


def continuation(action, result):
    return result.get('next_before')


@contextmanager
def private_database(path):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        with private_file(path):
            pass
    except FileExistsError:
        mode = path.lstat().st_mode
        if not stat.S_ISREG(mode) or (os.name == 'posix' and mode & 0o077):
            raise OSError('expected private cache')
    try:
        with closing(sqlite3.connect(path)) as db, db:
            yield db
    except sqlite3.Error as exc:
        raise OSError('private cache unavailable') from exc


class References:
    def __init__(self, origin):
        self.origin = origin

    def render(self, action, result, page=None, *, business=False):
        if action in ('search-discussions', 'discussion-links'):
            for item in result['items']:
                item['is_opening'] = item['post_id'] == item['discussion_id']
        result = summary(action, result, business=business)
        if page:
            page(continuation(action, result))
        return self.shorten(result, action)

    def unread_detail(self, result):
        room, items = result['room'], result['items']
        codes = self.shorten({'room_id': room['room_id'], 'message_ids': [i['message_id'] for i in items]})
        if 'warning' in codes:
            return result | {'warning': WARNING}
        return result | {'room': room | {'room_code': codes['room_id']},
                         'items': [item | {'message_code': code} for item, code in
                                   zip(items, codes['message_ids'], strict=True)]}

    def shorten(self, result, action=None):
        # Work on a copy. Publish aliases only after the entire transaction commits.
        if not self.origin:
            return result
        slots = []
        prose, frames = [], {}

        def visit(key, value, parent, index):
            if isinstance(value, dict):
                obj = {}
                for k, v in value.items():
                    obj[k] = visit(k, v, obj, k)
                return obj
            if isinstance(value, list):
                seq = []
                for i, v in enumerate(value):
                    seq.append(visit(key, v, seq, i))
                return seq
            if valid_id(value) and (id_field(key) or key in ('name', 'publisher_name', 'worker_name')):
                if kind := kind_of(key, action):
                    slots.append((parent, index, Address(*self.origin, kind, int(value, 16))))
            if isinstance(value, str):
                if '\0' in value:
                    text_refs.collect(value, frames)
                    prose.append((parent, index))
                return text_refs.literal(value)
            return value

        try:
            output = visit('', result, None, None)
            codes = AddressBook().intern([*frames.values(), *(address for _, _, address in slots)])
            for parent, index in prose:
                parent[index] = text_refs.render(parent[index], frames, codes)
            for parent, index, address in slots:
                parent[index] = codes[address]
            return output
        except (OSError, ValueError, OverflowError):
            # A completed write must not look like a failed request.
            return text_refs.diagnostic(result) | {'warning': WARNING}
