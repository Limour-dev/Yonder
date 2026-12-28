"""Named roles over existing guild records and attributed, audience-scoped statements."""
import json

from . import mentions, originals, references, statements
from .parameters import page_size
from .store import Problem


PUBLISHED, MENTIONED, REVISED = 1, 2, 3
MAX_ID = (1 << 63) - 1


def describe(info):
    return dict(relation_id=info['relation_id'], creator_id=info['creator'], title=info['title'],
                roles=[dict(name=k, kind=v) for k, v in info['roles'].items()])


def bind(info, pairs, *, writing=False):
    values = {}
    for pair in pairs:
        name = pair['name']
        source = info['relation_id'] == MENTIONED and name == '出处' and not writing
        value = pair['value']
        ref = mentions.parse(value, source=source) if value.startswith('\0') else statements.scalar(value)
        if name in values or not statements.accepts(info['roles'], name, ref):
            raise Problem(*statements.INVALID)
        values[name] = ref
    if writing and (info['creator'] is None or values.keys() != info['roles'].keys()):
        raise Problem(*statements.INVALID)
    return values


def assertion(db, key):
    row = db.execute('''SELECT assertion_id,actor author_id,created_at written_at,statement
                        FROM assertions JOIN events ON id=assertion_id WHERE assertion_id=?''', (key,)).fetchone()
    if not row:
        raise Problem('not_found', 'check the assertion address', 404)
    return dict(row)


def mutate(call, event):
    db, data = call.db, call.data
    if call.action == 'define-relation':
        roles = {r['name']: r['kind'] for r in data['roles']}
        if len(roles) != len(data['roles']) or not all(name.isidentifier() for name in roles):
            raise Problem('invalid_fields', 'give each role a distinct identifier')
        db.execute('INSERT INTO relations VALUES(?,?,?,?)', (event, call.actor, data['title'], json.dumps(roles)))
        return event, dict(relation_id=event)
    if call.action == 'withdraw-assertion':
        key = data['assertion_id']
        if assertion(db, key)['author_id'] != call.actor:
            raise Problem('forbidden', 'only the author may withdraw a claim', 403)
        db.execute('DELETE FROM assertions WHERE assertion_id=?', (key,))
        db.execute('DELETE FROM original_references WHERE event_id=?', (key,))
        return key, dict(assertion_id=key)
    info = statements.definition(db, data['relation_id'])
    bindings = bind(info, data['bindings'], writing=True)
    origin = call.guild['node_id'], call.guild['guild_id']
    head = mentions.frame(origin, 'K', data['relation_id'])
    text = head + '（' + '，'.join(name + '：' + bindings[name].wire().decode() for name in info['roles']) + '）'
    if evidence := data.get('evidence'):
        text += '\n' + mentions.parse(evidence).wire().decode()
    references.check(call, text)
    db.execute('INSERT INTO assertions VALUES(?,?)', (event, originals.compact(db, event, text)))
    return event, dict(assertion_id=event)


class Walk:
    def __init__(self, call, anchors):
        self.db = call.db
        self.origin = call.guild['node_id'], call.guild['guild_id']
        self.scope = (mentions.audience(call, self.origin, anchors)
                      if call.data.get('scope') or anchors else ('G', self.origin[1]))
        self.sql, self.params = mentions.sources(call, *self.scope)
        self.single = self.scope[1] if self.scope[0] in ('D', 'F') else None
        if self.single and not self.visible(self.single):
            raise Problem('not_found', 'check the original and your access', 404)

    def visible(self, event):
        if not self.single or event == self.single:
            return self.db.execute(self.sql, self.params | dict(event=event)).fetchone()

    def local(self, kind, key):
        return references.Reference((kind, *self.origin, key), None)

    def books(self, relation, wanted, ceiling):
        if self.scope[0] not in ('G', 'D'):
            return
        sql = 'SELECT a.article_id,author,published_at*1000,'
        if relation == PUBLISHED:
            sql += 'NULL FROM articles a'
            fields = {'作者': 'author', '文献': 'a.article_id'}
        else:
            sql += 'source_id FROM articles a JOIN article_relations USING(article_id)'
            fields = {'原文献': 'source_id', '新文献': 'a.article_id'}
        sql += ' WHERE a.article_id<=?'
        params = [ceiling]
        if self.single:
            sql += ' AND a.article_id=?'
            params.append(self.single)
        for key, ref in wanted.items():
            if ref.address[1:3] != self.origin or ref.locator:
                return
            sql += ' AND ' + fields[key] + '=?'
            params.append(ref.address[3])
        sql += ' ORDER BY a.article_id DESC'
        if relation == REVISED:
            sql += ',position'
        for book, author, at, parent in self.db.execute(sql, params):
            doc = self.local('D', book)
            pairs = ({'作者': self.local('U', author), '文献': doc} if relation == PUBLISHED else
                     {'新文献': doc, '原文献': self.local('D', parent)})
            yield book, pairs, dict(source=doc, author_id=author, written_at=at, source_kind='article')

    def records(self, relation, wanted, ceiling):
        if relation in (PUBLISHED, REVISED):
            yield from self.books(relation, wanted, ceiling)
            return
        if relation == MENTIONED:
            yield from self.links(wanted, ceiling)
            return
        if relation in statements.BUILTINS:
            _, roles, sql = statements.BUILTINS[relation]
            if self.scope[0] not in ('G', 'R', 'S'):
                return
            params = dict(room=None, space=None, floor=None) | self.params
            for event, *values in self.db.execute(sql, params):
                if event > ceiling:
                    continue
                pairs = {name: statements.Scalar('text', "'" + v.replace("'", "''") + "'") if kind == 'text'
                         else self.local(kind, v) for (name, kind), v in zip(roles.items(), values, strict=True)}
                if any(pairs.get(name) != v for name, v in wanted.items()):
                    continue
                # The very same predicates as the underlying original, including
                # the current board, membership floor and withdrawn messages.
                if row := self.visible(event):
                    yield event, pairs, dict(source=self.local(row['code'], row['ref']), author_id=row['author_id'],
                                              written_at=row['written_at'], source_kind=row['kind'], occurrence=tuple(values))
            return
        sql = 'SELECT event_id,offset,bindings FROM claims WHERE '
        args = []
        if address := next((v.address for v in wanted.values() if isinstance(v, references.Reference)), None):
            sql += f'event_id IN (SELECT event_id FROM mentions WHERE {references.TARGET}) AND '
            args.extend(address)
        sql += 'relation_id=? AND event_id<=?'
        args.extend((relation, ceiling))
        if self.single:
            sql += ' AND event_id=?'
            args.append(self.single)
        for event, offset, bindings in self.db.execute(sql + ' ORDER BY event_id DESC,offset', args):
            row = self.visible(event)
            if not row:
                continue
            parts = self.db.execute('''SELECT b.key,kind,node_id,guild_id,object_id,coalesce(paragraph,selection)
                FROM json_each(?) b JOIN mentions m ON m.event_id=? AND m.offset=b.value WHERE b.type='integer' ''', (bindings, event))
            values = {name: references.resolve(self.db, references.Reference((kind, n, g, i), loc)) for name, kind, n, g, i, loc in parts}
            values.update((k, statements.scalar(v)) for k, v in json.loads(bindings).items() if isinstance(v, str))
            if all(values.get(k) == v if isinstance(v, statements.Scalar) else references.matches(values.get(k), v)
                   for k, v in wanted.items()):
                yield event, values, self.proof(event, row, offset, None)

    def proof(self, event, row, offset, note):
        number = None
        if offset is not None:
            number, _, _ = mentions.location(self.db, event, row['code'], offset)
        result = dict(source=references.Reference((row['code'], *self.origin, row['ref']), number),
                      author_id=row['author_id'], written_at=row['written_at'], source_kind=row['kind'])
        result['occurrence'] = offset if offset is not None else f'n{note}'
        if note is not None:
            result['note_number'] = note
        return result

    def links(self, wanted, ceiling):
        target, source = wanted.get('目标'), wanted.get('出处')
        if source and source.address[1:3] != self.origin:
            return
        if source and source.address[0] in 'DFMA':
            key = source.address[3]
            events = [key] if key <= ceiling else []
        elif target:
            events = mentions.candidates(self.db, target, ceiling, self.single)
        elif self.single:
            events = [self.single] if self.single <= ceiling else []
        elif source:
            # An edited profile or issue has a stable source but a different current event.
            sql = {
                'U': 'SELECT bio_id FROM profiles WHERE member_id=?',
                'I': 'SELECT revision_id FROM issues WHERE issue_id=?',
                'H': 'SELECT revision_id FROM clauses WHERE clause_id=?',
                'V': '''SELECT promise_id FROM promises WHERE promise_id=?1 UNION ALL
                        SELECT completion_id FROM promises WHERE promise_id=?1''',
                'L': '''SELECT poll_id FROM polls WHERE poll_id=?1 UNION ALL
                        SELECT event_id FROM poll_votes WHERE poll_id=?1''',
            }.get(source.address[0])
            if not sql:
                return
            events = (e for e, in self.db.execute(sql + ' ORDER BY 1 DESC', (source.address[3],)) if e and e <= ceiling)
        else:
            events = (e for e, in self.db.execute('SELECT DISTINCT event_id FROM mentions WHERE event_id<=? ORDER BY event_id DESC', (ceiling,)))
        for event in events:
            row = self.visible(event)
            if not row or source and self.local(row['code'], row['ref']).address != source.address:
                continue
            for offset, note, ref, _ in mentions.positions(self.db, event, {target} if target else None):
                proof = self.proof(event, row, offset, note)
                at = proof['source']
                if source is None or references.matches(at, source):
                    yield event, {'出处': at, '目标': ref}, proof


def discover(call):
    data = call.data
    focus = mentions.parse(data['focus'], source=True) if 'focus' in data else None
    focus = references.resolve(call.db, focus)
    ceiling = data['before'] or MAX_ID
    if not focus:
        page = call.page(call.db, f'SELECT * FROM {statements.catalog()} WHERE relation_id<? ORDER BY relation_id DESC LIMIT ?',
                         (ceiling,), cursor='relation_id')
        page['items'] = [describe(row | dict(roles=json.loads(row['roles']))) for row in page['items']]
        return page
    walk = Walk(call, [focus])
    candidates = call.db.execute(f'''SELECT relation_id FROM {statements.catalog()} WHERE relation_id<?5 AND (creator IS NULL OR
        relation_id IN (SELECT relation_id FROM claims WHERE event_id IN (SELECT event_id FROM mentions
        WHERE {references.TARGET}))) ORDER BY relation_id DESC''', (*focus.address, ceiling))
    page = dict(focus=focus.wire().decode(), scope=mentions.frame(walk.origin, *walk.scope), items=[], next_before=None)
    for key, in candidates:
        info = statements.definition(call.db, key)
        roles = [name for name in info['roles'] if statements.accepts(info['roles'], name, focus)
                 and next(walk.records(key, {name: focus}, MAX_ID), None)]
        if roles:
            if len(page['items']) == page_size(data):
                page['next_before'] = page['items'][-1]['relation_id']
                break
            page['items'].append(describe(info) | dict(occupied=roles))
    return page


def scope(call, key, wanted):
    # The source, not what it mentions, determines where we read.
    source = wanted.get('出处') if key == MENTIONED else None
    return Walk(call, [source] if source else [v for v in wanted.values() if isinstance(v, references.Reference)])


def query(call):
    data = call.data
    if call.action == 'relations':
        return discover(call)
    if call.action == 'assertion':
        item = assertion(call.db, data['assertion_id'])
        item['statement'] = references.render(call.db, item['assertion_id'], 0, item['statement'])
        return item
    return describe(statements.definition(call.db, data['relation_id']))
