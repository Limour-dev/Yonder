"""One search per address. Dependencies are evaluated under the reader's snapshot."""
from dataclasses import replace
from hashlib import sha256
import json

from . import clauses, commons_api, contract, library, mentions, notices, profiles, promises
from . import references, relation_api, relations, statements
from .common import encode
from .store import Problem
from .parameters import page_size


# Explicit read ports, not a dispatch mechanism for arbitrary operations.
SEARCHES = {
    'find': (relation_api.Find, relations.query, {}),
    'mentions': (contract.Mentions, mentions.evidence, {'原件': ('*', 'source')}),
    'relations': (relation_api.Discover, relations.query, {'关系': ('K', 'relation_id')}),
    'search': (contract.Search, library.query, {'文献': ('D', 'article_id'), '作者': ('U', 'author')}),
    'people': (contract.People, profiles.query, {'居民': ('U', 'member_id')}),
    'article-relations': (contract.Relations, library.query,
                          {'新文献': ('D', 'article_id'), '原文献': ('D', 'original'), '作者': ('U', 'author')}),
    'issues': (commons_api.IssuePage, notices.query, {'告示': ('I', 'issue_id')}),
    'clauses': (contract.Page, clauses.query, {'条款': ('H', 'clause_id')}),
    'promises': (commons_api.PromisePage, promises.query, {'承诺': ('V', 'promise_id')}),
}
INVALID = ('invalid_question', 'use a canonical repeatable search and existing roles')
PRIVATE = ('private_question', 'this search or one of its conditions is not guild-wide')


def identity(text):
    return int.from_bytes(sha256(text.encode()).digest()[:8]) & (2**63 - 1)


def decode(text):
    try:
        action, args = json.loads(text)
        model, _, _ = SEARCHES[action]
        adapter = contract.adapter(model)
        parsed = adapter.validate_python(args)
        if parsed.keys() & {'before', 'page_size', 'read_session', 'questions'}:
            raise Problem(*INVALID)
        if action == 'find':
            parsed['bindings'] = sorted(parsed.get('bindings', []), key=lambda p: p['name'])
        if action == 'mentions':
            parsed['targets'] = sorted(set(parsed['targets']))
        if encode([action, parsed]).decode() != text or not identity(text):
            raise Problem(*INVALID)
        return action, adapter.dump_python(parsed)
    except (ValueError, KeyError, TypeError, RecursionError, OverflowError):
        raise Problem(*INVALID) from None


def load(db, key):
    row = db.execute('SELECT definition,roles FROM questions WHERE question_id=?', (key,)).fetchone()
    if not row:
        raise Problem('not_found', 'check the question address or supply its definition', 404)
    return dict(question_id=key, definition=row[0], roles=json.loads(row[1]))


def schema(db, action, data):
    if action == 'find':
        return statements.definition(db, data['relation_id'])['roles']
    return {role: kind for role, (kind, _) in SEARCHES[action][2].items()}


def separate(call, resolve):
    """Split literal arguments from correlated, typed existential conditions."""
    origin = call.guild['node_id'], call.guild['guild_id']
    info = statements.definition(call.db, call.data['relation_id'])
    literals, groups, seen = [], {}, set()
    for pair in call.data.get('bindings', []):
        name = pair['name']
        if name in seen or name not in info['roles']:
            raise Problem(*statements.INVALID)
        seen.add(name)
        ref = mentions.parse(pair['value'], source=True)
        kind, node, guild, key = ref.address
        if kind != 'Q' or not ref.locator:
            literals.append(pair)
            continue
        if (node, guild) != origin:
            raise Problem(*references.INVALID)
        roles = resolve(key)
        if ref.locator not in roles:
            raise Problem(*INVALID)
        target, source = info['roles'][name], roles[ref.locator]
        if '*' not in (target, source) and target != source:
            raise Problem(*statements.INVALID)
        groups.setdefault(key, []).append((name, ref.locator))
    relations.bind(info, literals)
    return literals, groups


def mutate(call, event):
    origin = call.guild['node_id'], call.guild['guild_id']
    db = call.db

    def registered(key):
        return schema(db, *decode(load(db, key)['definition']))

    for text in call.data['definitions']:
        action, data = decode(text)
        key = identity(text)
        scope = data.get('scope', 'guild')
        if (scope != 'guild' and 'article_id' not in scope or 'draft_id' in data or 'space_id' in data
                or data.get('include_spaces') or data.get('personal')):
            raise Problem(*PRIVATE)
        if action == 'find':
            separate(replace(call, action=action, data=data), registered)
        for name, kind in [('article_id', 'D'), ('issue_id', 'I'), ('subject_promise_id', 'V')]:
            if name in data:
                references.check(call, mentions.frame(origin, kind, data[name]))
        if isinstance(scope, dict):
            references.check(call, mentions.frame(origin, 'D', scope['article_id']))
        for field in ('keyword', 'focus'):
            if field in data:
                references.check(call, data[field])
        if 'focus' in data:
            mentions.parse(data['focus'])
        for target in data.get('targets', []):
            mentions.parse(target)
            references.check(call, target)
        for pair in data.get('bindings', []):
            references.check(call, pair['value'])
        roles = list(schema(db, action, data))
        db.execute('INSERT OR IGNORE INTO questions VALUES (?,?,?)', (key, text, json.dumps(roles)))
        if load(db, key)['definition'] != text:
            raise Problem('address_conflict', 'question address already occupied', 409)
    return key, dict(question_id=key)


def condition(rows, pairs):
    # Index by whole addresses. A located value on the right still requires the exact location.
    index = {}
    for row, path in rows:
        values = tuple(row[role] for _, role in pairs)
        index.setdefault(tuple(v.address for v in values), {}).setdefault(values, path)

    def accepts(fact):
        values = tuple(fact[name] for name, _ in pairs)
        candidates = index.get(tuple(v.address for v in values), {})
        return next((path for candidate, path in candidates.items()
                     if all(map(references.matches, values, candidate))), None)
    return accepts


class Snapshot:
    def __init__(self, call):
        self.call = call
        self.origin = call.guild['node_id'], call.guild['guild_id']
        self.definitions = {}
        self.cache = {}
        self.results = {}
        for text in call.data.get('questions', []):
            key = identity(text)
            prior = call.db.execute('SELECT definition FROM questions WHERE question_id=?', (key,)).fetchone()
            if (prior and prior[0] != text) or self.definitions.setdefault(key, text) != text:
                raise Problem('address_conflict', 'question address already occupied', 409)

    def resolve(self, key):
        if key not in self.cache:
            text = self.definitions.get(key) or load(self.call.db, key)['definition']
            if identity(text) != key:
                raise Problem(*INVALID)
            action, data = decode(text)
            self.definitions[key] = text
            self.cache[key] = (schema(self.call.db, action, data), action, data)
        return self.cache[key][0]

    def prepare(self, call):
        if call.action != 'find':
            return call, ()
        literals, groups = separate(call, self.resolve)
        constraints = [condition(self.rows(key), pairs) for key, pairs in groups.items()]
        return replace(call, data=call.data | dict(bindings=literals)), constraints

    def rows(self, key):
        if key not in self.results:
            _, action, data = self.cache[key]
            self.results[key] = None  # A dependency cannot use its own unfinished answers.
            self.results[key] = list(self.iterate(action, data))
        if self.results[key] is None:
            raise Problem(*INVALID)
        return self.results[key]

    def iterate(self, action, data):
        _, reader, fields = SEARCHES[action]
        sub, constraints = self.prepare(replace(self.call, action=action, data=data | dict(before=0)))
        if action == 'mentions':
            for source, path in reader(sub):
                yield {'原件': source}, path
            return
        while True:
            page = reader(sub, constraints=constraints) if action == 'find' else reader(sub)
            for item in page['items']:
                if action == 'find':
                    row = {b['name']: mentions.parse(b['value'], source=True) for b in item['bindings']}
                else:
                    row = {}
                    for role, (kind, name) in fields.items():
                        value = data['article_id'] if name == 'original' else item[name]
                        row[role] = references.Reference((kind, *self.origin, value), None)
                source = item.get('source') or next(iter(row.values())).wire().decode()
                path = [source, *item.get('witnesses', ())]
                yield row, tuple(dict.fromkeys(path))
            if not page['next_before']:
                break
            sub.data['before'] = page['next_before']

    def answers(self):
        data = self.call.data
        key, selected = data['question_id'], data.get('role')
        roles = self.resolve(key)
        if selected and selected not in roles:
            raise Problem(*INVALID)
        _, action, args = self.cache[key]
        result = dict(question_id=key, definition=self.definitions[key], roles=list(roles), items=[], next_before=None)
        seen = set()
        offset = 0
        for row, path in self.iterate(action, args):
            if selected or action == 'mentions':
                value = row[selected or '原件']
                if value in seen:
                    continue
                seen.add(value)
                if selected:
                    row = {selected: value}
            offset += 1
            if offset <= data['before']:
                continue
            if len(result['items']) == page_size(data):
                result['next_before'] = offset - 1
                break
            bindings = [dict(name=k, value=v.wire().decode()) for k, v in row.items()]
            answer = dict(bindings=bindings, source=path[0])
            if len(path) > 1:
                answer['witnesses'] = list(path[1:])
            result['items'].append(answer)
        return result


def query(call):
    if call.action == 'question':
        return load(call.db, call.data['question_id'])
    try:
        if call.action == 'answers':
            return Snapshot(call).answers()
        prepared, constraints = Snapshot(call).prepare(call)
    except RecursionError:
        raise Problem('resource_unavailable', 'question exceeds evaluation stack', 503) from None
    return relations.query(prepared, constraints=constraints)
