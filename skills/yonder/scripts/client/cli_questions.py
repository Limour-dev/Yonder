"""A resident's notebook remembers definitions and plans. A reading obtains fresh answers."""
from functools import cached_property
from hashlib import sha256
import hmac
import json
import os
import sqlite3

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from . import answers, brief, cli_cq, cli_pages, memory_client
from .addresses import Address, origin_of
from .api_generated import PAGE_LIMIT
from .cli_request import InvalidRequest
from .common import encode, hex_id
from .question import INVALID, OPTIONS, PRIVATE, PUBLIC, Question, describe, frames, local_only
from .question_exchange import dependencies, public_sources


class Notebook:
    def __init__(self, home, scope, member, send, origin):
        self.home, self.scope, self.member, self.send, self.origin = home, scope, member, send, origin
        self.path = home / 'questions.sqlite3'
        secret = member.recipient.private_bytes_raw()
        self.cipher = AESGCM(hmac.digest(secret, b'yonder:questions:v1', 'sha256'))
        self.plan_key = hmac.digest(secret, b'yonder:plans:v1', 'sha256')

    def slot(self, key):
        return encode([*self.origin, key])

    def stored(self, key):
        if not self.path.exists():
            return None
        with brief.private_database(self.path) as db:
            if not db.execute("SELECT 1 FROM sqlite_schema WHERE name='questions'").fetchone():
                return None
            row = db.execute('SELECT payload FROM questions WHERE slot=?', (self.slot(key),)).fetchone()
            if row:
                raw = row[0]
                try:
                    return json.loads(self.cipher.decrypt(raw[:12], raw[12:], self.slot(key)))
                except InvalidTag:
                    raise InvalidRequest(*PRIVATE) from None

    def store(self, key, text, options):
        slot, nonce = self.slot(key), os.urandom(12)
        payload = nonce + self.cipher.encrypt(nonce, encode([text, options]), slot)
        with brief.private_database(self.path) as db:
            db.execute('CREATE TABLE IF NOT EXISTS questions(slot BLOB PRIMARY KEY, payload BLOB NOT NULL)')
            db.execute('BEGIN IMMEDIATE')
            prior = db.execute('SELECT payload FROM questions WHERE slot=?', (slot,)).fetchone()
            if prior:
                raw = prior[0]
                try:
                    if json.loads(self.cipher.decrypt(raw[:12], raw[12:], slot))[0] != text:
                        raise InvalidRequest(*INVALID)
                except InvalidTag:
                    raise InvalidRequest(*PRIVATE) from None
            db.execute('INSERT OR REPLACE INTO questions VALUES (?,?)', (slot, payload))

    def keep(self, question, page_size=5):
        """Offering an existing Q again must not change the reader's page size."""
        key = question.key
        prior = self.stored(key)
        if not prior or prior[0] != question.text:
            self.store(key, question.text, dict(page_size=page_size))
        return Address(*self.origin, 'Q', int(key, 16))

    def revisit(self, key):
        # Registration already succeeded. Maintenance must not block a letter.
        try:
            status, result = self.planned('answers', dict(question_id=key, describe_only=True))
            if status == 200:
                return result['question_id']
        except (OSError, ValueError, EOFError, sqlite3.Error):
            pass

    def unify(self, result, math_id, witness):
        key = result['question_id']
        slot = encode(['equivalence', math_id, result['roles']])
        prior = self.cache(slot)
        current = dict(question_id=key, **witness)
        if prior and prior['question_id'] != key:
            data = dict(proof=[prior, current])
            token = 'cq:' + sha256(encode(data)).hexdigest()
            try:
                status, reply = self.send(self.member, 'register-question', data, token)
            except (OSError, ValueError, EOFError):
                return key
            if status == 200:
                winner = reply['question_id']
                if winner != key:
                    return winner
            elif reply.get('error') != 'invalid_question':
                return key
        if prior != current:
            self.cache(slot, current)
        return key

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
        witness = {}
        outline = result.pop('outline')
        changed = False
        try:
            reductions, math_id = cli_cq.plan(self.origin, outline, self.cache, witness)
            if retry and result.get('registered') and witness and math_id:
                changed = self.unify(result, math_id, witness) != result['question_id']
        except (OSError, EOFError, sqlite3.Error, RecursionError, OverflowError):
            # Losing an optional plan cannot lose the question or change its scope.
            reductions = math_id = None
        if changed:
            return self.planned(action, query, retry=False)
        if not immediate:
            request = query | dict(reductions=reductions) if reductions else query
            status, result = self.send(self.member, action, request, '')
            if status != 200 and reductions and result.get('error') == 'invalid_question':
                status, result = self.send(self.member, action, query, '')
            if status != 200:
                return status, result
            if origin_of(result) != self.origin:
                raise brief.WrongOrigin
        result['mathematical_id'] = math_id
        result.pop('registered', None)
        return 200, result

    def cache(self, key, value=None):
        slot = hmac.digest(self.plan_key, encode(self.origin) + key, 'sha256')
        with brief.private_database(self.path) as db:
            db.execute('CREATE TABLE IF NOT EXISTS plans(slot BLOB PRIMARY KEY, payload BLOB NOT NULL)')
            if value is None:
                row = db.execute('SELECT payload FROM plans WHERE slot=?', (slot,)).fetchone()
                if row:
                    raw = row[0]
                    try:
                        return json.loads(self.cipher.decrypt(raw[:12], raw[12:], slot))
                    except InvalidTag:
                        return None
            else:
                nonce = os.urandom(12)
                payload = nonce + self.cipher.encrypt(nonce, encode(value), slot)
                db.execute('INSERT OR REPLACE INTO plans VALUES (?,?)', (slot, payload))

    def resolve(self, key):
        """Consult the original once. A received Q is not a new local copy."""
        if saved := self.stored(key):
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
        return 200, result

    def fetch(self, action, data):
        if action == 'ask':
            return self.ask(data)
        if action == 'messages' and data.get('mailbox'):
            return memory_client.mail(self.home, self.scope, self.member, self.send, data)
        if action == 'find':
            deps = dependencies(self, frames(data.get('bindings', [])))
            if not public_sources(deps):
                return answers.intersect(self, data, deps)
            if deps:
                data = data | dict(questions=[q.text for q in deps.values()])
            return self.planned(action, data)
        return self.send(self.member, action, data, '')

    def project(self, action, data, role, skip):
        return answers.project(self, action, data, role, skip)

    def annotate(self, action, data, result, after_output):
        """A fresh search gives the reader a Q to return to."""
        question = describe(action, data, result)
        options = {k: v for k, v in data.items() if k in OPTIONS}
        self.store(question.key, question.text, options)
        key = result.get('question_id', question.key)
        remember = cli_pages.Pages(self.home, self.scope).page('question', dict(key=key, role=''), after_output)
        self.record(answers.AnswerPage(self.origin, action, data, result), key, '', options, remember)

    def record(self, page, key, role, options, remember):
        action, result = page.action, page.result
        if action in ('find', 'relations'):
            for info in result.get('items', []) if action == 'relations' and not role else [result.get('relation')]:
                if info and 'roles' in info and info.get('creator_id'):
                    definition = {k: info[k] for k in ('title', 'roles')}
                    self.store('K:' + info['relation_id'], encode(definition).decode(), {})
        if result.get('columns') and not role:
            self.store('columns:' + key, encode(result['columns']).decode(), {})
        page.label(key, role)
        cursor = result.get('next_before')
        remember(dict(before=cursor, options=options) if cursor else None)


class Reading:
    """One resident opening one question. Neither defaults nor the cursor travel."""
    def __init__(self, book, question, defaults, *, remote=False):
        self.book, self.question = book, question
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
        return dependencies(self.book, frames(self.filters), tables=self.action == 'ask')

    def can_project_remotely(self):
        return not local_only(self.action, self.filters) and public_sources(self.sources)

    def relational(self, options):
        query = dict(question_id=self.key, **options)
        if not self.remote:
            if self.action not in PUBLIC or not public_sources(self.sources):
                raise InvalidRequest(*PRIVATE)
            query['questions'] = [q.text for q in self.sources.values()] + [self.question.text]
        status, result = self.book.planned('answers', query)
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
            return self.book.project(self.action, query, role, before or 0)
        if before is not None:
            query['before'] = before
        return self.book.fetch(self.action, query)

    def collect(self, role, options, before, all_pages):
        result, seen = None, set()
        while True:
            status, page = self.answer(role, options, before)
            if status != 200:
                return status, page
            if origin_of(page) != self.book.origin:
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
        return 200, answers.AnswerPage(self.book.origin, self.action, self.filters, result)

    def observe(self):
        """A whole observation has no place in the foreground reader's pagination."""
        return self.collect('', self.defaults | dict(page_size=PAGE_LIMIT), None, True)

    def read(self, role, resume, after_output, *, all_pages=False, limit=None):
        key = self.key
        if self.action == 'find' and not role and self.can_project_remotely():
            key = self.book.revisit(key) or key
        position = dict(key=key, role=role, continue_page=resume)
        remember = cli_pages.Pages(self.book.home, self.book.scope).page('question', position, after_output)
        options = {k: v for k, v in position.get('options', self.defaults).items() if k in OPTIONS}
        if limit is not None:
            options['page_size'] = limit
        if all_pages:
            options['page_size'] = PAGE_LIMIT
        status, page = self.collect(role, options, position.get('before'), all_pages)
        if status != 200:
            return status, page
        result = page.result
        if self.action == 'issues' and 'space_id' in self.filters:
            result['space_id'] = self.filters['space_id']
        canonical = result.get('question_id', key)
        if canonical != self.key:
            self.book.cache(encode(['canonical', self.key]), canonical)
        self.book.record(page, canonical, role, options, remember)
        result['search_action'] = self.action
        return 200, result
