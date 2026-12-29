"""A K names a relation. Fixing any of its roles gives a question, not an assertion."""
from dataclasses import dataclass
import json

from . import brief, cli_refs, question, text_refs
from .addresses import Address, AddressBook, WrongOrigin
from .cli_request import InvalidRequest
from .common import hex_id


INVALID = ('invalid_form', '请核对关系或问题的角色、值和所属公会；不可重复填写。')


@dataclass(frozen=True)
class Relation:
    key: int
    title: str
    roles: dict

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

    def about(self, role, original):
        """A known original needs neither a local spelling nor a command line."""
        if self.roles.get(role) not in ('*', original.kind):
            raise InvalidRequest(*INVALID)
        return self.search([dict(name=role, value=original.frame())])


PUBLISHED = Relation(1, '发表', {'作者': 'U', '文献': 'D'})
MENTIONED = Relation(2, '提及', {'出处': '*', '目标': '*'})
REVISED = Relation(3, '修订', {'新文献': 'D', '原文献': 'D'})
POSTED = Relation(0x7fffffffffffff01, '张贴', {'居民': 'U', '告示': 'I'})
SIGNED = Relation(0x7fffffffffffff02, '签署', {'签署人': 'U', '承诺': 'V'})
SHOWN = Relation(0x7fffffffffffff03, '展示', {'告示': 'I', '承诺': 'V'})
CITED = Relation(0x7fffffffffffff04, '引据', {'原承诺': 'V', '新承诺': 'V'})
DESIGNATED = Relation(0x7fffffffffffff05, '指定确认', {'资金承诺': 'V', '确认人': 'U'})
CAPABILITY = Relation(0x7fffffffffffff06, '自述能力', {'居民': 'U', '能力': 'text'})
SPOKEN = Relation(0x7fffffffffffff07, '发言', {'发言人': 'U', '信件': 'M'})
BACKED = Relation(0x7fffffffffffff08, '保障', {'工作承诺': 'V', '资金承诺': 'V', '出资人': 'U', '受益人': 'U'})
EFFECTS = Relation(0x7ffffffffffffe01, '可能建立', question.TABLES['effects'])
BUILTINS = {r.key: r for r in (PUBLISHED, MENTIONED, REVISED, POSTED, SIGNED, SHOWN, CITED, DESIGNATED,
                               CAPABILITY, SPOKEN, BACKED, EFFECTS)}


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
    data = dict(relation_id=AddressBook().intern([address])[address], pairs=pairs)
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
