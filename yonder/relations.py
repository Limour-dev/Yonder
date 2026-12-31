"""Named roles over existing guild records and attributed, audience-scoped statements."""
import json

from . import mentions, originals, references, statements
from .parameters import page_size
from .statements import MENTIONED, PUBLISHED, REVISED
from .store import Problem


MAX_ID = (1 << 63) - 1


def describe(info):
    return dict(relation_id=info['relation_id'], kind=info['kind'], creator_id=info['creator'], title=info['title'],
                roles=[dict(name=k, kind=v) for k, v in info['roles'].items()])


def bind(key, pairs, *, writing=False):
    values = {}
    for pair in pairs:
        name = pair['name']
        source = key == MENTIONED and name == '出处' and not writing
        value = pair['value']
        ref = mentions.parse(value, source=source) if value.startswith('\0') else statements.scalar(value)
        if name in values:
            raise Problem(*statements.INVALID)
        values[name] = ref
    return values


def validate_bindings(info, values, *, writing=False):
    if not all(statements.accepts(info['roles'], name, ref) for name, ref in values.items()):
        raise Problem(*statements.INVALID)
    if writing and (info['creator'] is None or values.keys() != info['roles'].keys()):
        raise Problem(*statements.INVALID)


def assertion(db, key):
    row = db.execute('''SELECT assertion_id,actor author_id,created_at written_at,statement
                        FROM assertions JOIN events ON id=assertion_id WHERE assertion_id=?''', (key,)).fetchone()
    if not row:
        raise Problem('not_found', 'check the assertion address', 404)
    return dict(row)


def mutate(call, event):
    db, data = call.db, call.data
    if call.action == 'define-relation':
        roles = statements.role_map(data['roles'])
        db.execute('INSERT INTO relations VALUES(?,?,?,?)', (event, call.actor, data['title'], json.dumps(roles)))
        return event, dict(relation_id=event)
    info = Walk(call, []).definition(data['relation_id'])
    values = bind(data['relation_id'], data['bindings'], writing=True)
    validate_bindings(info, values, writing=True)
    origin = call.guild['node_id'], call.guild['guild_id']
    head = mentions.frame(origin, info['kind'], data['relation_id'])
    text = head + '（' + '，'.join(name + '：' + values[name].wire().decode() for name in info['roles']) + '）'
    if evidence := data.get('evidence'):
        text += '\n' + mentions.parse(evidence).wire().decode()
    references.check(call, text)
    db.execute('INSERT INTO assertions VALUES(?,?)', (event, originals.compact(db, event, text)))
    return event, dict(assertion_id=event)


class Walk:
    def __init__(self, call, anchors):
        self.db = call.db
        self.origin = call.guild['node_id'], call.guild['guild_id']
        self.scope = mentions.audience(call, self.origin, anchors)
        self.sources = mentions.sources(call, *self.scope)
        if self.sources.single and not self.sources.visible(self.sources.single):
            raise Problem('not_found', 'check the original and your access', 404)
        self.catalog, self.params = statements.catalog(self.db, self.sources)

    def definition(self, key, kind=None):
        row = self.db.execute(f'SELECT * FROM {self.catalog} WHERE relation_id=?', (*self.params, key)).fetchone()
        if not row or kind and kind != row['kind']:
            raise Problem('not_found', 'check the definition address and scope', 404)
        return statements.unpack(row)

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
        if self.sources.single:
            sql += ' AND a.article_id=?'
            params.append(self.sources.single)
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

    def records(self, relation, wanted, ceiling, *, position=None):
        if relation in (PUBLISHED, REVISED):
            yield from self.books(relation, wanted, ceiling)
            return
        if relation == MENTIONED:
            yield from self.links(wanted, ceiling)
            return
        if spec := statements.BUILTINS.get(relation):
            if self.scope[0] not in ('G', 'R', 'S'):
                return
            params = dict(room=None, membership=None, actor=None, space=None, now=None) | self.sources.params
            for event, *values in self.db.execute(spec.sql, params):
                if event > ceiling:
                    continue
                pairs = {name: statements.Scalar('text', "'" + v.replace("'", "''") + "'") if kind == 'text'
                         else self.local(kind, v) for (name, kind), v in zip(spec.roles.items(), values, strict=True)}
                if any(pairs.get(name) != v for name, v in wanted.items()):
                    continue
                # The very same predicates as the underlying original, including
                # the current board, uninterrupted membership and message retention.
                if row := self.sources.visible(event):
                    yield event, pairs, dict(source=self.local(row['code'], row['ref']), author_id=row['author_id'],
                                              written_at=row['written_at'], source_kind=row['kind'], occurrence=tuple(values))
            return
        sql = 'SELECT event_id,offset,bindings FROM text_claims WHERE '
        args = []
        if address := next((v.address for v in wanted.values() if isinstance(v, references.Reference)), None):
            sql += f'event_id IN (SELECT event_id FROM mentions WHERE {references.TARGET}) AND '
            args.extend(address)
        sql += 'relation_id=? AND event_id<=?'
        args.extend((relation, ceiling))
        if self.sources.single:
            sql += ' AND event_id=?'
            args.append(self.sources.single)
        if position is not None:
            sql += ' AND event_id=? AND offset=?'
            args.extend(position)
        for event, offset, bindings in self.db.execute(sql + ' ORDER BY event_id DESC,offset', args):
            row = self.sources.visible(event)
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
            locate = mentions.location(self.db, event, row['code'])
            number = locate(offset).number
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
            events = mentions.candidates(self.db, target, ceiling, self.sources.single)
        elif self.sources.single:
            events = [self.sources.single] if self.sources.single <= ceiling else []
        elif source:
            # An edited profile or issue has a stable source but a different current event.
            sql = {
                'U': 'SELECT bio_id FROM profiles WHERE member_id=?',
                'z': 'SELECT bio_id FROM descriptions JOIN objects ON id=subject_id WHERE subject_id=?',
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
            row = self.sources.visible(event)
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
    walk = Walk(call, [focus] if focus else [])
    if not focus:
        page = call.page(call.db, f'SELECT * FROM {walk.catalog} WHERE relation_id<? ORDER BY relation_id DESC LIMIT ?',
                         (*walk.params, ceiling), cursor='relation_id')
        page['items'] = [describe(statements.unpack(row)) for row in page['items']]
        return page
    candidates = call.db.execute(f'''WITH used AS (SELECT relation_id FROM text_claims WHERE event_id IN
        (SELECT event_id FROM mentions WHERE {references.TARGET}))
        SELECT * FROM {walk.catalog} WHERE relation_id<? AND (creator IS NULL OR relation_id IN used)
        ORDER BY relation_id DESC''', (*focus.address, *walk.params, ceiling))
    page = dict(focus=focus.wire().decode(), scope=mentions.frame(walk.origin, *walk.scope), items=[], next_before=None)
    for row in candidates:
        info = statements.unpack(row)
        key = info['relation_id']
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
        event = item['assertion_id']
        item['statement'] = {'faded': True} if originals.faded(call.db, event) else references.render(call.db, event, 0, item['statement'])
        return item
    return describe(Walk(call, []).definition(data['relation_id']))
