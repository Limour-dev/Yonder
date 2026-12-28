"""Questions are stable search descriptions. Only the reader's device keeps a place."""
from hashlib import sha256
import hmac
import json
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from . import brief, cli_pages, memory_client, text_refs
from .addresses import Address, origin_of
from .api_generated import PAGE_LIMIT
from .cli_request import InvalidRequest
from .common import encode, hex_id


# Public searches can be interned. The rest are repeatable on this member's device only.
PUBLIC = {'find', 'relations', 'mentions', 'search', 'article-relations', 'people', 'issues', 'clauses', 'promises'}
FIELDS = {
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
LOCAL = {'history', 'fund', 'budget', 'reports', 'restrictions', 'messages', 'space-messages', 'inbox',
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
    found = set(frames(data))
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
                    found.update(frames(raw[pos:stop+1].decode()))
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
    if action == 'find':
        return [r['name'] for r in result['relation']['roles']]
    if data.get('tags_only'):
        return []
    return list(FIELDS.get(action, {}))


def local_only(action, data):
    place = data.get('scope', 'guild')
    return (action not in PUBLIC or place != 'guild' and 'article_id' not in place
            or bool(data.keys() & {'draft_id', 'space_id', 'include_spaces', 'personal', 'tags_only'})
            or any(frames(data, 'MFL')))


def local_condition(pairs, rows):
    # Index correlated tuples by address. Only a located condition requires the exact position.
    def split(values):
        return zip(*(text_refs.FRAME.fullmatch(v).groups() for v in values))

    index = {}
    for values, path in rows.items():
        addresses, positions = split(values)
        index.setdefault(addresses, []).append((positions, path))

    def accepts(fact):
        addresses, positions = split(fact[name] for name, _ in pairs)
        for wanted, path in index.get(addresses, ()):
            if all(q is None or q == p for q, p in zip(wanted, positions)):
                return path
    return accepts


class Notebook:
    def __init__(self, home, scope, member, send, origin):
        self.home, self.scope, self.member, self.send, self.origin = home, scope, member, send, origin
        self.path = home / 'questions.sqlite3'
        secret = member.recipient.private_bytes_raw()
        self.cipher = AESGCM(hmac.digest(secret, b'yonder:questions:v1', 'sha256'))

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

    def dependencies(self, targets, *, sharing=False):
        ordered = {}

        def visit(address):
            if address[:2] != self.origin:
                raise brief.WrongOrigin
            key = hex_id(address.object_id)
            if key in ordered or not (saved := self.stored(key)):
                return
            text, _ = saved
            action, data = json.loads(text)
            if sharing and local_only(action, data):
                raise InvalidRequest(*PRIVATE)
            for dep, role in frames(data):
                if dep[:2] == self.origin and (sharing or role and action == 'find'):
                    visit(dep)
            ordered[key] = text

        for address, role in targets:
            if sharing or role:
                visit(address)
        return ordered

    def share(self, targets):
        missing = []
        for key, text in self.dependencies(targets, sharing=True).items():
            status, result = self.send(self.member, 'question', dict(question_id=key), '')
            if status == 404 and result.get('error') == 'not_found':
                missing.append(text)
            elif status != 200 or result.get('definition') != text:
                raise InvalidRequest(*INVALID)
        if missing:
            token = 'q:' + sha256(encode(missing)).hexdigest()
            status, reply = self.send(self.member, 'register-question', dict(definitions=missing), token)
            if status != 200:
                raise InvalidRequest(reply.get('error', 'question_unavailable'), '问题未能登记，未传递正文。请核对条件是否可公开。')

    def fetch(self, action, data):
        if action == 'messages' and data.get('mailbox'):
            return memory_client.mail(self.home, self.scope, self.member, self.send, data)
        if action == 'find':
            deps = self.dependencies(frames(data.get('bindings', [])))
            if any(json.loads(text)[0] not in PUBLIC for text in deps.values()):
                return self.local_find(data, deps)
            if deps:
                data = data | dict(questions=list(deps.values()))
        return self.send(self.member, action, data, '')

    def value(self, action, data, item, role):
        if action == 'find':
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
        tests = []
        for key, pairs in groups.items():
            action, query = json.loads(deps[key])
            query.update(page_size=PAGE_LIMIT)
            if action in ('messages', 'space-messages'):
                query['preview'] = True
            rows = {}
            while True:
                status, page = self.fetch(action, query)
                if status != 200:
                    return status, page
                if any(role not in roles(action, query, page) for _, role in pairs):
                    raise InvalidRequest(*INVALID)
                for item in page['items']:
                    values = tuple(self.value(action, query, item, role) for _, role in pairs)
                    if all(values):
                        rows.setdefault(values, self.path_for(action, query, item))
                if not page.get('next_before'):
                    break
                query['before'] = page['next_before']
            tests.append(local_condition(pairs, rows))
        query = data | dict(bindings=literals, page_size=PAGE_LIMIT)
        skip = query.pop('before', 0)
        limit = data.get('page_size', PAGE_LIMIT)
        items = []
        while True:
            status, page = self.send(self.member, 'find', query, '')
            if status != 200:
                return status, page
            if not names <= {r['name'] for r in page['relation']['roles']}:
                raise InvalidRequest(*INVALID)
            for item in page['items']:
                fact = {pair['name']: pair['value'] for pair in item['bindings']}
                paths = [test(fact) for test in tests]
                if all(paths):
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
        address = Address(*self.origin, 'Q', int(key, 16)).stable
        names = result['roles'] if role and 'roles' in result else roles(action, data, result)
        result.update(question_id=key, answer_roles=[f'\0{{{address}:{name}}}' for name in names])
        if action == 'find':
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
        remember(result.get('next_before'))

    def read(self, key, role, resume, after_output):
        saved = self.stored(key)
        if saved:
            text, options = saved
        else:
            status, item = self.send(self.member, 'question', dict(question_id=key), '')
            if status != 200:
                return status, item
            text, options = item['definition'], dict(page_size=5)
            if identity(text) != key or json.loads(text)[0] not in PUBLIC:
                raise InvalidRequest(*INVALID)
        action, data = json.loads(text)
        if action not in PUBLIC | LOCAL or not saved and local_only(action, data):
            raise InvalidRequest(*INVALID)
        position = dict(key=key, role=role, continue_page=resume)
        remember = cli_pages.Pages(self.home, self.scope).page('question', position, after_output)
        data.update(options)
        if role:
            deps = self.dependencies(frames(data)) if action == 'find' else {}
            if action in PUBLIC and not local_only(action, data) and all(json.loads(d)[0] in PUBLIC for d in deps.values()):
                query = dict(question_id=key, role=role, page_size=options.get('page_size', 5))
                if saved:
                    query['questions'] = [*deps.values(), text]
                if resume:
                    query['before'] = position['before']
                status, result = self.send(self.member, 'answers', query, '')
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
        if status == 200:
            if origin_of(result) != self.origin:
                raise brief.WrongOrigin
            if action == 'issues' and 'space_id' in data:
                result['space_id'] = data['space_id']
            self.annotate(action, data, result, after_output, key=key, role=role, remember=remember)
            result['search_action'] = action
        return status, result

    def project(self, action, data, role, skip):
        # Deduplicate across page boundaries, not just in the page being displayed.
        limit = data.get('page_size', 5)
        query, seen, items = data | dict(page_size=PAGE_LIMIT), set(), []
        while True:
            status, page = self.fetch(action, query)
            if status != 200:
                return status, page
            if role not in roles(action, data, page):
                raise InvalidRequest(*INVALID)
            for item in page['items']:
                value = self.value(action, data, item, role)
                if value and value not in seen:
                    seen.add(value)
                    if len(seen) > skip:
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
