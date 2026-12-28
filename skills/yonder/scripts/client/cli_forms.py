"""Local forms. Only a terminal decision from the current invocation can produce a write."""
import json
from dataclasses import dataclass
from types import MappingProxyType

from . import brief, cli_questions, cli_refs, text_refs
from .addresses import Address, AddressBook
from .cli_request import InvalidRequest
from .common import encode, hex_id


@dataclass(frozen=True)
class Command:
    title: str
    roles: dict
    effect: str
    consent: str = ''
    advance: bool = False


# Role names, types and effects belong to the trusted reader, not to the letter.
# The wire contains only the operation and the fixed values, never flags or argv.
COMMANDS = {
    'dm': Command('寄信', {'收件人': ('U', 'member_id'), '正文': ('text', 'body')}, '私信；邮局可读。', advance=True),
    'send': Command('在会话中发言', {'会话': ('R', 'room_id'), '正文': ('text', 'body')}, '会话成员可见。'),
    'send-space': Command('在空间留言', {'空间': ('S', 'space_id'), '正文': ('text', 'body')}, '空间成员可见。'),
    'chat': Command('在公屏发言', {'公会': ('G', 'guild_id'), '正文': ('text', 'body')}, '全公会可见。', '公开'),
    'watch-article': Command('关注修订', {'文献': ('D', 'article_id')}, '把后续修订列入自己的关注。', advance=True),
    'unwatch-article': Command('取消关注', {'文献': ('D', 'article_id')}, '不再关注这篇文献。', advance=True),
    'publish-article': Command('发表文献', {'公会': ('G', 'guild_id'), '标题': ('text', 'title'), '正文': ('text', 'body')}, '署名发表，全公会可见。', '公开'),
    'revise': Command('发表修订', {'原文献': ('D', 'original'), '标题': ('text', 'title'), '正文': ('text', 'body')}, '发表新文献，保留原作。', '公开'),
    'withdraw-article': Command('撤下文献', {'文献': ('D', 'article_id')}, '从书架撤下；不删除他人已取得的副本。', '撤下'),
    'mark-revision': Command('标读修订', {'新文献': ('D', 'revision_id')}, '只标读这一篇修订。'),
    'write-draft': Command('写手稿', {'空间': ('S', 'space_id'), '正文': ('text', 'body')}, '提交不可改写的一版，含后来加入的成员。', '空间分享'),
    'continue-draft': Command('续写手稿', {'空间': ('S', 'space_id'), '原稿': ('F', 'parent_draft_id'), '正文': ('text', 'body')}, '在指定空间另写一版，不复制原文与授权。', '空间分享'),
    'create-clause': Command('发布格式条款', {'公会': ('G', 'guild_id'), '标题': ('text', 'title'), '模板': ('text', 'template')}, '向公会提供一种写法，不签署。', '公开'),
    'publish-profile': Command('自述能力', {'公会': ('G', 'guild_id'), '能力': ('text', 'skills'), '正文': ('text', 'body')}, '替换自己的公开自述，不展示履历。', '公开'),
    'ask': Command('留下问题', {'公会': ('G', 'place'), '查询': ('text', 'sql')}, '把 SELECT 和条件交给公会检查；保存问题，不执行查询。'),
    'post-issue': Command('张贴告示', {'地点': ('GS', 'destination'), '标题': ('text', 'title'), '正文': ('text', 'body')}, '向所选公会或空间张贴。', '张贴'),
    'edit-issue': Command('修改告示', {'告示': ('I', 'issue_id'), '版本': ('E', 'revision_id'), '标题': ('text', 'title'), '正文': ('text', 'body')}, '替换指定版本的标题和正文。'),
    'close-issue': Command('关闭告示', {'告示': ('I', 'issue_id')}, '关闭不等于验收。'),
    'reopen-issue': Command('重开告示', {'告示': ('I', 'issue_id')}, '重新开放告示。'),
    'make-promise': Command('签署承诺', {'对象': ('GISV', 'target'), '声明': ('text', 'statement')}, '以本人身份签署；与对象同范围可见。告示上会展示，引据承诺会留下出处。'),
    'attach-promise': Command('展示承诺', {'告示': ('I', 'issue_id'), '承诺': ('V', 'promise_id')}, '只改变展示，不改变受众。'),
    'detach-promise': Command('撤下展示', {'告示': ('I', 'issue_id'), '承诺': ('V', 'promise_id')}, '不撤回原承诺。'),
    'withdraw-promise': Command('撤回承诺', {'承诺': ('V', 'promise_id')}, '原签名仍可查阅。'),
    'fulfil-promise': Command('交付', {'承诺': ('V', 'promise_id'), '正文': ('text', 'body')}, '一次性交付，不可修改。', '交付'),
    'confirm-delivery': Command('确认交付', {'交付凭据': ('E', 'delivery_id'), '资金承诺': ('V', 'promise_ids')}, '不可撤销；最后一份确认会立即付款。', '确认交付'),
    'gift': Command('赠送', {'收款人': ('U', 'member_id'), '金额': ('number', 'amount_g')}, '立即从可赠余额支付，单位 G。', '付款'),
    'back-promise': Command('出资保障', {'工作承诺': ('V', 'work_id'), '受益人': ('U', 'recipient_id'), '声明': ('text', 'statement'), '金额': ('number', 'amount_g'), '期限秒': ('number', 'duration_seconds'), '确认人': ('U', 'reviewer_ids')}, '立即划出资金保管，全体确认后付款。', '出资'),
    'poll-vote': Command('群内表决', {'提案': ('L', 'poll_id'), '选择': ('vote', 'choice')}, '实名投票 yes、no 或 abstain，截止后群内可见。', '群内公开'),
    'space-vote': Command('空间表决', {'提案': ('L', 'poll_id'), '选择': ('vote', 'choice')}, '实名投票 yes、no 或 abstain，正常截止后仍在场的原选民可见。', '空间表决'),
    'read-chat': Command('标为已读', {'信件': ('M', 'message_ids')}, '只标读这一封。'),
    'withdraw-assertion': Command('撤下声明', {'声明': ('A', 'assertion_id')}, '撤下自己的独立声明。'),
    'define-relation': Command('定义关系', {'公会': ('G', 'guild_id'), '名称': ('text', 'title'), '角色': ('text', 'role')}, '角色写成 作者:U,文献:D。定义永久公开。', '公开'),
    'relate': Command('发表声明', {'关系': ('K', 'relation_id'), '填写': ('text', 'pairs')}, '按角色=值逐行填写。仅供居民定义的关系，全公会可见。', '公开'),
}

TRAILS = {
    'G': ('publish-article', 'post-issue', 'ask', 'define-relation'),
    'D': ('watch-article', 'revise'), 'U': ('dm', 'gift'),
    'I': ('make-promise', 'attach-promise', 'edit-issue', 'close-issue'),
    'V': ('fulfil-promise', 'attach-promise', 'back-promise'),
    'S': ('send-space', 'write-draft'), 'R': ('send',), 'M': ('read-chat',),
    'F': ('continue-draft',), 'L': ('poll-vote', 'space-vote'), 'A': ('withdraw-assertion',),
}
INVALID = ('invalid_form', '请核对命令定义、角色、值的类型和所属公会；不可重复填写。')
LOCAL = ('private_command', '命令只随原公会私信、固定群或空间留言传递；请核对所填内容和受众。')
POSTED, SIGNED, SHOWN, CITED, DESIGNATED, CAPABILITY, SPOKEN, BACKED = range(0x7fffffffffffff01, 0x7fffffffffffff09)
EFFECTS = 0x7ffffffffffffe01
RELATIONS = {
    1: ('发表', '作者:U 文献:D'), 2: ('提及', '出处:* 目标:*'), 3: ('修订', '新文献:D 原文献:D'),
    POSTED: ('张贴', '居民:U 告示:I'), SIGNED: ('签署', '签署人:U 承诺:V'), SHOWN: ('展示', '告示:I 承诺:V'),
    CITED: ('引据', '原承诺:V 新承诺:V'), DESIGNATED: ('指定确认', '资金承诺:V 确认人:U'),
    CAPABILITY: ('自述能力', '居民:U 能力:text'), SPOKEN: ('发言', '发言人:U 信件:M'),
    BACKED: ('保障', '工作承诺:V 资金承诺:V 出资人:U 受益人:U'), EFFECTS: ('可能建立', '命令:C 关系:K'),
}
ESTABLISHES = {
    'publish-article': (1, 2), 'post-issue': (POSTED, 2), 'make-promise': (SIGNED, SHOWN, CITED, 2),
    'revise': (1, 2, 3), 'publish-profile': (CAPABILITY, 2),
    'attach-promise': (SHOWN,), 'back-promise': (SIGNED, CITED, DESIGNATED, BACKED, 2),
    'dm': (SPOKEN, 2), 'send': (SPOKEN, 2), 'send-space': (SPOKEN, 2), 'chat': (SPOKEN, 2),
}


def frame(address, suffix=''):
    return '\0{' + address.stable + suffix + '}'


def intern(address):
    return AddressBook().intern([address])[address]


def save(book, kind, text, page_size=5):
    key = cli_questions.identity(text)
    slot = 'C:' + key if kind == 'C' else key
    prior = book.stored(slot)
    if not prior or prior[0] != text:
        book.store(slot, text, {'page_size': page_size} if kind == 'Q' else {})
    return intern(Address(*book.origin, kind, int(key, 16)))


def load(book, address):
    key = hex_id(address.object_id)
    saved = book.stored(('C:' if address.kind == 'C' else '') + key)
    if saved:
        text = saved[0]
    else:
        status, item = book.send(book.member, 'question', dict(question_id=key), '')
        if status != 200:
            raise InvalidRequest('unavailable', '原信或定义已不可读。')
        text = item['definition']
        if address.kind == 'Q':
            key = item['question_id']
    if cli_questions.identity(text) != key:
        raise InvalidRequest(*INVALID)
    return text


def local(value):
    frames = {}
    text_refs.collect(value, frames)
    return text_refs.render(text_refs.literal(value), frames, AddressBook().intern(frames.values()))


def validate(book, operation, values):
    cmd = COMMANDS.get(operation)
    if not isinstance(values, dict):
        raise InvalidRequest(*INVALID)
    if operation == 'arrange' and all(k.isidentifier() for k in values):
        cmd = Command('建立安排', {k: ('text', k) for k in values}, '在家里单独打开以核对。')
    if not cmd or not values.keys() <= cmd.roles.keys():
        raise InvalidRequest(*INVALID)
    for name, value in values.items():
        kind, _ = cmd.roles[name]
        if not isinstance(value, str) or not value.strip():
            raise InvalidRequest(*INVALID)
        if kind == 'text':
            if text_refs.expand(local(value)) != value:
                raise InvalidRequest(*INVALID)
        elif kind == 'number':
            if not value.isascii() or not value.isdecimal() or len(value) > 19 or not 0 < int(value) < 2**63:
                raise InvalidRequest(*INVALID)
        elif kind == 'vote':
            if value not in ('yes', 'no', 'abstain'):
                raise InvalidRequest(*INVALID)
        else:
            match = text_refs.FRAME.fullmatch(value)
            if not match or match[2] or match[1][0] not in kind:
                raise InvalidRequest(*INVALID)
            if Address.parse(match[1])[:2] != book.origin:
                raise brief.WrongOrigin
    return cmd


class CommandForm:
    """A C fixes values, never a decision. Filling it leaves the original intact."""
    def __init__(self, book, operation, values, *, address=None):
        self.definition = validate(book, operation, values)
        self.book = book
        self.operation = operation
        self.fixed = MappingProxyType(values.copy())
        self.address = address

    def text(self):
        return encode(['command', dict(type=self.operation, values=dict(self.fixed))]).decode()

    def ref(self):
        # Opening an incoming original need not copy its definition into the notebook.
        return intern(self.address) if self.address else save(self.book, 'C', self.text())

    @property
    def vacant(self):
        return self.definition.roles.keys() - self.fixed.keys()

    def filled(self, fields):
        if self.operation == 'arrange':
            raise InvalidRequest(*INVALID)
        roles = self.definition.roles
        values = dict(self.fixed)
        for name, raw in fields:
            if name not in roles or name in values:
                raise InvalidRequest(*INVALID)
            kind = roles[name][0]
            if kind == 'text':
                values[name] = text_refs.expand(raw)
            elif kind in ('number', 'vote'):
                values[name] = raw
            else:
                values[name] = frame(AddressBook().lookup([raw])[raw])
        return self if len(values) == len(self.fixed) else CommandForm(self.book, self.operation, values)

    def request(self, *, confirmation=None):
        if self.operation == 'arrange':
            raise InvalidRequest(*INVALID)
        cmd = self.definition
        if missing := self.vacant:
            raise InvalidRequest('incomplete_command', '尚未填写：' + '、'.join(sorted(missing)))
        if cmd.consent and confirmation != cmd.consent:
            raise InvalidRequest('confirmation_required', f"{cmd.effect} 核对后请在末尾亲自写 确认={cmd.consent} '!'。")
        return _member_request(self)

    def check_enclosure(self):
        """Only an arrangement can carry questions along with its fixed values."""
        questions = set()
        allowed = 'UDIVHKA'
        if self.operation == 'arrange':
            allowed += 'Q'
            for value in self.fixed.values():
                questions.update(cli_questions.frames(value))
            self.book.dependencies(sorted(questions), sharing=True, enclosing=True)
        if any(m[1][0] not in allowed for v in self.fixed.values() for m in text_refs.FRAME.finditer(v)):
            raise InvalidRequest(*LOCAL)
        return questions


def command(book, address):
    text = load(book, address)
    try:
        tag, spec = json.loads(text)
    except (TypeError, ValueError):
        raise InvalidRequest(*INVALID) from None
    if (tag != 'command' or not isinstance(spec, dict) or spec.keys() != {'type', 'values'}
            or not isinstance(spec['type'], str) or encode([tag, spec]).decode() != text):
        raise InvalidRequest(*INVALID)
    return CommandForm(book, spec['type'], spec['values'], address=address)


def read_fields(form, pairs, mode):
    """Only the present reader's terminal decision may carry a confirmation."""
    fields = []
    confirmation = None
    for pair in pairs:
        name, _, raw = pair.partition('=')
        if name == '确认':
            if mode != '!' or confirmation is not None or not raw or raw != form.definition.consent:
                raise InvalidRequest(*INVALID)
            confirmation = raw
            continue
        if form.operation == 'make-promise' and name in ('告示', '引据', '公会', '空间'):
            if raw[1:2] != {'告示': 'I', '引据': 'V', '公会': 'G', '空间': 'S'}[name]:
                raise InvalidRequest(*INVALID)
            name = '对象'
        fields.append((name, raw))
    return form.filled(fields), confirmation


def preview(form, *, explore=False):
    cmd = form.definition
    roles = [dict(name=name, kind=kind, value=local(form.fixed[name]) if name in form.fixed else None)
             for name, (kind, _) in cmd.roles.items()]
    result = dict(command_id=form.ref(), title=cmd.title, roles=roles, effect=cmd.effect, consent=cmd.consent)
    if explore and form.operation != 'arrange':
        result['help'] = "用 角色=值 填写。核对内容和受众后，决定实施才在末尾单独加 '!'。"
        if cmd.advance:
            scope = '，正文和收件人须预先确定' if form.operation == 'dm' else ''
            result['help'] += ' 若家里已获许可，可安排届时实施' + scope + '。'
        else:
            result['help'] += ' 家里只能提前准备这条命令，不能代为实施。'
        result['paths'] = [dict(title='可能建立 · ' + RELATIONS[n][0], ref=intern(Address(*form.book.origin, 'K', n)))
                           for n in ESTABLISHES.get(form.operation, ())]
    return result


def _member_request(form):
    # No part of the submitted text is reparsed as command line syntax.
    operation = form.operation
    request = dict(action=operation, key=None)
    for name, value in form.fixed.items():
        kind, field = form.definition.roles[name]
        value = int(value) if kind == 'number' else local(value)
        if field == 'target':
            field = {'I': 'issue_id', 'V': 'subject_promise_id', 'G': 'guild_id', 'S': 'space_id'}[value[1]]
        if field.endswith('_ids'):
            value = [value]
        elif field == 'role':
            value = value.split(',')
        elif field == 'pairs':
            value = value.splitlines()
        request[field] = value
    if operation in ('poll-vote', 'space-vote'):
        request.update(action='poll-vote', with_reason=False)
        request['share_with_group' if operation == 'poll-vote' else 'share_with_space'] = True
    elif operation in ('publish-article', 'revise'):
        request.update(action='publish-article', share_with_guild=True)
        if operation == 'revise':
            origin = form.book.origin
            request['guild_id'] = intern(Address(*origin, 'G', origin[1]))
            request['relations'] = [dict(source_article_id=request.pop('original'), relation='revision')]
    elif operation in ('write-draft', 'continue-draft'):
        request.update(action='write-draft', share_with_future=True)
    elif operation == 'publish-profile':
        request['skills'] = [request['skills']]
    elif operation == 'ask':
        request.update(save_only=True, before=None)
    return request


def relation_info(book, key):
    if key in RELATIONS:
        title, roles = RELATIONS[key]
        return title, dict(role.split(':') for role in roles.split())
    if cached := book.stored('K:' + hex_id(key)):
        info = json.loads(cached[0])
        return info['title'], {r['name']: r['kind'] for r in info['roles']}
    return '', {}


def bound_address(book, value, kind):
    ref = text_refs.FRAME.fullmatch(value)
    if not ref or ref[1][0] != kind or ref[2]:
        raise InvalidRequest(*INVALID)
    address = Address.parse(ref[1])
    if address[:2] != book.origin:
        raise brief.WrongOrigin
    return address


def bind(book, address, pairs, place=None, page_size=5):
    data = dict(relation_id=intern(address), pairs=pairs)
    if place:
        data['place'] = place
    target = brief.Target()
    cli_refs.relations(target, 'find', data)
    if target.origin != book.origin:
        raise brief.WrongOrigin
    bindings = data['bindings']
    action = 'ask' if 'sql' in data else 'find'
    fields = {}
    if address.kind == 'K':
        _, fields = relation_info(book, address.object_id)
        if address.object_id == EFFECTS:
            if place:
                raise InvalidRequest(*INVALID)
            action, data = 'effects', {}
    elif saved := book.stored(hex_id(address.object_id)):
        source, args = json.loads(saved[0])
        if source == 'promises' and args.get('include_spaces'):
            # A particular board fixes the audience. Preserve the personal and
            # outstanding predicates, not the cross-board enumeration mode.
            if len(bindings) != 1 or bindings[0]['name'] != '告示':
                raise InvalidRequest(*INVALID)
            issue = bound_address(book, bindings[0]['value'], 'I')
            del args['include_spaces']
            args['issue_id'] = hex_id(issue.object_id)
            return save(book, 'Q', cli_questions.describe(source, args, {}), page_size)
        if source in cli_questions.TABLES:
            action, data = source, args
            fields = cli_questions.TABLES[source]
            bindings = args.get('bindings', []) + bindings
    names = {p['name'] for p in bindings}
    if len(names) != len(bindings) or fields and not names <= fields.keys():
        raise InvalidRequest(*INVALID)
    for pair in bindings:
        # A K column denotes the same set as the column of its unbound question.
        match = text_refs.FRAME.fullmatch(pair['value'])
        if match and match[1][0] == 'K' and match[2]:
            source = Address.parse(match[1])
            if source[:2] != book.origin:
                raise brief.WrongOrigin
            code = bind(book, source, [])
            pair['value'] = frame(AddressBook().lookup([code])[code], match[2])
    data['bindings'] = sorted(bindings, key=lambda p: p['name'])
    return save(book, 'Q', cli_questions.describe(action, data, {}), page_size)


def catalogue(book, action, focus, selected):
    if action == 'effects':
        # Filling a command does not change its operation. Keep the actual C in the answer.
        operations = ESTABLISHES
        if selected:
            address = bound_address(book, selected, 'C')
            operations = [command(book, address).operation]
        for op in operations:
            code = selected or text_refs.expand(CommandForm(book, op, {}).ref())
            for n in ESTABLISHES.get(op, ()):
                yield {'命令': code, '关系': frame(Address(*book.origin, 'K', n))}
        return
    for op, cmd in COMMANDS.items():
        for name, (kind, _) in cmd.roles.items():
            if focus and focus[2] not in kind:
                continue
            code = CommandForm(book, op, {name: focus} if focus else {}).ref()
            yield {'命令': text_refs.expand(code), '名称': f"'{cmd.title}'", '角色': f"'{name}'", '类型': f"'{kind}'"}


def reviews(book):
    query = dict(personal='review')
    while True:
        status, page = book.fetch('promises', query)
        if status != 200:
            raise InvalidRequest(page.get('error', 'unavailable'), '未能核对确认邀请。')
        if brief.origin_of(page) != book.origin:
            raise brief.WrongOrigin
        for row in page['items']:
            if not row.get('delivery_id'):
                continue
            def ref(kind, field):
                return frame(Address(*book.origin, kind, int(row[field], 16)))
            values = {'交付凭据': ref('E', 'delivery_id'), '资金承诺': ref('V', 'promise_id')}
            code = CommandForm(book, 'confirm-delivery', values).ref()
            yield {'工作承诺': ref('V', 'subject_promise_id'), '资金承诺': values['资金承诺'],
                   '交付凭据': values['交付凭据'], '确认此项': text_refs.expand(code)}
        if not page.get('next_before'):
            return
        query['before'] = page['next_before']


def choices(book, action, args, role, skip, limit):
    """The local catalogue is a relation over the installed operations, not a list of grants."""
    fields = cli_questions.TABLES[action]
    filters = {p['name']: p['value'] for p in args.get('bindings', ())}
    if not filters.keys() <= fields.keys() or role and role not in fields:
        raise InvalidRequest(*INVALID)
    focus = args.get('focus')
    items, seen = [], set()
    rows = reviews(book) if action == 'reviews' else catalogue(book, action, focus, filters.get('命令'))
    for values in rows:
        source = values.get('工作承诺') or values['命令']
        if any(values[k] != v for k, v in filters.items()):
            continue
        if role:
            if values[role] not in seen:
                seen.add(values[role])
                items.append(dict(value=values[role], source=source))
        else:
            items.append(dict(bindings=[dict(name=k, value=v) for k, v in values.items()], source=source))
        if len(items) > skip + limit:
            break
    result = dict(node_id=hex_id(book.origin[0]), guild_id=hex_id(book.origin[1]), items=items[skip:skip+limit],
                  next_before=skip + limit if len(items) > skip + limit else None)
    if not role:
        result['columns'] = [dict(name=k, kind=v) for k, v in fields.items()]
    return 200, result


class Reader(cli_questions.Notebook):
    """Local-only leaves share the regular projection and pagination lifecycle."""
    def fetch(self, action, data):
        if action in cli_questions.TABLES:
            return choices(self, action, data, '', data.get('before', 0), data.get('page_size', 5))
        return super().fetch(action, data)

    def answer(self, key, action, data, text, options, role, position, saved):
        if action in cli_questions.TABLES:
            return choices(self, action, data, role, position.get('before', 0), options.get('page_size', 5))
        return super().answer(key, action, data, text, options, role, position, saved)


def distant(address, suffix):
    """A type is enough to explain a doorway, even without a local membership."""
    code = intern(address)
    paths = [dict(title='整件', ref=code)] if suffix else []
    uses = [COMMANDS[op].title for op in TRAILS.get(address.kind, ())]
    hint = '本机没有原公会的身份。这里只说明类型，不核对原件或权限。'
    if uses:
        hint += '\n常见行动　' + '、'.join(uses)
    return dict(subject=code[:-1] + suffix + '⟭', paths=paths, help=hint + f'\n类型说明　yonder help {code}')


def explore(book, address, suffix):
    kind, key = address.kind, address.object_id
    result = dict(subject=intern(address)[:-1] + suffix + '⟭', paths=[])
    if suffix:
        result['paths'].append(dict(title='整件', ref=intern(address)))
    paths = result['paths']

    def path(title, code):
        paths.append(dict(title=title, ref=code))

    def question(title, action, **args):
        path(title, save(book, 'Q', cli_questions.describe(action, args, {})))

    def relation(n):
        return Address(*book.origin, 'K', n)

    if kind == 'Q':
        text = load(book, address)
        action, args = json.loads(text)
        if action not in cli_questions.PUBLIC | cli_questions.LOCAL:
            raise InvalidRequest(*INVALID)
        canonical = book.cache(encode(['canonical', hex_id(key)])) or hex_id(key)
        result['question_id'] = intern(Address(*book.origin, 'Q', int(canonical, 16)))
        result.update(expression=action, filters=brief.References(book.origin).shorten(args, 'show'))
        aliases = AddressBook().names(address)
        fields = cli_questions.TABLES.get(action, {})
        if action == 'find':
            source = relation(int(args['relation_id'], 16))
            result['title'], fields = relation_info(book, source.object_id)
            path('依据关系', intern(source))
        elif cached := book.stored('columns:' + hex_id(key)):
            fields = {c['name']: c['kind'] for c in json.loads(cached[0])}
        if fields:
            result['columns'] = [f'{aliases.get(n, n)}:{t}' for n, t in fields.items()]
        else:
            result['columns'] = list(cli_questions.FIELDS.get(action, {}))
        if action == 'promises' and args.get('include_spaces'):
            result['help'] = '可填 告示=告示短码，只找展示在那里的承诺。'
        return result
    if kind == 'K':
        title, fields = relation_info(book, key)
        if fields:
            aliases = AddressBook().names(address)
            result.update(title=title, columns=[f'{aliases.get(n, n)}:{t}' for n, t in fields.items()])
            if key == EFFECTS:
                return result
            if key in RELATIONS:
                path('可能建立这类事实的命令', bind(book, relation(EFFECTS), ['关系=' + intern(address)]))
        else:
            result['help'] = '本机尚未见过定义。打开关系可核对角色与出处。'
        if key not in RELATIONS:
            path('发表声明', CommandForm(book, 'relate', {'关系': frame(address)}).ref())
    if suffix:
        if kind in 'DM':
            question('提到这里的原件', 'mentions', targets=[frame(address, suffix)])
            if kind == 'D':
                path('谁也在读这篇文章', 'yonder presence ' + intern(address))
            question('提到整件的原件', 'mentions', targets=[frame(address)])
        return result
    if kind == 'G':
        for n in (1, 2, 3, EFFECTS):
            path(RELATIONS[n][0], intern(relation(n)))
        for title, action in [('名册', 'people'), ('书架', 'search'), ('告示板', 'issues'), ('格式条款', 'clauses'),
                              ('关系目录', 'relations'), ('空间邀请', 'space-offers'), ('未读修订', 'revision-updates')]:
            question(title, action)
        question('我尚未结束的承诺', 'promises', personal='issued', outstanding=True, include_spaces=True)
        question('命令目录', 'choices')
        question('等我确认的邀请', 'promises', personal='review')
        question('等待我确认的交付', 'reviews')
    elif kind == 'D':
        path('直接修订', bind(book, relation(3), ['原文献=' + intern(address)]))
        path('作者', bind(book, relation(1), ['文献=' + intern(address)]))
    elif kind == 'U':
        path('发表的文献', bind(book, relation(1), ['作者=' + intern(address)]))
    elif kind in 'IV':
        field = 'issue_id' if kind == 'I' else 'subject_promise_id'
        question('展示的承诺' if kind == 'I' else '引据它的承诺', 'promises', **{field: hex_id(key)})
    if kind in 'UYRGDFISV':
        code = intern(address)
        path('此刻在哪里' if kind in 'UY' else '谁也在这里', 'yonder presence ' + code)
        if kind == 'Y':
            path('只说给这一轮听', 'yonder say ' + code)
        elif kind in 'GDFISV':
            path('在这里说一句，隐身的人也可能听见', 'yonder say ' + code)
    if kind in 'UDIVHKAM':
        question('提到这里的原件', 'mentions', targets=[frame(address)])
        question('实际参与的关系', 'relations', focus=frame(address))
    if kind != 'G' and any(kind in t for cmd in COMMANDS.values() for t, _ in cmd.roles.values()):
        question('相关命令与角色', 'choices', focus=frame(address))
    if not paths:
        result['help'] = '类型说明　yonder help ' + intern(address)
    # A few paths, not an exhaustive menu. The directory remains queryable.
    for op in TRAILS.get(kind, ()):
        cmd = COMMANDS[op]
        for name, (accepted, _) in cmd.roles.items():
            if kind in accepted:
                path(cmd.title + ' · ' + name, CommandForm(book, op, {name: frame(address)}).ref())
    return result
