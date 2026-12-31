"""A K names a relation. Fixing any of its roles gives a question, not an assertion."""
from dataclasses import dataclass
import json

from . import brief, cli_refs, question, text_refs
from .addresses import Address, WrongOrigin
from .api_generated import RELATIONS
from .cli_request import InvalidRequest
from .common import encode, hex_id


INVALID = ('invalid_form', '请核对关系或问题的角色、值和所属公会；不可重复填写。')
SCALARS = {'text', 'number', 'time'}


def compatible(left, right):
    return left == right or 'value' in (left, right) or '*' in (left, right) and not {left, right} & SCALARS


def column_scope(kind, filters):
    # Follow a conversation or a space in place. A person has a public life of their own.
    place = filters.get('scope', filters)
    if isinstance(place, dict) and kind != 'U':
        return {k: place[k] for k in ('room_id', 'space_id') if k in place} or None


@dataclass(frozen=True)
class Relation:
    key: int
    title: str
    roles: dict
    established_by: tuple[str, ...] = ()

    def address(self, origin):
        return Address(*origin, 'K', self.key)

    def search(self, bindings=(), scope=None):
        if self.key == EFFECTS.key:
            if scope:
                raise InvalidRequest(*INVALID)
            return constrained('effects', {}, bindings, self.roles)
        args = dict(relation_id=hex_id(self.key))
        if scope:
            args['scope'] = scope
        return constrained('find', args, bindings, self.roles)

    def about(self, role, original, suffix=''):
        """A known original needs neither a local spelling nor a command line."""
        if self.roles.get(role) not in ('*', original.kind):
            raise InvalidRequest(*INVALID)
        return self.along(role, original.frame(suffix))

    def supports(self, scope):
        if not scope:
            return True
        if self is EFFECTS:
            return False  # Installed commands do not belong to any search scope.
        return self not in (PUBLISHED, REVISED) or scope == 'guild' or 'article_id' in scope

    def accepting(self, kind, scope=None):
        """A mixed column can meet a narrower role, but never a scalar."""
        if not self.supports(scope):
            return
        for name, target in self.roles.items():
            if compatible(kind, target):
                yield name

    def along(self, role, column, scope=None):
        return self.search([dict(name=role, value=column)], scope)


BUILTINS = {key: Relation(key, title, dict(roles), operations)
            for key, (title, roles, operations) in RELATIONS.items()}
PUBLISHED, MENTIONED, REVISED = (BUILTINS[key] for key in (1, 2, 3))
# A question about the installed commands, not a record in any guild.
EFFECTS = Relation(0x7ffffffffffffe01, '可能建立', question.TABLES['effects'])
BUILTINS[EFFECTS.key] = EFFECTS


def remember(notes, info):
    key = info['relation_id']
    definition = {k: info[k] for k in ('title', 'roles')}
    notes.store('K:' + key, encode(definition).decode(), {})
    return Relation(int(key, 16), info['title'], {r['name']: r['kind'] for r in info['roles']})


def known(notes, key):
    if key in BUILTINS:
        return BUILTINS[key]
    if cached := notes.stored('K:' + hex_id(key)):
        info = json.loads(cached[0])
        return Relation(key, info['title'], {r['name']: r['kind'] for r in info['roles']})
    # Absence from this notebook says nothing about the guild's definition.
    return Relation(key, '', {})


def constrained(action, args, bindings, fields):
    names = {p['name'] for p in bindings}
    if len(names) != len(bindings) or fields and not names <= fields.keys():
        raise InvalidRequest(*INVALID)
    return question.describe(action, args | dict(bindings=sorted(bindings, key=lambda p: p['name'])))


def bound_address(origin, value, kind):
    ref = text_refs.FRAME.fullmatch(value)
    if not ref or ref[1][0] != kind or ref[2]:
        raise InvalidRequest(*INVALID)
    address = Address.parse(ref[1])
    if address[:2] != origin:
        raise WrongOrigin
    return address


def bind(notes, address, pairs, place=None, page_size=5):
    """Interpret the resident's labels and scope once, before composing the question."""
    data = dict(relation_id=address, pairs=pairs)
    if place:
        data['place'] = place
    target = brief.Target()
    cli_refs.relations(target, 'find', data)
    if target.origin != notes.origin:
        raise WrongOrigin
    bindings = data.pop('bindings')
    for pair in bindings:
        # A K column denotes the same set as the column of its unbound question.
        match = text_refs.FRAME.fullmatch(pair['value'])
        if match and match[1][0] == 'K' and match[2]:
            source = Address.parse(match[1])
            if source[:2] != notes.origin:
                raise WrongOrigin
            query = known(notes, source.object_id).search()
            pair['value'] = notes.keep(query).frame(match[2])
    if address.kind == 'K':
        query = known(notes, address.object_id).search(bindings, data.get('scope'))
    else:
        query = refine(notes, address, data, bindings)
    return notes.keep(query, page_size)


def refine(notes, address, data, bindings):
    if saved := notes.stored(hex_id(address.object_id)):
        source, args = question.Question(saved[0]).unpack()
        if source == 'promises' and args.get('include_spaces'):
            # A particular board fixes the audience. Keep the personal and outstanding predicates.
            if len(bindings) != 1 or bindings[0]['name'] != '告示':
                raise InvalidRequest(*INVALID)
            issue = bound_address(notes.origin, bindings[0]['value'], 'I')
            del args['include_spaces']
            args['issue_id'] = hex_id(issue.object_id)
            return question.describe(source, args)
        if source in question.TABLES:
            return constrained(source, args, args.get('bindings', []) + bindings, question.TABLES[source])
    return constrained('ask', data, bindings, {})
