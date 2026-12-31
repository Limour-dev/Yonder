"""Translate structured identities and prose only at the presentation boundary."""
from contextlib import closing, contextmanager
import os
import sqlite3
import stat

from . import text_refs
from .addresses import (Address, AddressBook, BookUnavailable, ORIGINAL_KINDS, STABLE, TYPE, UnknownReference,
                        WrongOrigin, WrongType, address_in, origin_of)
from .cli_output import summary
from .cli_request import InvalidRequest
from .common import ID_ROLES, hex_id
from .secret_files import private_file


WARNING = 'address book unavailable; using full IDs'


def kind_of(key, action=None):
    """Expected kind for a command argument, before its destination is known."""
    if key == 'revision_id' and action in ('clear-accusations', 'edit-clause', 'delete-clause', 'fill-clause', 'clause'):
        return 'E'
    return TYPE.get(key)


def id_field(key):
    return key.endswith(('_id', '_ids')) or key in ID_ROLES


def reference(value):
    if not value.startswith('⟬'):
        raise ValueError('expected a local reference such as ⟬D5⟭')
    return value


def resolve(codes):
    refs = AddressBook().resolve_many([text_refs.parse_location(c) for c in codes], local_only=True)
    return {'ids': [hex_id(address.object_id) if address.origin else None for address, _ in refs],
            'refs': [address.stable + suffix for address, suffix in refs]}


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
                    if text_refs.parse_location(value)[1]:
                        raise InvalidRequest('invalid_reference', '这个操作需要整件对象，不能用段落代替。')
                    if value.startswith('⟬'):
                        codes.add(value)
        resolved = AddressBook().lookup(codes)

        def expand(key, value):
            if not isinstance(value, str) or not (value.startswith('⟬') or ':' in value):
                return value
            address = resolved[value] if value.startswith('⟬') else Address.parse(value)
            if key != 'object_id' or action != 'name':
                expected = ORIGINAL_KINDS if key in ('original_id', 'use_id') else kind_of(key, action)
                if expected == 'O':
                    address = address.subject
                    if address.kind == 'Z':
                        raise InvalidRequest('wrong_reference_type', '自由标记没有对应的唯一物。请用物件或它诞生时的标记。')
                if not expected or address.kind not in expected:
                    raise WrongType
            if self.origin not in (None, address.origin):
                raise WrongOrigin
            self.origin = address.origin
            return hex_id(address.object_id)

        for key, arg in fields:
            data[key] = [expand(key, v) for v in arg] if isinstance(arg, list) else expand(key, arg)

    def check(self, current):
        if self.origin and self.origin != current():
            raise WrongOrigin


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

    def render(self, action, result, *, business=False):
        return self.shorten(summary(action, result, business=business), action)

    def unread_detail(self, result):
        room, items = result['room'], result['items']
        codes = self.shorten({'room_id': room['room_id'], 'message_ids': [i['message_id'] for i in items]})
        if 'warning' in codes:
            return result | {'warning': WARNING}
        return result | {'room': room | {'room_code': codes['room_id']},
                         'items': [item | {'message_code': code} for item, code in
                                   zip(items, codes['message_ids'], strict=True)]}

    def shorten(self, result, action=None):
        if not self.origin:
            return result
        try:
            return LocalView(self.origin, action).publish(result)
        except (OSError, ValueError, OverflowError):
            # A completed write must not look like a failed request.
            return text_refs.diagnostic(result) | {'warning': WARNING}


class LocalView:
    """One address-book transaction for a whole page, including distant mentions."""
    def __init__(self, origin, action):
        self.origin, self.action = origin, action
        self.frames = {}
        self.objects = []

    def read(self, record):
        return {key: self.item(record, key, value) for key, value in record.items()}

    def item(self, record, key, value):
        if isinstance(value, dict):
            return self.read(value)
        if isinstance(value, list):
            return [self.item(record, key, v) for v in value]
        if not isinstance(value, str):
            return value
        if key == 'mark' and value.startswith('z:'):
            address = Address.parse(value)
            self.objects.append(address)
            return address
        if address := address_in(self.origin, record, key, value):
            self.objects.append(address)
            return address
        if key == 'sql' and self.action == 'show':
            value = text_refs.sql_names(value, local=True)
        if '\0' in value:
            if key in ('body', 'body_preview') and record.get('attachments'):
                value = text_refs.with_parcels(value, record['attachments'], self.origin)
            text_refs.collect(value, self.frames)
        # SQL literals already carry their own quoting. They must round-trip.
        if self.action in ('ask', 'show', 'find') and (key == 'sql' or key == 'value' and value.startswith("'")):
            return value
        return text_refs.literal(value)

    def publish(self, record):
        record = self.read(record)
        book = AddressBook()
        codes = book.intern([*self.frames.values(), *self.objects])
        if self.action in ('ask', 'show', 'find', 'relation', 'relations'):
            name_roles(book, record)

        def local(value):
            if isinstance(value, Address):
                return codes[value]
            if isinstance(value, str) and '\0' in value:
                return text_refs.render(value, self.frames, codes)
            if isinstance(value, dict):
                for k, v in value.items():
                    value[k] = local(v)
            elif isinstance(value, list):
                for i, v in enumerate(value):
                    value[i] = local(v)
            return value
        return local(record)


def name_roles(book, page):
    """A K names its definition. A Q names its answers, including their conditions."""
    def rename(fields, names):
        for field in fields:
            field['name'] = names.label(field['name'])

    for item in page.get('items', ()):
        if item.get('paths') and isinstance(source := item.get('relation_id'), Address):
            names = book.names(source)
            rename(item['roles'], names)
            rename(item['paths'], names)
            item['occupied'] = [p['name'] for p in item['paths']]

    relation = page.get('relation', page)
    if isinstance(source := relation.get('relation_id'), Address):
        rename(relation.get('roles', ()), book.names(source))
    if not isinstance(question := page.get('question_id'), Address):
        return
    names = book.names(question)
    rename(page.get('columns', ()), names)
    rename(page.get('conditions', ()), names)
    rename(page.get('filters', {}).get('bindings', ()), names)
    for row in page.get('items', ()):
        rename(row.get('bindings', ()), names)
