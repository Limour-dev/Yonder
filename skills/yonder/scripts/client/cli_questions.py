"""A reader can consult private notes or the guild. A reading obtains fresh answers."""
from functools import cached_property
import sqlite3

from . import answers, brief, cli_cq, memory_client, question_exchange
from .addresses import origin_of
from .api_generated import PAGE_LIMIT
from .cli_request import InvalidRequest
from .common import encode, hex_id
from .notebook import Notebook
from .question import INVALID, OPTIONS, PRIVATE, PUBLIC, Question, describe, frames, local_only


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

    def fetch(self, action, data):
        if action == 'ask':
            return self.ask(data)
        if action == 'messages' and data.get('mailbox'):
            return memory_client.mail(self.home, self.scope, self.member, self.send, data)
        if action == 'find':
            deps = question_exchange.dependencies(self, frames(data.get('bindings', [])))
            if not question_exchange.public_sources(deps):
                return answers.intersect(self, data, deps)
            if deps:
                data = data | dict(questions=[q.text for q in deps.values()])
            return self.planned(action, data)
        return self.send(self.member, action, data, '')

    def project(self, action, data, role, skip):
        return answers.project(self, action, data, role, skip)

    def annotate(self, action, data, result, marks, seen):
        """A fresh search gives the reader a Q to return to."""
        question = describe(action, data, result)
        options = {k: v for k, v in data.items() if k in OPTIONS}
        self.notes.store(question.key, question.text, options)
        key = result.get('question_id', question.key)
        bookmark = marks.page('question', dict(key=key, role=''))
        self.record(answers.AnswerPage(self.origin, action, data, result), key, '', options, bookmark, seen)

    def record(self, page, key, role, options, bookmark, seen):
        action, result = page.action, page.result
        if action in ('find', 'relations'):
            for info in result.get('items', []) if action == 'relations' and not role else [result.get('relation')]:
                if info and 'roles' in info and info.get('creator_id'):
                    definition = {k: info[k] for k in ('title', 'roles')}
                    self.notes.store('K:' + info['relation_id'], encode(definition).decode(), {})
        if result.get('columns') and not role:
            self.notes.store('columns:' + key, encode(result['columns']).decode(), {})
        page.label(key, role)
        cursor = result.get('next_before')
        bookmark.leave(seen, dict(before=cursor, options=options) if cursor else None)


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

    def answer(self, role, options, before):
        if self.action == 'ask' or role and self.can_project_remotely():
            query = dict(page_size=options.get('page_size', 5))
            if role:
                query['role'] = role
            if before is not None:
                query['before'] = before
            return self.relational(query)
        query = self.filters | options
        if role:
            return self.reader.project(self.action, query, role, before or 0)
        if before is not None:
            query['before'] = before
        return self.reader.fetch(self.action, query)

    def collect(self, role, options, before, all_pages):
        result, seen = None, set()
        while True:
            status, page = self.answer(role, options, before)
            if status != 200:
                return status, page
            if origin_of(page) != self.reader.origin:
                raise brief.WrongOrigin
            if result is None:
                result = page
            else:
                if page.get('question_id') != result.get('question_id'):
                    raise InvalidRequest(*INVALID)
                result['items'].extend(page['items'])
                result['next_before'] = page.get('next_before')
            before = page.get('next_before')
            if not all_pages or not before:
                break
            cursor = encode(before)
            if cursor in seen:
                raise InvalidRequest('invalid_page', '续页位置没有前进，未能读完。')
            seen.add(cursor)
        return 200, answers.AnswerPage(self.reader.origin, self.action, self.filters, result)

    def observe(self):
        """A whole observation has no place in the foreground reader's pagination."""
        return self.collect('', self.defaults | dict(page_size=PAGE_LIMIT), None, True)

    def read(self, role, resume, marks, seen, *, all_pages=False, limit=None):
        key = self.key
        if self.action == 'find' and not role and self.can_project_remotely():
            key = self.reader.revisit(key) or key
        bookmark = marks.page('question', dict(key=key, role=role), resume)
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
        self.reader.record(page, canonical, role, options, bookmark, seen)
        result['search_action'] = self.action
        return 200, result
