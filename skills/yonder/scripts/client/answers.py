"""Interpret one reader's results, including joins and projections that must stay here."""
from contextlib import closing
from dataclasses import dataclass
import json
import sqlite3

from . import text_refs
from .addresses import Address, address_in
from .api_generated import PAGE_LIMIT
from .cli_request import InvalidRequest
from .common import encode, hex_id
from .question import INVALID, TABLES, frames


FIELDS = {
    # Port names below name fields in the source response. Local tables are
    # already rows of bindings, with their own typed schemas.
    'mentions': {'原件': 'source'}, 'relations': {'关系': 'relation_id'},
    'search': {'文献': 'article_id', '作者': 'author'}, 'people': {'居民': 'member_id'},
    'article-relations': {'新文献': 'article_id', '原文献': 'original', '作者': 'author'},
    'issues': {'告示': 'issue_id'}, 'clauses': {'条款': 'clause_id'}, 'promises': {'承诺': 'promise_id'},
    'messages': {'信件': 'message_id', '发件人': 'sender'}, 'space-messages': {'留言': 'message_id', '发言人': 'sender'},
    'drafts': {'手稿': 'draft_id', '作者': 'author_id'}, 'spaces': {'空间': 'space_id'},
    'article-watches': {'文献': 'article_id'}, 'revision-updates': {'文献': 'revision_id'},
    'polls': {'提案': 'poll_id'}, 'space-polls': {'提案': 'poll_id'}, 'my-polls': {'提案': 'poll_id'},
    'inbox': {'会话': 'room_id'}, 'pending-mail': {'会话': 'room_id'}, 'records': {'履历': 'record_id'},
    'history': {'流水': 'event_id'}, 'invites': {'请帖': 'invite_id'}, 'reports': {'举报': 'report_id'},
    'space-offers': {'邀请': 'offer_id'}, 'restrictions': {'裁定': 'ruling_id'},
}

SELECTIONS = {
    'search': {'draft_id': '追溯到手稿', 'keyword': '关键词', 'mine': '仅本人'},
    'drafts': {'space_id': '空间', 'parent_draft_id': '续写自', 'cited_draft_id': '引用了',
               'keyword': '关键词', 'shared': '单独分享给我'},
    'article-relations': {'article_id': '原文献'},
    'people': {'keyword': '关键词', 'skill': '技能'},
}


def domain_roles(action, filters):
    # A list of skill tags does not contain residents, even on an empty page.
    return [] if filters.get('tags_only') else list(FIELDS.get(action, {}))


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
        if self.action in TABLES:
            return list(TABLES[self.action])
        return domain_roles(self.action, self.filters)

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

    def selection(self):
        """The reader's route to the page, not a claim of direct ancestry about each work."""
        for key, name in SELECTIONS[self.action].items():
            if key in self.filters:
                value = self.field(self.filters, key) if key.endswith('_id') else self.filters[key]
                yield dict(name=name, value=value)

    def label(self, key, role=''):
        action, data, result = self.action, self.filters, self.result
        address = Address(*self.origin, 'Q', int(key, 16))
        result.update(question_id=key, answer_roles=role_refs(address, self.roles))
        if action in ('find', 'ask', *TABLES):
            result['conditions'] = data.get('bindings', [])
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
            while True:
                status, page = reader.fetch(action, query)
                if status != 200:
                    return status, page
                answers = AnswerPage(reader.origin, action, query, page)
                if any(role not in answers.roles for _, role in pairs):
                    raise InvalidRequest(*INVALID)
                for answer in answers.rows():
                    values = tuple(answer.values[role] for _, role in pairs)
                    if all(values):
                        insert(values, answer.path)
                if not page.get('next_before'):
                    break
                query['before'] = page['next_before']
        query = data | dict(bindings=literals, page_size=PAGE_LIMIT)
        skip = query.pop('before', 0)
        limit = data.get('page_size', PAGE_LIMIT)
        items = []
        while True:
            status, page = reader.send(reader.member, 'find', query, '')
            if status != 200:
                return status, page
            page.pop('outline', None)  # The public leaf alone is not this private intersection.
            if not names <= {r['name'] for r in page['relation']['roles']}:
                raise InvalidRequest(*INVALID)
            for item in page['items']:
                fact = {pair['name']: pair['value'] for pair in item['bindings']}
                paths = tests.witnesses(fact)
                if not paths:
                    continue
                if skip:
                    skip -= 1
                    continue
                if len(items) == limit:
                    return 200, page | dict(items=items, next_before=data.get('before', 0) + limit)
                paths.append(item.get('witnesses', ()))
                item['witnesses'] = list(dict.fromkeys(ref for path in paths for ref in path))
                items.append(item)
            if not page.get('next_before'):
                return 200, page | dict(items=items, next_before=None)
            query['before'] = page['next_before']


def project(reader, action, data, role, skip):
    # Deduplicate across page boundaries, not just in the page being displayed.
    limit = data.get('page_size', 5)
    query, items = data | dict(page_size=PAGE_LIMIT), []
    with closing(sqlite3.connect(':memory:')) as seen:
        seen.execute('CREATE TABLE projected (value TEXT PRIMARY KEY) WITHOUT ROWID')
        while True:
            status, page = reader.fetch(action, query)
            if status != 200:
                return status, page
            answers = AnswerPage(reader.origin, action, data, page)
            if role not in answers.roles:
                raise InvalidRequest(*INVALID)
            for answer in answers.rows():
                value = answer.values[role]
                if not value or not seen.execute('INSERT OR IGNORE INTO projected VALUES (?)', (value,)).rowcount:
                    continue
                if seen.total_changes <= skip:
                    continue
                if len(items) == limit:
                    return 200, page | dict(items=items, next_before=skip + limit)
                items.append(answer.record(role))
            if not page.get('next_before'):
                return 200, page | dict(items=items, next_before=None)
            query['before'] = page['next_before']
