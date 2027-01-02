"""One search per address. Dependencies are evaluated under the reader's snapshot."""
from dataclasses import replace
from functools import lru_cache
from hashlib import sha256
import json

from . import commons_api, contract, library, mentions, originals, profiles, promises
from . import cq, references, relation_api, relational, relations, statements
from .common import encode
from .store import Problem
from .parameters import page_size


def shelf(call):
    """Match only roles named in the same work. A public signature needs no reader's answers."""
    if not (inputs := call.data.get('method_inputs')):
        return library.query(call)
    db = call.db
    origin = call.guild['node_id'], call.guild['guild_id']

    @lru_cache(maxsize=128)
    def openings(key):
        # Never borrow the enclosing search's supplied definitions or private enclosures.
        snapshot = Snapshot(call)
        key = canonical(db, key)
        action, data = snapshot.resolve(key)
        fields = snapshot.build(action, data, key).schema()
        for binding in data.get('bindings', ()):
            fields.pop(binding['name'], None)
        return fields

    def witness(event):
        groups = {}
        rows = db.execute('''SELECT object_id,selection,offset FROM mentions WHERE event_id=?
                             AND kind='Q' AND selection IS NOT NULL
                             AND node_id=? AND guild_id=? ORDER BY offset''', (event, *origin))
        for key, role, offset in rows:
            kind = openings(key).get(role)
            if not kind:
                continue
            # Keep the spelling in the book. Two spellings are not one form to fill together.
            ref = references.Reference(('Q', *origin, key), role).wire().decode()
            roles, matched = groups.setdefault(key, ({}, {}))
            if ref in roles:
                continue
            roles[ref] = kind, offset
            # Extend the matching by one alternating path. A wildcard already
            # used by an earlier input can move to make room for a narrow role.
            pending, parent = [ref], {ref: None}
            for candidate in pending:
                for index, wanted in enumerate(inputs):
                    if not cq.compatible(roles[candidate][0], wanted):
                        continue
                    occupied = matched.get(index)
                    if occupied is None:
                        while candidate is not None:
                            matched[index] = candidate
                            candidate, index = parent[candidate] or (None, None)
                        break
                    if occupied not in parent:
                        parent[occupied] = candidate, index
                        pending.append(occupied)
                else:
                    continue
                break
            if len(matched) == len(inputs):
                return min(roles[r][1] for r in matched.values()), [matched[i] for i in range(len(inputs))]

    return library.search(call, witness)


# Explicit read ports, not a dispatch mechanism for arbitrary operations.
SEARCHES = {
    'ask': (relation_api.Ask, None, {}),
    'union': (relation_api.Union, None, {}),
    'mentions': (contract.Mentions, mentions.evidence, {'原件': ('*', 'source')}),
    'search': (contract.Search, shelf, {'文献': ('D', 'article_id'), '作者': ('U', 'author')}),
    'people': (contract.People, profiles.query, {'居民': ('U', 'member_id')}),
    'promises': (commons_api.PromisePage, promises.query, {'承诺': ('V', 'promise_id')}),
}
INVALID = ('invalid_question', 'use a canonical repeatable search and existing roles')
PRIVATE = ('private_question', 'this search or one of its conditions is not guild-wide')
DEPENDENCY_BYTES = 4 * 1024 * 1024  # Optional combined read only. Single definitions remain addressable.


def tables():
    """Ordered signatures of the named sources available to SELECT."""
    return {name: relations.describe(fields) for name, fields in relational.CATALOG.items()}


def identity(text):
    return int.from_bytes(sha256(text.encode()).digest()[:8]) & (2**63 - 1)


def decode(text):
    try:
        action, args = json.loads(text)
        model, _, _ = SEARCHES[action]
        adapter = contract.adapter(model)
        parsed = adapter.validate_python(args)
        if parsed.keys() & {'before', 'page_size', 'read_session', 'questions', 'reductions', 'describe_only'}:
            raise Problem(*INVALID)
        if action == 'mentions':
            parsed['targets'] = sorted(set(parsed['targets']))
        if action == 'union':
            refs = [cq.reference(value) for value in parsed['members']]
            if (any(r.kind != 'Q' or bool(r.locator) != bool(refs[0].locator) for r in refs)
                    or refs != sorted(set(refs)) or len(refs) == 1 and not refs[0].locator):
                raise Problem(*INVALID)
        if encode([action, parsed]).decode() != text or not identity(text):
            raise Problem(*INVALID)
        return action, adapter.dump_python(parsed)
    except (ValueError, KeyError, TypeError, RecursionError, OverflowError):
        raise Problem(*INVALID) from None


def canonical(db, key, text=None):
    row = db.execute('SELECT question_id FROM question_aliases WHERE alias_id=?', (key,)).fetchone()
    if text is not None:
        prior = db.execute('SELECT digest FROM definition_addresses WHERE question_id=?', (key,)).fetchone()
        if prior and prior[0] != sha256(text.encode()).digest():
            raise Problem('address_conflict', 'question address already occupied', 409)
    return row[0] if row else key


# An enclosure follows the readable original.
# A delivery record alone cannot keep its private definition readable.
ENCLOSED = '''SELECT definition,roles,message_id FROM enclosures e WHERE question_id=:key AND (
    EXISTS (SELECT 1 FROM letters m JOIN readers p USING(room_id)
            WHERE m.message_id=e.message_id AND p.member_id=:reader)
    OR EXISTS (SELECT 1 FROM readable_right_letters WHERE message_id=e.message_id AND reader=:reader)
    OR EXISTS (SELECT 1 FROM readable_space_letters WHERE message_id=e.message_id AND reader=:reader))
    LIMIT 1'''


def load(db, key, reader=None, *, dependencies=False):
    key = canonical(db, key)
    row = db.execute('SELECT definition,roles,NULL FROM questions WHERE question_id=?', (key,)).fetchone()
    if not row and reader is not None:
        row = db.execute(ENCLOSED, dict(key=key, reader=reader)).fetchone()
    if not row:
        raise Problem('not_found', 'check the method address or supply its definition', 404)
    if identity(row[0]) != key:
        raise Problem(*INVALID)
    item = dict(question_id=key, definition=row[0], roles=json.loads(row[1]))
    if row[2] is not None:
        item['enclosed'] = True
    if dependencies:
        item['dependencies'] = dependencies_of(db, row[0], row[2])
    return item


def method_refs(value):
    # Frames are inside JSON strings, not the escaped definition text. Never
    # interpret a quoted JSON document as another method or a program.
    if isinstance(value, str):
        for ref in references.addresses(value, 65536):
            if ref.kind in ('Q', 'C'):
                yield ref
    elif isinstance(value, (list, dict)):
        for child in value.values() if isinstance(value, dict) else value:
            yield from method_refs(child)


def dependencies_of(db, text, message):
    """Exact local preimages, once each, in a single authorized snapshot."""
    origin = tuple(db.execute('SELECT node_id,guild_id FROM world').fetchone())
    budget = DEPENDENCY_BYTES - len(text.encode())
    done, active = {}, set()

    def children(definition):
        tag, data = json.loads(definition)
        return method_refs(data['values'] if tag == 'command' else data)

    # Retain just the traversal stack and one copy per preimage. A public
    # definition never borrows the surrounding private letter's dependencies.
    stack = [(None, text, message, children(text))]
    while stack:
        parent, definition, packet, refs = stack[-1]
        ref = next(refs, None)
        if ref is None:
            stack.pop()
            if parent is not None:
                active.remove(parent)
                done[parent] = definition
            continue
        if ref.address[1:3] != origin:
            continue
        key = ref.address[3]
        if key in active:
            raise Problem(*INVALID)
        if key not in done:
            row = db.execute('''SELECT definition,NULL FROM definitions WHERE question_id=?1
                UNION ALL SELECT definition,message_id FROM enclosures WHERE question_id=?1 AND message_id=?2''',
                             (key, packet)).fetchone()
            if not row or identity(row[0]) != key:
                raise Problem(*INVALID)
            budget -= len(row[0].encode())
            if budget < 0:
                raise Problem('resource_unavailable', 'read definitions separately; dependency packet too large', 503)
            active.add(key)
            stack.append((key, *row, children(row[0])))
            child = row[0]
        else:
            child = done[key]
        if (ref.kind == 'C') != child.startswith('["command",'):
            raise Problem(*INVALID)
    return list(done.values())


def merge(call, proof):
    db = call.db
    left, right = (load(db, side['question_id']) for side in proof)
    if any(item['definition'].startswith('["command",') for item in (left, right)):
        raise Problem(*INVALID)
    if left == right:
        return left['question_id']

    def verify(item, side):
        snapshot = Snapshot(call)
        action, data = decode(item['definition'])
        if action != 'ask':
            raise Problem(*INVALID)
        snapshot.build(action, data, item['question_id'])
        # A wrapper has strictly more dependencies than the question it wraps.
        # Prefer fewer dependencies, then fewer occurrences, then the shorter spelling.
        rank = (len(snapshot.indices), sum(len(q.atoms) for q in snapshot.program),
                len(item['definition']), item['question_id'])
        reduced = snapshot.fold(side['reductions'], execution=False)[-1]
        return reduced.signature(side['order']), rank

    a, rank_a = verify(left, proof[0])
    b, rank_b = verify(right, proof[1])
    if a != b:
        raise Problem(*INVALID)
    if rank_b < rank_a:
        left, right = right, left
    keep, retire = left['question_id'], right['question_id']
    db.execute('UPDATE definition_addresses SET canonical=? WHERE canonical=? OR question_id=?', (keep, retire, retire))
    return keep


def share(db, key, root, text, roles, start=None):
    canonical(db, key, text)
    db.execute('INSERT OR IGNORE INTO definition_addresses(question_id,digest) VALUES (?,?)', (key, sha256(text.encode()).digest()))
    end = None if start is None else start + len(text.encode())
    db.execute('INSERT OR IGNORE INTO main.definitions VALUES (?,?,?,?,?)', (key, root, start, end, json.dumps(roles)))


def module_source(texts, index=None):
    lines, offset = [], 0
    for text in texts:
        kind = 'C' if text.startswith('["command",') else 'Q'
        name = kind.lower() + format(identity(text), 'x')
        prefix = f'{kind} {name} = '
        if index is not None:
            index[text] = offset + len(prefix)
        line = prefix + text + ';'
        lines.append(line)
        offset += len(line.encode()) + 1
    return '\n'.join([*lines, 'return ' + name + ';', ''])


def mutate(call, event):
    db = call.db

    if ('proof' in call.data) == ('definitions' in call.data):
        raise Problem(*INVALID)
    if 'proof' in call.data:
        key = merge(call, call.data['proof'])
        return key, dict(question_id=key)
    # Index exactly the spellings checked, including any proved representative.
    entries = list(definitions(call, call.data['definitions']))
    positions = {}
    source = module_source(dict.fromkeys(text for _, text, _ in entries), positions)
    for key, text, roles in entries:
        share(db, key, event, text, roles, positions[text])
    originals.save(db, event, source)
    originals.express(call, event, 'D', call.guild['guild_id'], 'method')
    return key, dict(question_id=key)


def check_command(call, key, text):
    """Validate the preimage and its references, never interpret an operation."""
    try:
        tag, spec = json.loads(text)
        if (tag != 'command' or not key or identity(text) != key or not isinstance(spec, dict)
                or set(spec) != {'type', 'values'} or not isinstance(spec['type'], str)
                or '\0' in spec['type'] or not isinstance(spec['values'], dict) or encode([tag, spec]).decode() != text):
            raise Problem(*INVALID)
        for role, value in spec['values'].items():
            if not role.isidentifier() or not isinstance(value, str):
                raise Problem(*INVALID)
            references.check(call, value)
    except (ValueError, TypeError, RecursionError, OverflowError):
        raise Problem(*INVALID) from None
    canonical(call.db, key, text)


def require_mentions(call, commands):
    missing = set(commands)
    origin = call.guild['node_id'], call.guild['guild_id']
    refs = references.stored_addresses(call.db, call.data['body'].event)
    for ref in refs:
        if ref.address[:3] == ('C', *origin):
            missing.discard(ref.address[3])
    if missing:
        raise Problem(*references.INVALID)


def publish_commands(call):
    # The named original and its root must both be authored and readable. Never
    # look up a private definition by address alone, even for its recipient.
    db, body = call.db, call.data['body']
    require_mentions(call, call.data['publish_commands'])
    for key in call.data['publish_commands']:
        row = db.execute('SELECT definition FROM main.enclosures WHERE message_id=? AND question_id=?',
                         (body.root, key)).fetchone()
        if not row:
            raise Problem(*references.INVALID)
        # No enclosing scope here. Even a Q sent in this very letter must already
        # have a public definition before it can appear in the published form.
        check_command(call, key, row[0])
        share(db, key, body.root, row[0], [])


def prepare_letter(call):
    if 'enclosures' not in call.data:
        return call
    texts, commands = [], {}
    for text in call.data['enclosures']:
        if text.startswith('["command",'):
            key = identity(text)
            if key in commands:
                raise Problem(*INVALID)
            commands[key] = text
        else:
            texts.append(text)
    roles = {key: names for key, _, names in definitions(call, texts, private=True)}
    if roles.keys() & commands.keys():
        raise Problem(*INVALID)
    reader = replace(call, data=call.data | {'_enclosed': roles})
    for key, text in commands.items():
        check_command(reader, key, text)
    return replace(reader, data=reader.data | {'_commands': {key: [] for key in commands}})


def with_enclosures(write):
    def deliver(call, event):
        prepared = prepare_letter(call)
        result = write(prepared, event)
        if 'enclosures' in call.data:
            db = call.db
            roles = prepared.data['_enclosed'] | prepared.data['_commands']
            db.executemany('''INSERT INTO main.enclosures(question_id,message_id,definition,roles)
                               VALUES (?,?,?,?)''',
                           [(key, event, text, json.dumps(roles[key])) for text in call.data['enclosures']
                            if (key := identity(text)) in roles])
        return result
    return deliver


def definitions(call, texts, *, private=False):
    db = call.db
    origin = call.guild['node_id'], call.guild['guild_id']
    snapshot = Snapshot(call)
    enclosed = {}
    call = replace(call, data=call.data | {'_enclosed': enclosed})
    for text in texts:
        if not private and text.startswith('["command",'):
            key = identity(text)
            check_command(call, key, text)
            yield key, text, []
            continue
        action, data = decode(text)
        key = identity(text)
        if (root := canonical(db, key, text)) != key:
            if not private:
                item = load(db, root)
                yield root, item['definition'], item['roles']
            continue
        scope = data.get('scope', 'guild')
        if (scope != 'guild' and 'article_id' not in scope or 'draft_id' in data or 'space_id' in data
                or data.get('personal')):
            raise Problem(*PRIVATE)
        if action == 'ask':
            references.check(call, data['sql'])
        if action == 'union':
            references.check(call, ''.join(data['members']))
        for name, kind in [('article_id', 'D'), ('subject_promise_id', 'V')]:
            if name in data:
                references.check(call, mentions.frame(origin, kind, data[name]))
        if isinstance(scope, dict):
            references.check(call, mentions.frame(origin, 'D', scope['article_id']))
        if 'keyword' in data:
            references.check(call, data['keyword'])
        for target in data.get('targets', []):
            mentions.parse(target)
            references.check(call, target)
        for pair in data.get('bindings', []):
            references.check(call, pair['value'])
        roles = list(snapshot.build(action, data, key).head)
        if private and key in enclosed:
            raise Problem(*INVALID)
        enclosed[key] = roles
        snapshot.definitions[key] = text
        yield key, text, roles


class Snapshot:
    def __init__(self, call):
        self.call = call
        self.origin = call.guild['node_id'], call.guild['guild_id']
        self.definitions = {}
        self.cache = {}
        self.active = set()
        for text in call.data.get('questions', []):
            key = identity(text)
            if canonical(call.db, key, text) != key:
                continue
            if self.definitions.setdefault(key, text) != text:
                raise Problem('address_conflict', 'question address already occupied', 409)

    def resolve(self, key):
        if key not in self.cache:
            reader = self.call.actor if self.call.action in ('answers', 'wait-query') else None
            text = self.definitions.get(key) or load(self.call.db, key, reader)['definition']
            if identity(text) != key:
                raise Problem(*INVALID)
            action, data = decode(text)
            self.definitions[key] = text
            self.cache[key] = (action, data)
        return self.cache[key]

    def build(self, action, data, key):
        self.program = []
        self.indices = {}
        return self.compile(action, data, key)

    def compile(self, action, data, key):
        try:
            graph = self.expand(cq.Query(self.origin, key), action, data)
        except RecursionError:
            raise Problem(*cq.LIMIT) from None
        self.program.append(graph)
        return graph

    def execute(self):
        plans = self.call.data.get('reductions')
        if self.call.data.get('evidence') or plans is None:
            plans = [[] for _ in self.program]
        return self.fold(plans, execution=True)

    def fold(self, plans, *, execution):
        if len(plans) != len(self.program):
            raise Problem(*INVALID)
        # CQ retractions and address merges prove set equivalence, not multiplicity.
        if (not execution or any(plans)) and any(q.boundary for q in self.program):
            raise Problem(*INVALID)
        earlier = []
        for template, targets in zip(self.program, plans):
            graph = template.instantiate(earlier)
            graph.retract(targets, execution=execution or template is not self.program[-1])
            earlier.append(graph)
        return earlier

    def dependency(self, graph, address):
        index = self.index(address)
        return graph.include(index, self.program[index])

    def index(self, address):
        kind, node, guild, key = address
        key = canonical(self.call.db, key)
        if kind != 'Q' or (node, guild) != self.origin or key in self.active:
            raise Problem(*INVALID)
        if key not in self.indices:
            self.active.add(key)
            try:
                self.compile(*self.resolve(key), key)
                self.indices[key] = len(self.program) - 1
            finally:
                self.active.remove(key)
        return self.indices[key]

    def union(self, graph, members):
        # Match names before assigning physical positions. A selectable passage in
        # any member makes whole-address fills on that output include its parts.
        fields, located, branches = {}, set(), {}
        for value in members:
            ref = cq.reference(value)
            index = self.index(ref.address)
            if (index, ref.locator) in branches:
                continue  # Two spellings may now name the same registered Q.
            child = self.program[index]
            positions = {name: i for i, name in enumerate(child.head)}
            if ref.locator and ref.locator not in positions:
                raise Problem(*INVALID)
            roles = {'合并': ref.locator} if ref.locator else {r: r for r in sorted(positions)}
            schema = {r: child.kinds[child.head[name]] for r, name in roles.items()}
            if fields and fields != schema:
                raise Problem(*INVALID)
            fields = schema
            located.update(r for r, name in roles.items() if child.head[name] in child.located)
            branches[index, ref.locator] = (index, value, [positions[name] for name in roles.values()])

        # The address, not a program-local index or signature, identifies this
        # predicate even in proofs comparing two independently compiled programs.
        source = relational.Union(graph.key, list(branches.values()))
        predicate = references.Reference(('Q', *self.origin, graph.key), None).stable()
        graph.head = graph.atom(predicate, fields, source, located=False)
        graph.located.update(graph.head[r] for r in located)
        return graph

    def expand(self, graph, action, data):
        if action == 'union':
            return self.union(graph, data['members'])
        call = replace(self.call, action=action, data=data)

        walk = None

        def base(key):
            nonlocal walk
            if walk is None:
                walk = relations.query(call)
            leaf = relational.source(walk, key)
            return graph.atom(leaf.predicate, leaf.roles, leaf, located=leaf.located)

        def table(value):
            if value in relational.CATALOG:
                return base(value)
            ref = cq.reference(value)
            if ref.locator or ref.address[1:3] != self.origin:
                raise Problem(*INVALID)
            if ref.kind in ('D', 'M'):
                return base(ref)
            return self.dependency(graph, ref.address)

        if action != 'ask':
            def records():
                for i, (row, path) in enumerate(self.iterate(action, data)):
                    yield -i, list(row.values()), dict(sources=path)
            fields = {name: kind for name, (kind, _) in SEARCHES[action][2].items()}
            graph.head = graph.atom(encode([action, data]).decode(), fields, records, located=action == 'mentions')
            return graph

        def literal(value):
            if isinstance(value, str) and value.startswith('\0{Q:'):
                return references.resolve(call.db, cq.reference(value)).wire().decode()
            return value

        literals, groups = relations.bind(data)
        head = graph.select(cq.parse(data['sql']), table)
        graph.tests = [(literal(a), literal(b), part) for a, b, part in graph.tests]
        graph.comparisons = [(literal(a), op, literal(b), kind) for a, op, b, kind in graph.comparisons]
        if graph.aggregate:
            # Bindings constrain the resulting answers, never the input to a count.
            graph.head = head
            self.program.append(graph)
            outer = cq.Query(self.origin, graph.key)
            head = outer.include(len(self.program) - 1, graph)
            indices = dict(zip(graph.head.values(), head.values()))
            outer.order = [(indices[i], direction) for i, direction in graph.order]
            outer.top = graph.top
            graph.order, graph.top = [], None
            graph = outer
        for pair in literals:
            name, value = pair['name'], pair['value']
            if name not in head:
                raise Problem(*INVALID)
            if not value.startswith('\0'):
                value = statements.scalar(value).literal
            graph.compare(head[name], literal(value), fill=True)
        for address, pairs in groups.items():
            upstream = self.dependency(graph, address)
            for name, role in pairs:
                if role not in upstream or name not in head:
                    raise Problem(*INVALID)
                graph.compare(head[name], upstream[role], fill=True)
        graph.head = head
        return graph

    def iterate(self, action, data):
        _, reader, fields = SEARCHES[action]
        sub = replace(self.call, action=action, data=data | dict(before=0))
        if action == 'mentions':
            for source, path in reader(sub):
                yield {'原件': source}, path
            return
        while True:
            page = reader(sub)
            yield from relational.facts(self.origin, fields, page['items'])
            if not page['next_before']:
                break
            sub.data['before'] = page['next_before']

    def answers(self):
        data = self.call.data
        key, selected = data['question_id'], data.get('role')
        key = canonical(self.call.db, key)
        registered = self.call.db.execute('SELECT 1 FROM questions WHERE question_id=?', (key,)).fetchone()
        action, args = self.resolve(key)
        graph = self.build(action, args, key)
        roles = graph.schema()
        if selected and selected not in roles:
            raise Problem(*INVALID)
        result = dict(question_id=key, registered=bool(registered), definition=self.definitions[key], roles=list(roles), items=[], next_before=None,
                      columns=relations.describe(roles))
        if data.get('describe_only') or data.get('evidence'):
            result['outline'] = [q.outline() for q in self.program]
        if data.get('describe_only'):
            return result
        if action in ('ask', 'union'):
            program = self.execute()
            head = program[-1].head
            return result | relational.evaluate(self.call, program, {selected: head[selected]} if selected else head)
        seen = set()
        offset = 0
        observation = relational.Fingerprint(self.call) if self.call.action == 'wait-query' else None
        for row, path in self.iterate(action, args):
            if selected or action == 'mentions':
                value = row[selected or '原件']
                if value in seen:
                    continue
                seen.add(value)
                if selected:
                    row = {selected: value}
            offset += 1
            if observation:
                observation.add([dict(name=k, value=v.wire().decode()) for k, v in row.items()])
                continue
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
        return observation.result() if observation else result


def observe(call, _):
    data = call.data
    data['before'] = 0
    result = query(call)
    return dict(member_id=call.actor, state=result['state'], count=result['count'],
                status='timeout' if result['state'] == data.get('state') else 'changed')

def query(call):
    if call.action == 'question':
        export = call.data.get('with_source')
        result = load(call.db, call.data['question_id'], call.actor,
                      dependencies=export or call.data.get('with_dependencies'))
        if export:
            source = module_source([*result['dependencies'], result['definition']])
            result['source'] = source
            if not call.data.get('with_dependencies'):
                del result['dependencies']
        return result
    try:
        if call.action == 'search':
            return shelf(call)
        return Snapshot(call).answers()
    except RecursionError:
        raise Problem(*cq.LIMIT) from None
