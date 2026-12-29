"""Commands fix content, not decisions. A reader can open or keep an original."""
import json
from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType

from . import brief, cli_questions, cli_refs, question, text_refs
from .addresses import Address, AddressBook, address_in
from .answers import Answer
from .cli_request import InvalidRequest
from .common import encode, hex_id


class Advance(Enum):
    """What may still be open when the resident decides to act later."""
    LETTER = '正文和收件人须预先确定；收件人也可填「我」'
    WATCH = '文献可取自届时的答案'

    def accepts(self, fields):
        if self is Advance.LETTER:
            return not fields or fields == {'收件人': '我'}
        return self is Advance.WATCH and fields.keys() <= {'文献'}


@dataclass(frozen=True)
class Command:
    title: str
    roles: dict
    effect: str
    consent: str = ''
    advance: Advance | None = None


# Role names, types and effects belong to the trusted reader, not to the letter.
# The wire contains only the operation and the fixed values, never flags or argv.
COMMANDS = {
    'dm': Command('寄信', {'收件人': ('U', 'member_id'), '正文': ('text', 'body')}, '私信；邮局可读。', advance=Advance.LETTER),
    'send': Command('在会话中发言', {'会话': ('R', 'room_id'), '正文': ('text', 'body')}, '会话成员可见。'),
    'send-space': Command('在空间留言', {'空间': ('S', 'space_id'), '正文': ('text', 'body')}, '空间成员可见。'),
    'chat': Command('在公屏发言', {'公会': ('G', 'guild_id'), '正文': ('text', 'body')}, '全公会可见。', '公开'),
    'watch-article': Command('关注修订', {'文献': ('D', 'article_id')}, '把后续修订列入自己的关注。', advance=Advance.WATCH),
    'unwatch-article': Command('取消关注', {'文献': ('D', 'article_id')}, '不再关注这篇文献。', advance=Advance.WATCH),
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


def intern(address):
    return AddressBook().intern([address])[address]


def validate(origin, operation, values):
    cmd = COMMANDS.get(operation)
    if not isinstance(values, dict):
        raise InvalidRequest(*INVALID)
    if not cmd or not values.keys() <= cmd.roles.keys():
        raise InvalidRequest(*INVALID)
    for name, value in values.items():
        kind, _ = cmd.roles[name]
        if not isinstance(value, str) or not value.strip():
            raise InvalidRequest(*INVALID)
        if kind == 'text':
            if text_refs.expand(text_refs.local(value)) != value:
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
            if Address.parse(match[1])[:2] != origin:
                raise brief.WrongOrigin
    return cmd


@dataclass(frozen=True)
class Original:
    """A C belongs to a guild, not to a particular reader or notebook."""
    origin: tuple

    @property
    def address(self):
        return Address(*self.origin, 'C', int(question.identity(self.text()), 16))


@dataclass(frozen=True)
class CommandForm(Original):
    operation: str
    fixed: dict
    definition: Command = field(init=False, compare=False)

    def __post_init__(self):
        definition = validate(self.origin, self.operation, self.fixed)
        object.__setattr__(self, 'definition', definition)
        object.__setattr__(self, 'fixed', MappingProxyType(self.fixed.copy()))

    def text(self):
        return encode(['command', dict(type=self.operation, values=dict(self.fixed))]).decode()

    @property
    def vacant(self):
        return self.definition.roles.keys() - self.fixed.keys()

    def filled(self, fields):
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
                values[name] = AddressBook().lookup([raw])[raw].frame()
        return self if len(values) == len(self.fixed) else CommandForm(self.origin, self.operation, values)

    def enclosed_questions(self):
        if any(m[1][0] not in 'UDIVHKA' for v in self.fixed.values() for m in text_refs.FRAME.finditer(v)):
            raise InvalidRequest(*LOCAL)
        return set()


@dataclass(frozen=True)
class Recipe(Original):
    """A portable home form. Its consequence can be a whole guild command, never a decision."""
    fields: dict[str, str | CommandForm]
    effects = frozenset(('便', '准备'))

    def __post_init__(self):
        if self.effects <= self.fields.keys():
            raise InvalidRequest(*INVALID)
        frames = {}
        for name, value in self.fields.items():
            if not name.isidentifier() or name in ('动作', '方式') or name.startswith('已填'):
                raise InvalidRequest(*INVALID)
            if isinstance(value, CommandForm) and name in self.effects:
                if value.origin != self.origin:
                    raise brief.WrongOrigin
                value.enclosed_questions()
                for text in value.fixed.values():
                    text_refs.collect(text, frames)
                continue
            if not isinstance(value, str) or not value.strip() or text_refs.SPECIAL.search(value):
                raise InvalidRequest(*INVALID)
            text_refs.collect(value, frames)
        if any(a[:2] != self.origin or a.kind not in 'UDIVHKAQ' for a in frames.values()):
            raise InvalidRequest(*LOCAL)
        object.__setattr__(self, 'fields', MappingProxyType(self.fields.copy()))

    @classmethod
    def from_home(cls, reader, fields):
        def original(name, value):
            if name in cls.effects and value.startswith('⟬C'):
                return command(reader, AddressBook().lookup([value])[value])
            return text_refs.expand(value)
        return cls(reader.origin, {k: original(k, v) for k, v in fields.items()})

    @classmethod
    def unpack(cls, origin, values):
        # The post office checks references in each string. Only the wire is flat.
        fields = values.copy()
        if '动作' in fields:
            effect = fields.pop('方式', None)
            if effect not in cls.effects or cls.effects & fields.keys():
                raise InvalidRequest(*INVALID)
            fixed = {k[2:]: fields.pop(k) for k in list(fields) if k.startswith('已填')}
            fields[effect] = CommandForm(origin, fields.pop('动作'), fixed)
        return cls(origin, fields)

    def text(self):
        values = {}
        for name, value in self.fields.items():
            if isinstance(value, CommandForm):
                values.update(方式=name, 动作=value.operation)
                values.update({'已填' + k: v for k, v in value.fixed.items()})
            else:
                values[name] = value
        return encode(['command', dict(type='arrange', values=values)]).decode()

    def enclosed_questions(self):
        return {ref for v in self.fields.values() if isinstance(v, str) for ref in question.frames(v)}

    @property
    def enclosed(self):
        return next((v for v in self.fields.values() if isinstance(v, CommandForm)), None)

    def local(self, notes):
        return {k: keep(notes, v) if isinstance(v, CommandForm) else text_refs.local(v)
                for k, v in self.fields.items()}

    def preview(self, notes):
        roles = [dict(name=k, kind='C' if isinstance(self.fields[k], CommandForm) else 'text', value=v)
                 for k, v in self.local(notes).items()]
        result = dict(command_id=intern(self.address), title='随信的做法', roles=roles, effect='在家里打开，可另填或建立安排。')
        if self.enclosed:
            result['enclosed'] = preview(self.enclosed)
        return result


def keep(notes, form):
    if form.origin != notes.origin:
        raise brief.WrongOrigin
    text = form.text()
    slot = 'C:' + question.identity(text)
    prior = notes.stored(slot)
    if not prior or prior[0] != text:
        notes.store(slot, text, {})
    return intern(form.address)


def command_code(notes, operation, values):
    return keep(notes, CommandForm(notes.origin, operation, values))


def command(reader, address):
    if address.kind != 'C' or address[:2] != reader.origin:
        raise brief.WrongOrigin
    key = hex_id(address.object_id)
    if saved := reader.notes.stored('C:' + key):
        text = saved[0]
    else:
        status, item = reader.send(reader.member, 'question', dict(question_id=key), '')
        if status != 200:
            raise InvalidRequest('unavailable', '原信或定义已不可读。')
        text = item['definition']
    if question.identity(text) != key:
        raise InvalidRequest(*INVALID)
    try:
        tag, spec = json.loads(text)
    except (TypeError, ValueError):
        raise InvalidRequest(*INVALID) from None
    if (tag != 'command' or not isinstance(spec, dict) or spec.keys() != {'type', 'values'}
            or not isinstance(spec['type'], str) or not isinstance(spec['values'], dict)
            or not all(isinstance(v, str) for v in spec['values'].values()) or encode([tag, spec]).decode() != text):
        raise InvalidRequest(*INVALID)
    if spec['type'] == 'arrange':
        return Recipe.unpack(reader.origin, spec['values'])
    return CommandForm(reader.origin, spec['type'], spec['values'])


def fill(form, pairs):
    if not isinstance(form, CommandForm):
        raise InvalidRequest(*INVALID)
    fields = []
    for pair in pairs:
        name, _, raw = pair.partition('=')
        if form.operation == 'make-promise' and name in ('告示', '引据', '公会', '空间'):
            if raw[1:2] != {'告示': 'I', '引据': 'V', '公会': 'G', '空间': 'S'}[name]:
                raise InvalidRequest(*INVALID)
            name = '对象'
        fields.append((name, raw))
    return form.filled(fields)


def preview(form, *, explore=False):
    cmd = form.definition
    roles = [dict(name=name, kind=kind, value=text_refs.local(form.fixed[name]) if name in form.fixed else None)
             for name, (kind, _) in cmd.roles.items()]
    result = dict(command_id=intern(form.address), title=cmd.title, roles=roles, effect=cmd.effect, consent=cmd.consent)
    if explore:
        result['help'] = "用 角色=值 填写。核对内容和受众后，决定实施才在末尾单独加 '!'。"
        if cmd.advance:
            result['help'] += f' 若家里已获许可，可安排届时实施。{cmd.advance.value}。'
        else:
            result['help'] += ' 家里只能提前准备这条命令，不能代为实施。'
        result['paths'] = [dict(title='可能建立 · ' + RELATIONS[n][0], ref=intern(Address(*form.origin, 'K', n)))
                           for n in ESTABLISHES.get(form.operation, ())]
    return result


def relation_info(reader, key):
    if key in RELATIONS:
        title, roles = RELATIONS[key]
        return title, dict(role.split(':') for role in roles.split())
    if cached := reader.notes.stored('K:' + hex_id(key)):
        info = json.loads(cached[0])
        return info['title'], {r['name']: r['kind'] for r in info['roles']}
    return '', {}


def bound_address(reader, value, kind):
    ref = text_refs.FRAME.fullmatch(value)
    if not ref or ref[1][0] != kind or ref[2]:
        raise InvalidRequest(*INVALID)
    address = Address.parse(ref[1])
    if address[:2] != reader.origin:
        raise brief.WrongOrigin
    return address


def bind(reader, address, pairs, place=None, page_size=5):
    data = dict(relation_id=intern(address), pairs=pairs)
    if place:
        data['place'] = place
    target = brief.Target()
    cli_refs.relations(target, 'find', data)
    if target.origin != reader.origin:
        raise brief.WrongOrigin
    bindings = data['bindings']
    action = 'ask' if 'sql' in data else 'find'
    fields = {}
    if address.kind == 'K':
        _, fields = relation_info(reader, address.object_id)
        if address.object_id == EFFECTS:
            if place:
                raise InvalidRequest(*INVALID)
            action, data = 'effects', {}
    elif saved := reader.notes.stored(hex_id(address.object_id)):
        source, args = question.Question(saved[0]).unpack()
        if source == 'promises' and args.get('include_spaces'):
            # A particular board fixes the audience. Preserve the personal and
            # outstanding predicates, not the cross-board enumeration mode.
            if len(bindings) != 1 or bindings[0]['name'] != '告示':
                raise InvalidRequest(*INVALID)
            issue = bound_address(reader, bindings[0]['value'], 'I')
            del args['include_spaces']
            args['issue_id'] = hex_id(issue.object_id)
            return intern(reader.notes.keep(question.describe(source, args), page_size))
        if source in question.TABLES:
            action, data = source, args
            fields = question.TABLES[source]
            bindings = args.get('bindings', []) + bindings
    names = {p['name'] for p in bindings}
    if len(names) != len(bindings) or fields and not names <= fields.keys():
        raise InvalidRequest(*INVALID)
    for pair in bindings:
        # A K column denotes the same set as the column of its unbound question.
        match = text_refs.FRAME.fullmatch(pair['value'])
        if match and match[1][0] == 'K' and match[2]:
            source = Address.parse(match[1])
            if source[:2] != reader.origin:
                raise brief.WrongOrigin
            code = bind(reader, source, [])
            pair['value'] = AddressBook().lookup([code])[code].frame(match[2])
    data['bindings'] = sorted(bindings, key=lambda p: p['name'])
    return intern(reader.notes.keep(question.describe(action, data), page_size))


def catalogue(reader, action, focus, selected):
    if action == 'effects':
        # Filling a command does not change its operation. Keep the actual C in the answer.
        operations = ESTABLISHES
        if selected:
            address = bound_address(reader, selected, 'C')
            operations = [command(reader, address).operation]
        for op in operations:
            code = selected or text_refs.expand(command_code(reader.notes, op, {}))
            for n in ESTABLISHES.get(op, ()):
                yield {'命令': code, '关系': Address(*reader.origin, 'K', n).frame()}
        return
    for op, cmd in COMMANDS.items():
        for name, (kind, _) in cmd.roles.items():
            if focus and focus[2] not in kind:
                continue
            code = command_code(reader.notes, op, {name: focus} if focus else {})
            yield {'命令': text_refs.expand(code), '名称': f"'{cmd.title}'", '角色': f"'{name}'", '类型': f"'{kind}'"}


def reviews(reader):
    query = dict(personal='review')
    while True:
        status, page = reader.fetch('promises', query)
        if status != 200:
            raise InvalidRequest(page.get('error', 'unavailable'), '未能核对确认邀请。')
        if brief.origin_of(page) != reader.origin:
            raise brief.WrongOrigin
        for row in page['items']:
            if not row.get('delivery_id'):
                continue

            def ref(field):
                address = address_in(reader.origin, row, field)
                if not address:
                    raise InvalidRequest(*INVALID)
                return address.frame()

            values = {'交付凭据': ref('delivery_id'), '资金承诺': ref('promise_id')}
            code = command_code(reader.notes, 'confirm-delivery', values)
            yield {'工作承诺': ref('subject_promise_id'), '资金承诺': values['资金承诺'],
                   '交付凭据': values['交付凭据'], '确认此项': text_refs.expand(code)}
        if not page.get('next_before'):
            return
        query['before'] = page['next_before']


def choices(reader, action, args, role, skip, limit):
    """The local catalogue is a relation over the installed operations, not a list of grants."""
    fields = question.TABLES[action]
    filters = {p['name']: p['value'] for p in args.get('bindings', ())}
    if not filters.keys() <= fields.keys() or role and role not in fields:
        raise InvalidRequest(*INVALID)
    focus = args.get('focus')
    items, seen = [], set()
    rows = reviews(reader) if action == 'reviews' else catalogue(reader, action, focus, filters.get('命令'))
    for values in rows:
        source = values.get('工作承诺') or values['命令']
        if any(values[k] != v for k, v in filters.items()):
            continue
        if role:
            if values[role] in seen:
                continue
            seen.add(values[role])
        items.append(Answer(values, source).record(role))
        if len(items) > skip + limit:
            break
    result = dict(node_id=hex_id(reader.origin[0]), guild_id=hex_id(reader.origin[1]), items=items[skip:skip+limit],
                  next_before=skip + limit if len(items) > skip + limit else None)
    if not role:
        result['columns'] = [dict(name=k, kind=v) for k, v in fields.items()]
    return 200, result


class Reader(cli_questions.QuestionReader):
    """Local-only leaves share the regular projection and pagination lifecycle."""
    def fetch(self, action, data):
        if action in question.TABLES:
            return choices(self, action, data, '', data.get('before', 0), data.get('page_size', 5))
        return super().fetch(action, data)

    def project(self, action, data, role, skip):
        if action in question.TABLES:
            return choices(self, action, data, role, skip, data.get('page_size', 5))
        return super().project(action, data, role, skip)
