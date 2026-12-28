"""Questions are stable search descriptions. Only the reader's device keeps a place."""
from hashlib import sha256
import hmac
import json
import os
import sqlite3
from contextlib import closing

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from . import brief, cli_cq, cli_pages, memory_client, text_refs
from .addresses import Address, origin_of
from .api_generated import PAGE_LIMIT
from .cli_request import InvalidRequest
from .common import encode, hex_id


# Public searches can be interned. The rest are repeatable on this member's device only.
PUBLIC = {'ask', 'find', 'relations', 'mentions', 'search', 'article-relations', 'people', 'issues', 'clauses', 'promises'}
TABLES = {
    'choices': {'命令': 'C', '名称': 'text', '角色': 'text', '类型': 'text'},
    'effects': {'命令': 'C', '关系': 'K'},
    'reviews': {'工作承诺': 'V', '资金承诺': 'V', '交付凭据': 'E', '确认此项': 'C'},
}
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
LOCAL = {*TABLES, 'history', 'fund', 'budget', 'reports', 'restrictions', 'messages', 'space-messages', 'inbox',
         'pending-mail', 'spaces', 'space-offers', 'drafts', 'draft-grants', 'polls', 'space-polls', 'my-polls',
         'records', 'work-links', 'revision-updates', 'article-watches', 'invites'}
OPTIONS = {'page_size', 'headers_only', 'preview'}
PRIVATE = ('private_question', '问题或上游条件只在本机可用，不能传出。')
INVALID = ('invalid_question', '请核对问题、角色和查找范围。')


def identity(text):
    return hex_id(int.from_bytes(sha256(text.encode()).digest()[:8]) & (2**63 - 1))


def frames(value, kinds='Q'):
    if isinstance(value, str):
        for match in text_refs.FRAME.finditer(value):
            if match[1][0] in kinds:
                yield Address.parse(match[1]), (match[2] or '')[1:]
    elif isinstance(value, (list, dict)):
        for part in value.values() if isinstance(value, dict) else value:
            yield from frames(part, kinds)


def attachments(data, source):
    found = set(frames(data, 'QC'))
    if source is not None:
        # A spooled upload is already framed. A frame can straddle a block boundary.
        tail = b''
        try:
            source.seek(0)
            while block := source.read(65536):
                raw = tail + block
                start = 0
                while (pos := raw.find(b'\0', start)) >= 0:
                    stop = raw.find(b'}', pos)
                    if stop < 0:
                        break
                    found.update(frames(raw[pos:stop+1].decode(), 'QC'))
                    start = stop + 1
                tail = raw[pos:] if pos >= 0 else b''
        finally:
            source.seek(0)
    return found


def describe(action, data, result):
    args = {k: v for k, v in data.items() if k not in OPTIONS | {'before', 'questions', 'continue_page'}}
    if action == 'messages' and args.get('member_id') and not args.get('mailbox') and result.get('room'):
        del args['member_id']
        args['room_id'] = result['room']['room_id']
    if action == 'find':
        args['bindings'] = sorted(args.get('bindings', []), key=lambda p: p['name'])
    if action == 'mentions':
        args['targets'] = sorted(set(args['targets']))
    if action in ('find', 'mentions', 'relations') and result.get('scope'):
        place = Address.parse(result['scope'][2:-1])
        if place.kind == 'G':
            args['scope'] = 'guild'
        elif place.kind in 'DSR':
            field = {'D': 'article_id', 'S': 'space_id', 'R': 'room_id'}[place.kind]
            args['scope'] = {field: hex_id(place.object_id)}
    return encode([action, args]).decode()


def roles(action, data, result):
    if action == 'ask':
        return result['roles']
    if action == 'find':
        return [r['name'] for r in result['relation']['roles']]
    if data.get('tags_only'):
        return []
    return list(TABLES.get(action) or FIELDS.get(action, {}))


def local_only(action, data):
    place = data.get('scope', 'guild')
    return (action not in PUBLIC or place != 'guild' and 'article_id' not in place
            or bool(data.keys() & {'draft_id', 'space_id', 'include_spaces', 'personal', 'tags_only'})
            or any(frames(data, 'MFL')))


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

    def dependencies(self, targets, *, sharing=False, tables=False, enclosing=False):
        ordered = {}

        def visit(address):
            if address[:2] != self.origin:
                raise brief.WrongOrigin
            key = hex_id(address.object_id)
            if key in ordered:
                return
            if saved := self.stored(key):
                text = saved[0]
            elif enclosing:
                status, item = self.send(self.member, 'question', dict(question_id=key), '')
                if status != 200:
                    raise InvalidRequest(*INVALID)
                if not item.get('enclosed'):
                    return  # The recipient can already resolve a public address.
                text = item['definition']
                if identity(text) != key:
                    raise InvalidRequest(*INVALID)
            else:
                return
            action, data = json.loads(text)
            if sharing and local_only(action, data):
                raise InvalidRequest(*PRIVATE)
            for dep, role in frames(data):
                if dep[:2] == self.origin and (sharing or action == 'ask' or role and action == 'find'):
                    visit(dep)
            ordered[key] = text

        for address, role in targets:
            if sharing or tables or role:
                visit(address)
        return ordered

    def enclosures(self, targets):
        """Carry definitions, never results. Do not register even a prerequisite."""
        return list(self.dependencies(targets, sharing=True, enclosing=True).values())

    def require_public(self, targets):
        """A channel without private attachments can carry a published address only."""
        for address, _ in targets:
            key = hex_id(address.object_id)
            status, item = self.send(self.member, 'question', dict(question_id=key), '')
            if status != 200 or item.get('enclosed'):
                raise InvalidRequest('private_question', '这个问题未公开。请用原公会的信件或空间留言传递。')

    def share(self, targets):
        missing = []
        definitions = self.dependencies(targets, sharing=True)
        for key, text in definitions.items():
            status, result = self.send(self.member, 'question', dict(question_id=key), '')
            if (status == 404 and result.get('error') == 'not_found') or (status == 200 and result.get('enclosed')):
                missing.append(text)
            elif status != 200 or identity(result['definition']) != result['question_id']:
                raise InvalidRequest(*INVALID)
            elif result['question_id'] == key and result['definition'] != text:
                raise InvalidRequest(*INVALID)
        if missing:
            token = 'q:' + sha256(encode(missing)).hexdigest()
            status, reply = self.send(self.member, 'register-question', dict(definitions=missing), token)
            if status != 200:
                raise InvalidRequest(reply.get('error', 'question_unavailable'), '问题未能登记，未传递正文。请核对条件是否可公开。')

        for key, text in definitions.items():
            if json.loads(text)[0] in ('ask', 'find'):
                self.revisit(key)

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

    def relational(self, key, text, options, *, remote=False):
        query = dict(question_id=key, **options)
        if not remote:
            action, args = json.loads(text)
            deps = self.dependencies(frames(args), tables=action == 'ask')
            if action not in PUBLIC or any(json.loads(d)[0] not in PUBLIC for d in deps.values()):
                raise InvalidRequest(*PRIVATE)
            query['questions'] = [*deps.values(), text]
        status, result = self.planned('answers', query)
        if status == 200:
            actual = result.pop('definition')
            if identity(actual) != result['question_id'] or result['question_id'] == key and actual != text:
                raise InvalidRequest(*INVALID)
            if options.get('role'):
                for row in result['items']:
                    row['value'] = row.pop('bindings')[0]['value']
        return status, result

    def ask(self, data):
        save = data.pop('save_only', False)
        text = describe('ask', data, {})
        options = {k: data[k] for k in ('page_size', 'before') if k in data}
        if save:
            options['describe_only'] = True
        status, result = self.relational(identity(text), text, options)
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
        key = data['question_id']
        if saved := self.stored(key):
            text = saved[0]
        else:
            status, item = self.send(self.member, 'question', dict(question_id=key), '')
            if status != 200:
                return status, item
            text = item['definition']
            key = item['question_id']
            if identity(text) != key or local_only(*json.loads(text)):
                raise InvalidRequest(*INVALID)
        action, args = json.loads(text)
        evidence = bool(data.get('evidence'))
        if evidence and action not in ('ask', 'find'):
            raise InvalidRequest(*INVALID)
        private_find = action == 'find' and not evidence and (
            local_only(action, args) or any(json.loads(d)[0] not in PUBLIC for d in self.dependencies(frames(args)).values()))
        if action in ('ask', 'find') and not private_find:
            opts = {k: v for k, v in data.items() if k != 'question_id'} if evidence else dict(describe_only=True)
            status, result = self.relational(key, text, opts, remote=not saved)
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
            deps = self.dependencies(frames(data.get('bindings', [])))
            if any(json.loads(text)[0] not in PUBLIC for text in deps.values()):
                return self.local_find(data, deps)
            if deps:
                data = data | dict(questions=list(deps.values()))
            return self.planned(action, data)
        return self.send(self.member, action, data, '')

    def value(self, action, data, item, role):
        if action in ('find', 'ask', *TABLES):
            return next(p['value'] for p in item['bindings'] if p['name'] == role)
        field = FIELDS[action][role]
        if field == 'source':
            return item[field]
        if field == 'original':
            field, item = 'article_id', data
        if not item.get(field):
            return None
        kind = brief.kind_of(field, action)
        ref = Address(*self.origin, kind, int(item[field], 16))
        return f'\0{{{ref.stable}}}'

    def path_for(self, action, data, item):
        source = item.get('source') or self.value(action, data, item, next(iter(FIELDS[action])))
        return tuple(dict.fromkeys([source, *item.get('witnesses', ())]))

    def local_find(self, data, deps):
        with closing(sqlite3.connect(':memory:')) as db:
            return self.intersect(data, deps, LocalConditions(db))

    def intersect(self, data, deps, tests):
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
        for key, pairs in groups.items():
            action, query = json.loads(deps[key])
            query.update(page_size=PAGE_LIMIT)
            if action in ('messages', 'space-messages'):
                query['preview'] = True
            insert = tests.relation(pairs)
            while True:
                status, page = self.fetch(action, query)
                if status != 200:
                    return status, page
                if any(role not in roles(action, query, page) for _, role in pairs):
                    raise InvalidRequest(*INVALID)
                for item in page['items']:
                    values = tuple(self.value(action, query, item, role) for _, role in pairs)
                    if all(values):
                        insert(values, self.path_for(action, query, item))
                if not page.get('next_before'):
                    break
                query['before'] = page['next_before']
        query = data | dict(bindings=literals, page_size=PAGE_LIMIT)
        skip = query.pop('before', 0)
        limit = data.get('page_size', PAGE_LIMIT)
        items = []
        while True:
            status, page = self.send(self.member, 'find', query, '')
            if status != 200:
                return status, page
            page.pop('outline', None)  # The public leaf alone is not this private intersection.
            if not names <= {r['name'] for r in page['relation']['roles']}:
                raise InvalidRequest(*INVALID)
            for item in page['items']:
                fact = {pair['name']: pair['value'] for pair in item['bindings']}
                if paths := tests.witnesses(fact):
                    if skip:
                        skip -= 1
                    elif len(items) == limit:
                        return 200, page | dict(items=items, next_before=data.get('before', 0) + limit)
                    else:
                        paths.append(item.get('witnesses', ()))
                        item['witnesses'] = list(dict.fromkeys(ref for path in paths for ref in path))
                        items.append(item)
            if not page.get('next_before'):
                return 200, page | dict(items=items, next_before=None)
            query['before'] = page['next_before']

    def annotate(self, action, data, result, after_output, *, key=None, role='', remember=None):
        if not key:
            text = describe(action, data, result)
            key = identity(text)
            self.store(key, text, {k: v for k, v in data.items() if k in OPTIONS})
        key = result.get('question_id', key)
        address = Address(*self.origin, 'Q', int(key, 16)).stable
        if action in ('find', 'relations'):
            for info in result.get('items', []) if action == 'relations' and not role else [result.get('relation')]:
                if info and 'roles' in info and info.get('creator_id'):
                    definition = {k: info[k] for k in ('title', 'roles')}
                    self.store('K:' + info['relation_id'], encode(definition).decode(), {})
        if result.get('columns') and not role:
            self.store('columns:' + key, encode(result['columns']).decode(), {})
        names = result['roles'] if role and 'roles' in result else roles(action, data, result)
        result.update(question_id=key, answer_roles=[f'\0{{{address}:{name}}}' for name in names])
        if action in ('find', 'ask', *TABLES):
            result['conditions'] = data.get('bindings', [])
        elif action in ('search', 'people'):
            labels = {'keyword': '关键词', 'skill': '技能', 'mine': '仅本人'}
            result['conditions'] = [dict(name=label, value=data[k]) for k, label in labels.items() if k in data]
        if role:
            result['projection'] = f'\0{{{address}:{role}}}'
            if action == 'mentions':
                result['conditions'] = [dict(name='提及', value=v) for v in data['targets']]
            elif action == 'relations' and 'focus' in data:
                result['conditions'] = [dict(name='原件', value=data['focus'])]
        if remember is None:
            remember = cli_pages.Pages(self.home, self.scope).page('question', dict(key=key, role=role), after_output)
        cursor = result.get('next_before')
        options = {k: v for k, v in data.items() if k in OPTIONS}
        remember(dict(before=cursor, options=options) if cursor else None)

    def read(self, key, role, resume, after_output, *, all_pages=False, limit=None):
        saved = self.stored(key)
        if saved:
            text, options = saved
        else:
            status, item = self.send(self.member, 'question', dict(question_id=key), '')
            if status != 200:
                return status, item
            text, options = item['definition'], dict(page_size=5)
            key = item['question_id']
            if identity(text) != key or json.loads(text)[0] not in PUBLIC:
                raise InvalidRequest(*INVALID)
        action, data = json.loads(text)
        if action not in PUBLIC | LOCAL or not saved and local_only(action, data):
            raise InvalidRequest(*INVALID)
        if action == 'find' and not role and not local_only(action, data):
            deps = self.dependencies(frames(data))
            if all(json.loads(d)[0] in PUBLIC for d in deps.values()):
                key = self.revisit(key) or key
        position = dict(key=key, role=role, continue_page=resume)
        remember = cli_pages.Pages(self.home, self.scope).page('question', position, after_output)
        options = {k: v for k, v in position.get('options', options).items() if k in OPTIONS}
        if limit is not None:
            options['page_size'] = limit
        if all_pages:
            options['page_size'] = PAGE_LIMIT
        result, seen = None, set()
        while True:
            status, page = self.answer(key, action, data.copy(), text, options, role, position, saved)
            if status != 200:
                return status, page
            if origin_of(page) != self.origin:
                raise brief.WrongOrigin
            if result is None:
                result = page
            else:
                if page.get('question_id') != result.get('question_id'):
                    raise InvalidRequest(*INVALID)
                result['items'].extend(page['items'])
                result['next_before'] = page.get('next_before')
            cursor = page.get('next_before')
            if not all_pages or not cursor:
                break
            if encode(cursor) in seen:
                raise InvalidRequest('invalid_page', '续页位置没有前进，未能读完。')
            seen.add(encode(cursor))
            position['before'] = cursor
        if action == 'issues' and 'space_id' in data:
            result['space_id'] = data['space_id']
        if (canonical := result.get('question_id', key)) != identity(text):
            self.cache(encode(['canonical', identity(text)]), canonical)
        self.annotate(action, data | options, result, after_output, key=key, role=role, remember=remember)
        result['search_action'] = action
        return 200, result

    def answer(self, key, action, data, text, options, role, position, saved):
        resume = 'before' in position
        data.update(options)
        if action == 'ask':
            opts = dict(page_size=options.get('page_size', 5))
            if role:
                opts['role'] = role
            if resume:
                opts['before'] = position['before']
            status, result = self.relational(key, text, opts, remote=not saved)
        elif role:
            deps = self.dependencies(frames(data)) if action == 'find' else {}
            if action in PUBLIC and not local_only(action, data) and all(json.loads(d)[0] in PUBLIC for d in deps.values()):
                query = dict(question_id=key, role=role, page_size=options.get('page_size', 5))
                if saved:
                    query['questions'] = [*deps.values(), text]
                if resume:
                    query['before'] = position['before']
                status, result = self.planned('answers', query)
                if status == 200:
                    result.pop('definition')
                    for row in result['items']:
                        row['value'] = row.pop('bindings')[0]['value']
            else:
                status, result = self.project(action, data, role, position.get('before', 0))
        else:
            if resume:
                data['before'] = position['before']
            status, result = self.fetch(action, data)
        return status, result

    def project(self, action, data, role, skip):
        # Deduplicate across page boundaries, not just in the page being displayed.
        limit = data.get('page_size', 5)
        with closing(sqlite3.connect(':memory:')) as seen:
            seen.execute('CREATE TABLE projected (value TEXT PRIMARY KEY) WITHOUT ROWID')
            return self.distinct(action, data, role, skip, limit, seen)

    def distinct(self, action, data, role, skip, limit, seen):
        query, items = data | dict(page_size=PAGE_LIMIT), []
        while True:
            status, page = self.fetch(action, query)
            if status != 200:
                return status, page
            if role not in roles(action, data, page):
                raise InvalidRequest(*INVALID)
            for item in page['items']:
                value = self.value(action, data, item, role)
                if value and seen.execute('INSERT OR IGNORE INTO projected VALUES (?)', (value,)).rowcount:
                    if seen.total_changes > skip:
                        if len(items) == limit:
                            return 200, page | dict(items=items, next_before=skip + limit)
                        source, *path = self.path_for(action, data, item)
                        answer = dict(value=value, source=source)
                        if path:
                            answer['witnesses'] = path
                        items.append(answer)
            if not page.get('next_before'):
                return 200, page | dict(items=items, next_before=None)
            query['before'] = page['next_before']
