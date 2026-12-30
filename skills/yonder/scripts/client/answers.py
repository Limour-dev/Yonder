"""Interpret one reader's results, including joins and projections that must stay here."""
from contextlib import closing
from dataclasses import dataclass
import json
import sqlite3

from . import text_refs
from .addresses import Address, TYPE, WrongOrigin, address_in, origin_of
from .api_generated import PAGE_LIMIT, SEARCHES
from .cli_request import InvalidRequest
from .common import encode, hex_id
from .question import INVALID, TABLES, frames


FIELDS = {
    **{action: {name: field for name, _, field in roles} for action, roles in SEARCHES.items()},
    'messages': {'信件': 'message_id', '发件人': 'sender'}, 'space-messages': {'留言': 'message_id', '发言人': 'sender'},
    'drafts': {'手稿': 'draft_id', '作者': 'author_id'}, 'spaces': {'空间': 'space_id'},
    'article-watches': {'文献': 'article_id'}, 'revision-updates': {'文献': 'revision_id'},
    'polls': {'提案': 'poll_id'}, 'space-polls': {'提案': 'poll_id'}, 'my-polls': {'提案': 'poll_id'},
    'inbox': {'会话': 'room_id'}, 'pending-mail': {'会话': 'room_id'}, 'records': {'履历': 'record_id'},
    'history': {'流水': 'event_id'}, 'invites': {'请帖': 'invite_id'}, 'reports': {'举报': 'report_id'},
    'space-offers': {'邀请': 'offer_id'}, 'restrictions': {'裁定': 'ruling_id'},
}

SELECTIONS = {
    'search': {'draft_id': '追溯到手稿', 'keyword': '关键词', 'mine': '仅本人', 'method_inputs': '问法所需类型'},
    'drafts': {'space_id': '空间', 'parent_draft_id': '续写自', 'cited_draft_id': '引用了',
               'keyword': '关键词', 'shared': '单独分享给我'},
    'article-relations': {'article_id': '原文献'},
    'people': {'keyword': '关键词', 'skill': '技能'},
}


def domain_columns(action, filters):
    if action == 'common':
        return {'共同': filters['kind']}
    if action in TABLES:
        return TABLES[action]
    if filters.get('tags_only'):
        return {}
    if action in SEARCHES:
        return {name: kind for name, kind, _ in SEARCHES[action]}
    return {name: TYPE[field] for name, field in FIELDS.get(action, {}).items()}


def role_refs(address, roles):
    return [address.frame(':' + name) for name in roles]


@dataclass(frozen=True)
class Answer:
    """Roles that occurred together, and one path back to the originals."""
    values: dict
    source: str
    witnesses: tuple = ()

    @property
    def path(self):
        return tuple(dict.fromkeys((self.source, *self.witnesses)))

    def record(self, role=''):
        row = dict(source=self.source)
        if role:
            row['value'] = self.values[role]
        else:
            row['bindings'] = [dict(name=k, value=v) for k, v in self.values.items()]
        if others := self.path[1:]:
            row['witnesses'] = list(others)
        return row


@dataclass
class AnswerPage:
    """The same roles serve a projection, a private join and a future observation."""
    origin: tuple
    action: str
    filters: dict
    result: dict

    @property
    def roles(self):
        if 'roles' in self.result:  # A projected reply still names the whole question.
            return self.result['roles']
        if 'columns' in self.result:
            return [col['name'] for col in self.result['columns']]
        if self.action == 'find':
            return [r['name'] for r in self.result['relation']['roles']]
        return list(domain_columns(self.action, self.filters))

    def field(self, item, field):
        if field == 'source':
            return item[field]
        if field == 'original':
            field, item = 'article_id', self.filters
        address = address_in(self.origin, item, field)
        return address.frame() if address else None

    def rows(self):
        for item in self.result['items']:
            if self.action in ('find', 'ask', *TABLES):
                values = {p['name']: p['value'] for p in item['bindings']}
                source = item['source']
            else:
                values = {name: self.field(item, field) for name, field in FIELDS[self.action].items()}
                source = item.get('source') or next(iter(values.values()))
            yield Answer(values, source, tuple(item.get('witnesses', ())))

    def projected(self, role, seen):
        """Keep one path to each value, even when it occurs on several source pages."""
        if role not in self.roles:
            raise InvalidRequest(*INVALID)
        for answer in self.rows():
            value = answer.values[role]
            if value and value not in seen:
                seen.add(value)
                yield answer.record(role)

    def selection(self):
        """The reader's route to the page, not a claim of direct ancestry about each work."""
        for key, name in SELECTIONS[self.action].items():
            if key in self.filters:
                value = self.field(self.filters, key) if key.endswith('_id') else self.filters[key]
                if key == 'method_inputs':
                    value = '、'.join(value)
                yield dict(name=name, value=value)

    def label(self, key, role=''):
        action, data, result = self.action, self.filters, self.result
        address = Address(*self.origin, 'Q', int(key, 16))
        result.update(question_id=key, answer_roles=role_refs(address, self.roles))
        if action in ('find', 'ask', *TABLES):
            result['conditions'] = data.get('bindings', [])
            if action in ('directions', 'bridges', 'common'):
                refs = data.get('inputs') or [data[k] for k in ('focus', 'other') if k in data]
                result['conditions'] = [dict(name='沿着', value=v) for v in refs] + result['conditions']
        elif action in SELECTIONS and (role or action != 'article-relations'):
            # The full revision page already opens with the original and its author.
            result['conditions'] = list(self.selection())
        if role:
            result['projection'] = address.frame(':' + role)
            if action == 'mentions':
                result['conditions'] = [dict(name='提及', value=v) for v in data['targets']]
            elif action == 'relations' and 'focus' in data:
                result['conditions'] = [dict(name='原件', value=data['focus'])]


class LocalConditions:
    """Private leaf relations live only for this command, never at the guild."""
    def __init__(self, db):
        self.db = db
        self.sources = []
        self.roles = []
        self.conditions = []

    def relation(self, pairs):
        table = f'q{len(self.sources)}'
        self.sources.append(table)
        cols = []
        for index, (role, _) in enumerate(pairs):
            cols.append(f'v{index}')
            self.roles.append(role)
            self.conditions.append(f'{table}.v{index} IN (?,?)')
        keys = ','.join(cols)
        self.db.execute(f'CREATE TABLE {table} ({keys}, path, PRIMARY KEY({keys})) WITHOUT ROWID')
        marks = ','.join('?' for _ in range(len(cols) + 1))

        def insert(values, path):
            self.db.execute(f'INSERT OR IGNORE INTO {table} VALUES ({marks})', (*values, encode(path)))
        return insert

    def witnesses(self, fact):
        params = []
        for role in self.roles:
            value = fact[role]
            match = text_refs.FRAME.fullmatch(value)
            params.extend([value, f'\0{{{match[1]}}}' if match and match[2] else value])
        paths = ','.join(t + '.path' for t in self.sources)
        sql = f"SELECT {paths} FROM {','.join(self.sources)} WHERE " + ' AND '.join(self.conditions) + ' LIMIT 1'
        row = self.db.execute(sql, params).fetchone()
        return [json.loads(v) for v in row] if row else None


def pages(origin, fetch, query):
    """Follow one source's cursors. Even a page with no matches belongs to that source."""
    seen = set()
    key = None
    while True:
        status, page = fetch(query)
        if status != 200:
            yield status, page
            return
        if origin_of(page) != origin:
            raise WrongOrigin
        if seen and page.get('question_id') != key:
            raise InvalidRequest(*INVALID)
        key = page.get('question_id')
        before = page.get('next_before')
        if before:
            cursor = encode(before)
            if cursor in seen or before == query.get('before'):
                raise InvalidRequest('invalid_page', '续页位置没有前进，未能读完。')
            seen.add(cursor)
        yield status, page
        if not before:
            return
        query = query | dict(before=before)


def collect(source, all_pages):
    result = None
    for status, page in source:
        if status != 200 or not all_pages:
            return status, page
        if result is None:
            result = page
        else:
            result['items'].extend(page['items'])
            result['next_before'] = page.get('next_before')
    return 200, result


def select(source, origin, action, data, role, all_pages):
    """Skip and count only after the private selection and projection, never at the guild."""
    start = data.get('before') or 0
    limit = None if all_pages else data.get('page_size', 5)
    items, seen = [], set()
    skip = start
    with closing(source):
        for status, page in source:
            if status != 200:
                return status, page
            if action in TABLES and not role:
                page['columns'] = [dict(name=k, kind=v) for k, v in domain_columns(action, data).items()]
            rows = page['items']
            if role:
                rows = AnswerPage(origin, action, data, page).projected(role, seen)
            for row in rows:
                if skip:
                    skip -= 1
                elif len(items) == limit:
                    return 200, page | dict(items=items, next_before=start + limit)
                else:
                    items.append(row)
    return 200, page | dict(items=items, next_before=None)


def common(reader, data):
    """Private set intersection. Read each source independently; send no comparisons."""
    matches = None
    for address, role in frames(data['inputs']):
        if address[:2] != reader.origin:
            raise WrongOrigin
        status, reading = reader.resolve(hex_id(address.object_id))
        if status != 200:
            yield status, reading
            return
        # Reuse the projection, including its deduplication, access checks and
        # witnesses. A public source need only return this column, not its texts.
        options = dict(page_size=PAGE_LIMIT)
        if reading.action in ('messages', 'space-messages'):
            options['preview'] = True
        status, page = reading.collect(role, options, None, True)
        if status != 200:
            yield status, page
            return
        current = {}
        for row in page.result['items']:
            value = row['value']
            if matches is None or value in matches:
                prior = () if matches is None else matches[value]
                current[value] = (*prior, row['source'], *row.get('witnesses', ()))
        matches = current
    filters = {p['name']: p['value'] for p in data.get('bindings', ())}
    rows = (Answer({'共同': value}, path[0], path[1:]).record() for value, path in matches.items()
            if value == filters.get('共同', value))
    yield 200, dict(node_id=hex_id(reader.origin[0]), guild_id=hex_id(reader.origin[1]), items=rows)


def intersect(reader, data, deps):
    # Neither mailbox keywords nor the resulting selection may be sent to the guild.
    # Ask only for the ordinary visible facts and intersect here, one tuple per row.
    literals, groups, names = [], {}, set()
    for binding in data['bindings']:
        name = binding['name']
        if name in names:
            raise InvalidRequest(*INVALID)
        names.add(name)
        address, role = next(frames(binding), (None, None))
        if not role or hex_id(address.object_id) not in deps:
            literals.append(binding)
        else:
            groups.setdefault(hex_id(address.object_id), []).append((name, role))
    with closing(sqlite3.connect(':memory:')) as db:
        tests = LocalConditions(db)
        for key, pairs in groups.items():
            action, query = deps[key].unpack()
            query.update(page_size=PAGE_LIMIT)
            if action in ('messages', 'space-messages'):
                query['preview'] = True
            insert = tests.relation(pairs)
            for status, page in reader.pages(action, query):
                if status != 200:
                    yield status, page
                    return
                answers = AnswerPage(reader.origin, action, query, page)
                if any(role not in answers.roles for _, role in pairs):
                    raise InvalidRequest(*INVALID)
                for answer in answers.rows():
                    values = tuple(answer.values[role] for _, role in pairs)
                    if all(values):
                        insert(values, answer.path)
        query = data | dict(bindings=literals)
        for status, page in pages(reader.origin, lambda q: reader.send(reader.member, 'find', q, ''), query):
            if status != 200:
                yield status, page
                return
            # The public leaf alone is not this private question.
            page.pop('outline', None)
            page.pop('question_id', None)
            if not names <= {r['name'] for r in page['relation']['roles']}:
                raise InvalidRequest(*INVALID)
            items = []
            for item in page['items']:
                fact = {pair['name']: pair['value'] for pair in item['bindings']}
                paths = tests.witnesses(fact)
                if paths:
                    paths.append(item.get('witnesses', ()))
                    items.append(item | dict(witnesses=list(dict.fromkeys(ref for path in paths for ref in path))))
            yield 200, page | dict(items=items)
