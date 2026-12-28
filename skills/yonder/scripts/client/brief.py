"""Translate structured identities and prose only at the presentation boundary."""
from contextlib import closing, contextmanager
import os
import sqlite3
import stat

from . import text_refs
from .addresses import (Address, AddressBook, BookUnavailable, STABLE, TYPE, UnknownReference,
                        WrongOrigin, WrongType, origin_of)
from .cli_output import summary
from .cli_request import InvalidRequest
from .common import ID_ROLES, hex_id, valid_id
from .secret_files import private_file


WARNING = 'address book unavailable; using full IDs'


def kind_of(key, action=None):
    if key == 'revision_id' and action in ('issues', 'issue', 'edit-issue', 'lobby', 'clauses', 'clause',
                                           'edit-clause', 'delete-clause', 'fill-clause'):
        return 'E'
    if key in ('clause_revision_id', 'derived_from'):
        return 'E'
    field = key.removesuffix('_ids').removesuffix('_id')
    return TYPE.get(field, TYPE.get(field.rsplit('_', 1)[-1]))


def id_field(key):
    return key.endswith(('_id', '_ids')) or key in ID_ROLES


def reference(value):
    if not value.startswith('⟬'):
        raise ValueError('expected a local reference such as ⟬D5⟭')
    return value


def resolve(codes):
    refs = [text_refs.split_location(c) for c in codes]
    addresses = AddressBook().lookup({base for base, _ in refs})
    return {'ids': [hex_id(addresses[c].object_id) for c, _ in refs],
            'refs': [addresses[c].stable + suffix for c, suffix in refs]}


class Target:
    """Collect one operation's origin constraints before selecting a credential."""
    def __init__(self):
        self.origin = None

    def expand(self, data, action=None):
        fields = [(k, v) for k, v in data.items() if id_field(k)]
        codes = set()
        for _, arg in fields:
            for value in arg if isinstance(arg, list) else [arg]:
                if isinstance(value, str):
                    if text_refs.split_location(value)[1]:
                        raise InvalidRequest('invalid_reference', '这个操作需要整件对象，不能用段落代替。')
                    if value.startswith('⟬'):
                        codes.add(value)
        resolved = AddressBook().lookup(codes)

        def expand(key, value):
            if not isinstance(value, str) or not (value.startswith('⟬') or ':' in value):
                return value
            address = resolved[value] if value.startswith('⟬') else Address.parse(value)
            if self.origin not in (None, address[:2]):
                raise WrongOrigin
            self.origin = address[:2]
            if key != 'object_id' and kind_of(key, action) != address.kind:
                raise WrongType
            return hex_id(address.object_id)

        for key, arg in fields:
            data[key] = [expand(key, v) for v in arg] if isinstance(arg, list) else expand(key, arg)

    def check(self, current):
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
            if valid_id(value) and (id_field(key) or (key == 'name' and action not in ('find', 'ask', 'show', 'relation', 'relations'))):
                if kind := kind_of(key, action):
                    slots.append((parent, index, Address(*self.origin, kind, int(value, 16))))
            if isinstance(value, str):
                if key == 'sql' and action == 'show':
                    value = text_refs.sql_names(value, local=True)
                if '\0' in value:
                    text_refs.collect(value, frames)
                    prose.append((parent, index))
                # SQL literals already carry their own quoting. Escaping them as
                # prose would change the value when copied into another question.
                if action in ('ask', 'show', 'find') and (key == 'sql' or key == 'value' and value.startswith("'")):
                    return value
                return text_refs.literal(value)
            return value

        try:
            output = visit('', result, None, None)
            codes = AddressBook().intern([*frames.values(), *(address for _, _, address in slots)])
            for parent, index in prose:
                parent[index] = text_refs.render(parent[index], frames, codes)
            for parent, index, address in slots:
                parent[index] = codes[address]
            if action in ('ask', 'find', 'relation', 'show'):
                address = next((a for _, field, a in slots if field == 'question_id'), None)
                if action == 'relation' or action == 'find' and not output.get('columns'):
                    address = next((a for _, field, a in slots if field == 'relation_id'), address)
                if address and (names := AddressBook().names(address)):
                    fields = output.get('columns', output.get('relation', output).get('roles', []))
                    for field in fields:
                        if isinstance(field, dict):
                            field['name'] = names.get(field['name'], field['name'])
                    for row in output.get('items', []):
                        for field in row.get('bindings', []):
                            field['name'] = names.get(field['name'], field['name'])
            return output
        except (OSError, ValueError, OverflowError):
            # A completed write must not look like a failed request.
            return text_refs.diagnostic(result) | {'warning': WARNING}
