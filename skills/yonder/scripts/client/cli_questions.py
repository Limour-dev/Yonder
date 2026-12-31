"""A reader can consult private notes or the guild. A reading obtains fresh answers."""
from functools import cached_property
import json
import sqlite3

from . import answers, brief, cli_cq, memory_client, question_exchange, relation
from .addresses import origin_of
from .api_generated import PAGE_LIMIT
from .cli_request import InvalidRequest
from .common import encode, hex_id
from .notebook import Notebook
from .question import INVALID, OPTIONS, PRIVATE, PUBLIC, TABLES, Question, application, describe, frames, local_only


class QuestionReader:
    def __init__(self, home, scope, member, send, origin):
        self.home, self.scope, self.member, self.send, self.origin = home, scope, member, send, origin
        self.notes = Notebook(home, origin, member.recipient.private_bytes_raw())

    def revisit(self, key):
        # Registration already succeeded. Maintenance must not block a letter.
        try:
            status, result = self.planned('answers', dict(question_id=key, describe_only=True))
            if status == 200:
                return result['question_id']
        except (OSError, ValueError, EOFError, sqlite3.Error):
            pass

    def planned(self, action, query, *, retry=True):
        # Definitions can now resolve to a smaller program. Cache work by graph,
        # never a program by its spelling or a reader's answers.
        simple = action == 'find' and not any(role for _, role in frames(query.get('bindings', [])))
        immediate = simple or query.get('describe_only') or query.get('evidence')
        request = query if immediate else query | dict(describe_only=True)
        status, result = self.send(self.member, action, request, '')
        if status != 200:
            return status, result
        if origin_of(result) != self.origin:
            raise brief.WrongOrigin
        outline = result.pop('outline')
        try:
            plan = cli_cq.plan(self.origin, outline, self.notes.cache)
        except (OSError, EOFError, sqlite3.Error, RecursionError, OverflowError):
            plan = cli_cq.Plan()
        if retry and question_exchange.propose_equivalence(self, result, plan):
            # The guild chose another wording. Its plan and answers may differ.
            return self.planned(action, query, retry=False)
        if not immediate:
            reductions = plan.reductions
            request = query | dict(reductions=reductions) if reductions else query
            status, result = self.send(self.member, action, request, '')
            if status != 200 and reductions and result.get('error') == 'invalid_question':
                status, result = self.send(self.member, action, query, '')
            if status != 200:
                return status, result
            if origin_of(result) != self.origin:
                raise brief.WrongOrigin
        result['mathematical_id'] = plan.mathematical_id
        result.pop('registered', None)
        return 200, result

    def resolve(self, key):
        """Consult the original once. A received Q is not a new local copy."""
        if saved := self.notes.stored(key):
            text, defaults = saved
            return 200, Reading(self, Question.verified(key, text), defaults)
        status, item = self.send(self.member, 'question', dict(question_id=key), '')
        if status != 200:
            return status, item
        question = Question.verified(item['question_id'], item['definition'])
        return 200, Reading(self, question, dict(page_size=5), remote=True)

    def inspect(self, address):
        status, reading = self.resolve(hex_id(address.object_id))
        if status != 200:
            raise InvalidRequest('unavailable', '原信或定义已不可读。')
        return reading

    def ask(self, data):
        save = data.pop('save_only', False)
        question = describe('ask', data)
        options = {k: data[k] for k in ('page_size', 'before') if k in data}
        if save:
            options['describe_only'] = True
        status, result = Reading(self, question, {}).relational(options)
        if status == 200 and save:
            result['saved_only'] = True
        return status, result

    def name(self, subject, labels):
        key = hex_id(subject.object_id)
        if subject.kind == 'K':
            status, result = self.send(self.member, 'relation', dict(relation_id=key), '')
        else:
            status, result = self.show(dict(question_id=key))
        if status != 200:
            return status, result
        columns = result.get('columns', result.get('roles'))
        if not columns:
            raise InvalidRequest(*INVALID)
        names = {col['name'] for col in columns}
        mapping = {}
        for pair in labels:
            role, _, label = pair.partition('=')
            if role not in names or role in mapping or not label.isidentifier() or label in names or label in mapping.values():
                raise InvalidRequest('invalid_fields', '按原角色名=本地名填写，不能重名。')
            mapping[role] = label
        brief.AddressBook().names(subject, adopt=mapping)
        return 200, dict(vocabulary=[dict(name=k, label=v) for k, v in mapping.items()],
                         node_id=hex_id(subject.node), guild_id=hex_id(subject.guild))

    def show(self, data):
        status, reading = self.resolve(data['question_id'])
        if status != 200:
            return status, reading
        key, action, args = reading.key, reading.action, reading.filters
        evidence = bool(data.get('evidence'))
        if evidence and action not in ('ask', 'find'):
            raise InvalidRequest(*INVALID)
        private_find = action == 'find' and not evidence and not reading.can_project_remotely()
        if action in ('ask', 'find') and not private_find:
            opts = {k: v for k, v in data.items() if k != 'question_id'} if evidence else dict(describe_only=True)
            status, result = reading.relational(opts)
            if status != 200:
                return status, result
        else:
            result = dict(question_id=key, node_id=hex_id(self.origin[0]), guild_id=hex_id(self.origin[1]))
            if private_find:
                status, info = self.send(self.member, 'relation', dict(relation_id=args['relation_id']), '')
                if status != 200:
                    return status, info
                result['columns'] = info['roles']
        if result['question_id'] != key:
            return self.show(data | dict(question_id=result['question_id']))
        result.update(expression=action, filters=args, evidence=evidence)
        if evidence:
            answers.AnswerPage(self.origin, action, args, result).label(key)
        return 200, result

    def pages(self, action, data, deps=None):
        """Source pages are internal: their cursors never count locally selected answers."""
        if action == 'find':
            if deps is None:
                deps = question_exchange.dependencies(self, frames(data.get('bindings', [])))
            if not question_exchange.public_sources(deps):
                return answers.intersect(self, data, deps)
            if deps:
                data = data | dict(questions=[q.text for q in deps.values()])

        def request(query):
            if action == 'ask':
                return self.ask(query)
            if action == 'messages' and query.get('mailbox'):
                return memory_client.mail(self.home, self.scope, self.member, self.send, query)
            if action == 'find':
                return self.planned(action, query)
            return self.send(self.member, action, query, '')

        return answers.pages(self.origin, request, data)

    def fetch(self, action, data, *, role='', all_pages=False, deps=None):
        if action == 'find' and deps is None:
            deps = question_exchange.dependencies(self, frames(data.get('bindings', [])))
        if role or action in TABLES or deps and not question_exchange.public_sources(deps):
            query = data | dict(page_size=PAGE_LIMIT)
            query.pop('before', None)
            return answers.select(self.pages(action, query, deps), self.origin, action, data, role, all_pages)
        return answers.collect(self.pages(action, data, deps), all_pages)

    def annotate(self, action, data, result, open_page):
        """A fresh search gives the reader a Q to return to."""
        question = describe(action, data, result)
        options = {k: v for k, v in data.items() if k in OPTIONS}
        self.notes.store(question.key, question.text, options)
        key = result.get('question_id', question.key)
        bookmark = open_page('question', dict(key=key, role=''))
        self.record(answers.AnswerPage(self.origin, action, data, result), key, '', options, bookmark)

    def follow_role(self, page, relation_id, name):
        """Keep the actual audience and original role, never the answer or a local label."""
        binding = dict(name=name, value=page['focus'])
        query = describe('find', dict(relation_id=relation_id, bindings=[binding]), page)
        self.notes.keep(query)
        return dict(name=name, question_id=query.key)

    def record(self, page, key, role, options, bookmark):
        action, result = page.action, page.result
        if action in ('find', 'relations'):
            definitions = result['items'] if action == 'relations' and not role else [result.get('relation')]
            for info in definitions:
                if not info or 'roles' not in info:
                    continue
                if info.get('creator_id'):
                    relation.remember(self.notes, info)
                if action == 'relations' and info.get('occupied'):
                    info['paths'] = [self.follow_role(result, info['relation_id'], name) for name in info['occupied']]
        if result.get('columns') and action in ('ask', 'find'):
            self.notes.store('columns:' + key, encode(result['columns']).decode(), {})
        page.label(key, role)
        cursor = result.get('next_before')
        bookmark.leave(dict(before=cursor, options=options) if cursor else None)


class Reading:
    """One resident opening one question. Neither defaults nor the cursor travel."""
    def __init__(self, reader, question, defaults, *, remote=False):
        self.reader, self.question = reader, question
        self.action, self.filters = question.unpack()
        self.key = question.key
        self.remote = remote
        if remote and local_only(self.action, self.filters):
            raise InvalidRequest(*INVALID)
        self.defaults = {k: v for k, v in defaults.items() if k in OPTIONS}

    @cached_property
    def sources(self):
        # Resolve prerequisite definitions once for this reading, never their answers.
        if self.action not in ('ask', 'find'):
            return {}
        return question_exchange.dependencies(self.reader, frames(self.filters), tables=self.action == 'ask')

    @cached_property
    def relation(self):
        if self.action == 'find':
            return relation.known(self.reader.notes, int(self.filters['relation_id'], 16))

    def columns(self):
        """Inspect the whole signature without evaluating the question or moving its cursor."""
        if self.action not in ('ask', 'find'):
            return answers.domain_columns(self.action, self.filters)
        if self.relation and self.relation.roles:
            return self.relation.roles
        if cached := self.reader.notes.stored('columns:' + self.key):
            columns = json.loads(cached[0])
        elif self.remote:
            # A received SELECT need not have been opened. Do not register a proof on '?'.
            status, info = self.reader.send(self.reader.member, 'answers', dict(question_id=self.key, describe_only=True), '')
            if status != 200:
                raise InvalidRequest('unavailable', '无法核对原问题的角色。')
            if origin_of(info) != self.reader.origin:
                raise brief.WrongOrigin
            columns = info['columns']
        else:
            return {}
        return {c['name']: c['kind'] for c in columns}

    def removable(self):
        """An implicit audience may depend on an original. Never widen it by omission."""
        if self.action not in ('ask', 'find'):
            return set()
        bound = self.filters.get('bindings', [])
        if self.action == 'find' and 'scope' not in self.filters and any(frames(bound, 'MFLIV')):
            return set()
        return {p['name'] for p in bound}

    def without(self, roles):
        removed = set(roles)
        if len(roles) != len(removed) or not removed <= self.removable():
            raise InvalidRequest('invalid_fields', '只能留空本题已填、且不决定查找范围的角色。')
        args = self.filters.copy()
        args['bindings'] = [p for p in args['bindings'] if p['name'] not in removed]
        if not args['bindings'] and self.action == 'ask':
            del args['bindings']
            # Undo ordinary role application, without leaving an empty wrapper behind.
            source = next(frames(args), None)
            if source and not source[1] and source[0][:2] == self.reader.origin:
                if args == {'sql': application(source[0])}:
                    return source[0]
        return self.reader.notes.keep(describe(self.action, args), columns=self.columns())

    def can_project_remotely(self):
        return not local_only(self.action, self.filters) and question_exchange.public_sources(self.sources)

    def offers_evidence(self):
        # Private intersections have local witnesses, not a guild proof to request.
        return self.action in ('ask', 'find') and (self.remote or question_exchange.public_sources(self.sources))

    def relational(self, options):
        query = dict(question_id=self.key, **options)
        if not self.remote:
            if self.action not in PUBLIC or not question_exchange.public_sources(self.sources):
                raise InvalidRequest(*PRIVATE)
            query['questions'] = [q.text for q in self.sources.values()] + [self.question.text]
        status, result = self.reader.planned('answers', query)
        if status == 200:
            actual = Question.verified(result['question_id'], result.pop('definition'))
            if result['question_id'] == self.key and actual != self.question:
                raise InvalidRequest(*INVALID)
            if options.get('role'):
                for row in result['items']:
                    row['value'] = row.pop('bindings')[0]['value']
        return status, result

    def collect(self, role, options, before, all_pages):
        if self.action == 'ask' or role and self.can_project_remotely():
            query = dict(page_size=options.get('page_size', 5))
            if role:
                query['role'] = role
            if before is not None:
                query['before'] = before
            status, result = answers.collect(answers.pages(self.reader.origin, self.relational, query), all_pages)
        else:
            query = self.filters | options
            if before is not None:
                query['before'] = before
            status, result = self.reader.fetch(self.action, query, role=role, all_pages=all_pages, deps=self.sources)
        if status != 200:
            return status, result
        return 200, answers.AnswerPage(self.reader.origin, self.action, self.filters, result)

    def projection(self, role=None):
        """Stream one column, or whole rows to check co-occurrence. Never advance a bookmark."""
        origin = self.reader.origin
        remote = self.action == 'ask' or role and self.can_project_remotely()
        if remote:
            query = dict(page_size=PAGE_LIMIT)
            if role:
                query['role'] = role
            pages = answers.pages(origin, self.relational, query)
        else:
            query = self.filters | dict(page_size=PAGE_LIMIT)
            if self.action in ('messages', 'space-messages'):
                query['preview'] = True
            pages = self.reader.pages(self.action, query, self.sources)
        seen = set()
        for status, page in pages:
            if status != 200:
                yield status, page
                return
            if remote and role:
                yield 200, page['items']
            else:
                answers_page = answers.AnswerPage(origin, self.action, self.filters, page)
                yield 200, answers_page.projected(role, seen) if role else answers_page.rows()

    def observe(self):
        """A whole observation has no place in the foreground reader's pagination."""
        return self.collect('', self.defaults | dict(page_size=PAGE_LIMIT), None, True)

    def read(self, role, resume, open_page, *, all_pages=False, limit=None):
        key = self.key
        if self.action == 'find' and not role and self.can_project_remotely():
            key = self.reader.revisit(key) or key
        bookmark = open_page('question', dict(key=key, role=role), resume)
        cursor = bookmark.cursor
        before, defaults = cursor, self.defaults
        if isinstance(cursor, dict) and 'options' in cursor:
            before, defaults = cursor['before'], cursor['options']
        options = {k: v for k, v in defaults.items() if k in OPTIONS}
        if limit is not None:
            options['page_size'] = limit
        if all_pages:
            options['page_size'] = PAGE_LIMIT
        status, page = self.collect(role, options, before, all_pages)
        if status != 200:
            return status, page
        result = page.result
        if self.action == 'issues' and 'space_id' in self.filters:
            result['space_id'] = self.filters['space_id']
        canonical = result.get('question_id', key)
        self.reader.notes.remember_alias(self.key, canonical)
        self.reader.record(page, canonical, role, options, bookmark)
        result['search_action'] = self.action
        return 200, result
