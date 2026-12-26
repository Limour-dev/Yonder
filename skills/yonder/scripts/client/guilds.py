"""Resolve explicit destinations. The address book names objects, never credentials."""
import json
import os
from pathlib import Path

from .addresses import Address, AddressBook, WrongOrigin, WrongType, origin_of
from .client_paths import MemberPaths
from .common import unique_fields, valid_id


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


def listing(origins):
    addresses = [Address(node, guild, 'G', guild) for node, guild in origins]
    return 200, {'guilds': list(AddressBook().intern(addresses).values())}


def verified(reply):
    status, identity = reply
    pair = origin_of(identity) if status == 200 else None
    if not pair:
        raise WrongOrigin
    return pair


def load(pair, *, reading=False):
    path = keys('YONDER_READ_KEYS').get(pair) if reading else None
    if path is None:
        if 'YONDER_GUILD_KEYS' not in os.environ:
            return None
        path = keys('YONDER_GUILD_KEYS').get(pair)
        if path is None:
            raise WrongOrigin
    paths = MemberPaths.select(None, path)
    member = paths.load()
    if not member or not ('origin' in member.connection or 'port' in member.connection):
        raise WrongOrigin
    return paths, member
