"""Commands fix content, not decisions. A reader can open or keep an original."""
import json
from dataclasses import dataclass, field, replace
from enum import Enum
from types import MappingProxyType

from . import brief, cli_questions, question, text_refs
from .relation import BUILTINS, REVISED, bound_address, remember
from .addresses import Address, AddressBook, address_in
from .answers import Answer, common
from .cli_request import InvalidRequest
from .enclosures import LOCAL
from .common import SEND_FORMS, encode, hex_id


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
    result: str | None = None  # Only a typed receipt address can feed another step.


# Role names, types and effects belong to the trusted reader, not to the letter.
# The wire contains only the operation and the fixed values, never flags or argv.
COMMANDS = {
    'dm': Command('寄信', {'收件人': ('U', 'member_id'), '正文': ('text', 'body')}, '私信；邮局可读。', advance=Advance.LETTER, result='message_id'),
    'send': Command('在会话中发言', {'会话': ('R', 'room_id'), '正文': ('text', 'body')}, '会话成员可见。', result='message_id'),
    'send-space': Command('在空间留言', {'空间': ('S', 'space_id'), '正文': ('text', 'body')}, '发送时的成员可见；后来加入或重新加入的人看不到。', result='message_id'),
    'chat': Command('在公屏发言', {'公会': ('G', 'guild_id'), '正文': ('text', 'body')}, '全公会可见。', '公开'),
    'watch-article': Command('关注修订', {'文献': ('D', 'article_id')}, '把后续修订列入自己的关注。', advance=Advance.WATCH),
    'unwatch-article': Command('取消关注', {'文献': ('D', 'article_id')}, '不再关注这篇文献。', advance=Advance.WATCH),
    'publish-article': Command('发表文献', {'公会': ('G', 'guild_id'), '标题': ('text', 'title'), '正文': ('text', 'body')}, '署名发表，全公会可见，不能撤回。', '公开', result='article_id'),
    'revise': Command('发表修订', {'原文献': ('D', 'original'), '标题': ('text', 'title'), '正文': ('text', 'body')}, '发表新文献，保留原作。', '公开', result='article_id'),
    'mark-revision': Command('标读修订', {'新文献': ('D', 'revision_id')}, '只标读这一篇修订。'),
    'write-draft': Command('写手稿', {'空间': ('S', 'space_id'), '正文': ('text', 'body')}, '提交不可改写的一版，含后来加入的成员。', '空间分享', result='draft_id'),
    'continue-draft': Command('续写手稿', {'空间': ('S', 'space_id'), '原稿': ('F', 'parent_draft_id'), '正文': ('text', 'body')}, '在指定空间另写一版，不复制原文与授权。', '空间分享', result='draft_id'),
    'create-clause': Command('发布格式条款', {'公会': ('G', 'guild_id'), '标题': ('text', 'title'), '模板': ('text', 'template')}, '向公会提供一种写法，不签署。', '公开', result='clause_id'),
    'publish-profile': Command('自述能力', {'公会': ('G', 'guild_id'), '能力': ('text', 'skills'), '正文': ('text', 'body')}, '替换自己的公开自述，不展示履历。', '公开'),
    'describe-object': Command('给物件写说明', {'物件': ('O', 'object_id'), '正文': ('text', 'body')}, '替换直接持有物的公开说明，署名随物保留。', '公开'),
    'ask': Command('留下问题', {'公会': ('G', 'place'), '查询': ('text', 'sql')}, '把 SELECT 和条件交给公会检查；保存问题，不执行查询。'),
    'post-issue': Command('张贴告示', {'地点': ('GS', 'destination'), '标题': ('text', 'title'), '正文': ('text', 'body')}, '向所选公会或空间张贴，不能改写。', '张贴', result='issue_id'),
    'close-issue': Command('关闭告示', {'告示': ('I', 'issue_id')}, '关闭后不能重开，不代表验收。'),
    'make-promise': Command('签署承诺', {'对象': ('GISV', 'target'), '声明': ('text', 'statement')}, '以本人身份签署；与对象同范围可见。告示上会展示，引据承诺会留下出处。', result='promise_id'),
    'attach-promise': Command('展示承诺', {'告示': ('I', 'issue_id'), '承诺': ('V', 'promise_id')}, '只改变展示，不改变受众。'),
    'detach-promise': Command('撤下展示', {'告示': ('I', 'issue_id'), '承诺': ('V', 'promise_id')}, '不撤回原承诺。'),
    'withdraw-promise': Command('撤回承诺', {'承诺': ('V', 'promise_id')}, '原签名仍可查阅。'),
    'fulfil-promise': Command('交付', {'承诺': ('V', 'promise_id'), '正文': ('text', 'body')}, '一次性交付，不可修改。', '交付'),
    'confirm-delivery': Command('确认交付', {'交付凭据': ('E', 'delivery_id'), '资金承诺': ('V', 'promise_ids')}, '不可撤销；最后一份确认会立即付款。', '确认交付'),
    'create-object': Command('创造唯一物', {'公会': ('G', 'guild_id')}, '从自己的钱包消耗 1 G，得到一件唯一物。', '创造', result='object_id'),
    'give-object': Command('交付唯一物', {'物品': ('O', 'object_id'), '接收人': ('U', 'member_id')}, '移交随身物，连同公印、钥匙等附带的能力。不能自行取回。', '交付物品', result='object_id'),
    'unfix-object': Command('凭同意解开交付', {'物品': ('O', 'object_id'), '空间': ('S', 'space_id'), '同意': ('E', 'release_id'), '接收人': ('U', 'recipient_id')}, '须在场。使用这一次同意，物品连同钥匙和附带的能力一起交出。', '解开交付', result='object_id'),
    'open-interior': Command('开辟内部空间', {'物品': ('O', 'object_id'), '名称': ('text', 'title')}, '从自己的钱包消耗 1 G，开辟空间并取得邀请凭物。', '开辟', result='space_id'),
    'grant-entry': Command('赋予进入资格', {'空间': ('S', 'space_id'), '居民': ('U', 'member_id')}, '给对方本人进入资格，不替对方进入。', '赋予'),
    'create-fund': Command('建立基金', {'公会': ('G', 'guild_id'), '金额': ('number', 'amount_g')}, '公开收支，另付 1 G 创造公印。', '出资', result='object_id'),
    'back-promise': Command('出资保障', {'工作承诺': ('V', 'work_id'), '受益人': ('U', 'recipient_id'), '声明': ('text', 'statement'), '金额': ('number', 'amount_g'), '期限秒': ('number', 'duration_seconds'), '确认人': ('U', 'reviewer_ids')}, '立即划出资金保管，全体确认后付款。', '出资', result='promise_id'),
    'poll-vote': Command('群内表决', {'提案': ('L', 'poll_id'), '选择': ('vote', 'choice')}, '实名投票 yes、no 或 abstain，截止后群内可见。', '群内公开'),
    'space-vote': Command('空间表决', {'提案': ('L', 'poll_id'), '选择': ('vote', 'choice')}, '实名投票 yes、no 或 abstain，正常截止后仍在场的原选民可见。', '空间表决'),
    'read-chat': Command('标为已读', {'信件': ('M', 'message_ids')}, '只标读这一封。'),
    'define-relation': Command('定义关系', {'公会': ('G', 'guild_id'), '名称': ('text', 'title'), '角色': ('text', 'role')}, '角色写成 作者:U,文献:D。定义永久公开。', '公开', result='relation_id'),
    'relate': Command('发表声明', {'关系': ('K', 'relation_id'), '填写': ('text', 'pairs')}, '按角色=值逐行填写。仅供居民定义的关系，全公会可见，不能撤回。', '公开', result='assertion_id'),
}

JOINT = frozenset({'give-object', 'unfix-object', 'grant-entry', 'confirm-delivery'})
INVALID = ('invalid_form', '请核对命令定义、角色、值的类型和所属公会；不可重复填写。')


def effects(operation):
    """A form can specialize an API operation, never promise its result."""
    action = {'revise': 'publish-article', 'continue-draft': 'write-draft', 'describe-object': 'publish-profile'}.get(operation, operation)
    if action in SEND_FORMS:
        action = 'send'
    for relation in BUILTINS.values():
        if action not in relation.established_by:
            continue
        if action == 'send':
            if 'M' in relation.roles.values() and COMMANDS[operation].result != 'message_id':
                continue
            if 'text' in relation.roles.values() and operation != 'publish-profile':
                continue  # Only the self-description supplies skills.
        if relation is REVISED and operation != 'revise':
            continue  # Only this form supplies a source article.
        if operation == 'poll-vote':
            continue  # The installed ballots carry no prose.
        yield relation


ESTABLISHES = {op: links for op in COMMANDS if (links := tuple(effects(op)))}


def roles_for(kind=None):
    """The directory and the original offer exactly the same bindings."""
    for op, cmd in COMMANDS.items():
        for name, (accepted, _) in cmd.roles.items():
            if kind is None or kind in accepted:
                yield op, cmd, name, accepted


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
            if not match or match[2]:
                raise InvalidRequest(*INVALID)
            address = Address.parse(match[1])
            if address[:2] != origin:
                raise brief.WrongOrigin
            if kind == 'O' and address.tag in ('O', 'z'):
                # Name the object by its birth mark. A method is never a parcel.
                values[name] = address._replace(tag='z').frame()
            elif address.tag not in kind:
                raise InvalidRequest(*INVALID)
    return cmd


@dataclass(frozen=True)
class Original:
    """A C belongs to a guild, not to a particular reader or notebook."""
    origin: tuple

    def text(self):
        return encode(['command', dict(type=self.operation, values=self.wire)]).decode()

    @property
    def address(self):
        return Address(*self.origin, 'C', int(question.identity(self.text()), 16))


@dataclass(frozen=True)
class CommandForm(Original):
    operation: str
    fixed: dict
    sources: dict = field(default_factory=dict)  # A column to choose from, never a value or a grant.
    definition: Command = field(init=False, compare=False)

    def __post_init__(self):
        values = dict(self.fixed)
        object.__setattr__(self, 'definition', validate(self.origin, self.operation, values))
        object.__setattr__(self, 'fixed', MappingProxyType(values))
        object.__setattr__(self, 'sources', MappingProxyType(dict(self.sources)))
        for name, ref in self.sources.items():
            match = text_refs.FRAME.fullmatch(ref)
            if not match or match[1][0] != 'Q' or not match[2] or not match[2][1:].isidentifier():
                raise InvalidRequest(*INVALID)
            if Address.parse(match[1]).origin != self.origin:
                raise brief.WrongOrigin
            if name in values or not self.accepts(name, '*'):
                raise InvalidRequest(*INVALID)

    @property
    def wire(self):
        return self.fixed | {'取_' + k: v for k, v in self.sources.items()}

    @classmethod
    def unpack(cls, origin, operation, values):
        fixed = dict(values)
        sources = {k[2:]: fixed.pop(k) for k in values if k.startswith('取_')}
        return cls(origin, operation, fixed, sources)

    def enclosed_questions(self):
        # A column is an explicit dependency. A Q buried in prose is not.
        if any(m[1][0] not in 'UDIVHKAZz' for v in self.fixed.values() for m in text_refs.FRAME.finditer(v)):
            raise InvalidRequest(*LOCAL)
        return set(question.frames(dict(self.sources)))

    def accepts(self, name, kind):
        """Only address roles and literal citations can receive an address."""
        accepted, field = self.definition.roles.get(name, ('', ''))
        if field in ('body', 'statement'):
            accepted = 'UDIVHKA'
        return accepted.isupper() and (kind == '*' or kind in accepted)

    def local(self, name):
        kind, field = self.definition.roles[name]
        if kind == 'O':
            mark = Address.parse(text_refs.FRAME.fullmatch(self.fixed[name])[1])
            return intern(mark._replace(tag='O'))
        return text_refs.local(self.fixed[name], sql=field == 'sql')

    @property
    def vacant(self):
        return self.definition.roles.keys() - self.fixed.keys() - self.sources.keys()

    def place_role(self, kind):
        """Only an open destination, never an article, beneficiary or subject of a promise."""
        for role, (accepted, field) in self.definition.roles.items():
            if role in self.vacant and kind in accepted and field in ('space_id', 'room_id', 'guild_id', 'destination'):
                return role

    def effect(self, here=None):
        """A guide can suggest a destination, but cannot describe its audience for us."""
        if self.operation == 'post-issue':
            if target := self.fixed.get('地点'):
                here = Address.parse(text_refs.FRAME.fullmatch(target)[1]).kind
            if here == 'G':
                return '全公会可见，包括后来加入的居民。'
            if here == 'S':
                return '仅该空间的成员可见，包括后来加入的人。'
        return self.definition.effect

    def filled(self, fields):
        roles = self.definition.roles
        values = dict(self.fixed)
        for name, raw in fields:
            if name not in roles or name in values:
                raise InvalidRequest(*INVALID)
            kind, field = roles[name]
            if field == 'sql':
                values[name] = text_refs.expand_sql(raw)
            elif kind == 'text':
                values[name] = text_refs.expand(raw)
            elif kind in ('number', 'vote'):
                values[name] = raw
            else:
                values[name] = AddressBook().lookup([raw])[raw].frame()
        if self.operation == 'relate' and '填写' in values and '填写' not in self.fixed:
            values['填写'] = statement(self.origin, values, local=False)
        return replace(self, fixed=values) if len(values) != len(self.fixed) else self


@dataclass(frozen=True)
class Recipe(Original):
    """A portable home form. Its consequence can be a whole guild command, never a decision."""
    operation = 'arrange'
    fields: dict[str, 'str | CommandForm | Steps']
    effects = frozenset(('便', '准备'))

    def __post_init__(self):
        if self.effects <= self.fields.keys():
            raise InvalidRequest(*INVALID)
        frames = {}
        for name, value in self.fields.items():
            if not name.isidentifier() or name in ('动作', '方式') or name.startswith('已填'):
                raise InvalidRequest(*INVALID)
            if isinstance(value, (CommandForm, Steps)) and name in self.effects:
                if name != '准备' and (isinstance(value, Steps) or value.sources):
                    raise InvalidRequest(*INVALID)
                if value.origin != self.origin:
                    raise brief.WrongOrigin
                value.enclosed_questions()
                for text in value.wire.values():
                    text_refs.collect(text, frames)
                continue
            if not isinstance(value, str) or not value.strip() or text_refs.SPECIAL.search(value):
                raise InvalidRequest(*INVALID)
            text_refs.collect(value, frames)
        if any(a.origin not in (None, self.origin) or a.kind not in 'UDIVHKAQZ' for a in frames.values()):
            raise InvalidRequest(*LOCAL)
        object.__setattr__(self, 'fields', MappingProxyType(self.fields.copy()))

    @classmethod
    def from_home(cls, reader, fields):
        def original(name, value):
            if name in cls.effects and value.startswith('⟬C'):
                return reader.command(AddressBook().lookup([value])[value])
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
            fields[effect] = method(origin, fields.pop('动作'), fixed)
        return cls(origin, fields)

    @property
    def wire(self):
        values = {}
        for name, value in self.fields.items():
            if isinstance(value, Original):
                values.update(方式=name, 动作=value.operation)
                values.update({'已填' + k: v for k, v in value.wire.items()})
            else:
                values[name] = value
        return values

    def enclosed_questions(self):
        refs = {ref for v in self.fields.values() if isinstance(v, str) for ref in question.frames(v)}
        return refs | self.enclosed.enclosed_questions() if self.enclosed else refs

    @property
    def enclosed(self):
        return next((v for v in self.fields.values() if isinstance(v, Original)), None)

    def local(self, notes):
        return {k: keep(notes, v) if isinstance(v, Original) else text_refs.local(v)
                for k, v in self.fields.items()}

    def preview(self, notes):
        roles = [dict(name=k, kind='C' if isinstance(self.fields[k], Original) else 'text', value=v)
                 for k, v in self.local(notes).items()]
        result = dict(command_id=intern(self.address), title='随信的做法', roles=roles, effect='在家里打开，可另填或建立安排。')
        if self.enclosed:
            result['enclosed'] = preview(self.enclosed)
        return result


@dataclass(frozen=True)
class Steps(Original):
    """Linked steps need separate decisions. Independent inputs may be signed together."""
    forms: tuple[CommandForm, ...]
    links: tuple[str, ...] | None

    @property
    def operation(self):
        return 'together' if self.links is None else 'steps'

    @property
    def consent(self):
        return '+'.join(form.definition.consent for form in self.forms)

    def __post_init__(self):
        if len(self.forms) < 2 or self.links is not None and len(self.links) != len(self.forms) - 1:
            raise InvalidRequest(*INVALID)
        for form in self.forms:
            if not isinstance(form, CommandForm) or form.origin != self.origin:
                raise InvalidRequest(*INVALID)
        if self.links is None:
            if any(form.operation not in JOINT for form in self.forms):
                raise InvalidRequest('invalid_link', '可一起办的是交付物品、凭同意解开交付、赋予进入资格和确认付款。')
            return
        for previous, role, following in zip(self.forms, self.links, self.forms[1:]):
            if role not in following.vacant or not previous.definition.result:
                raise InvalidRequest('invalid_link', '请把上一步的结果接到下一步的空角色。')
            kind = brief.TYPE[previous.definition.result]
            if not following.accepts(role, kind):
                raise InvalidRequest('invalid_link', f'下一步的「{role}」不能填入 {kind}。')

    @property
    def wire(self):
        # Keep every value (including its address frames) visible to the same
        # audience checks as a single command. No nested strings to interpret.
        values = {}
        for i, form in enumerate(self.forms):
            values[f'动作{i}'] = form.operation
            if i and self.links:
                values[f'接入{i}'] = self.links[i - 1]
            values.update({f'填{i}_{k}': v for k, v in form.wire.items()})
        return values

    @classmethod
    def unpack(cls, origin, values, *, joint):
        fixed = {}
        for key, value in values.items():
            if key.startswith('填'):
                index, _, role = key[1:].partition('_')
                fixed.setdefault(index, {})[role] = value
        count = sum(key.startswith('动作') for key in values)
        forms = tuple(CommandForm.unpack(origin, values.get(f'动作{i}'), fixed.get(str(i), {})) for i in range(count))
        return cls(origin, forms, None if joint else tuple(values.get(f'接入{i}') for i in range(1, count)))

    def enclosed_questions(self):
        return {ref for form in self.forms for ref in form.enclosed_questions()}

    def start_with(self, first):
        return Steps(self.origin, (first, *self.forms[1:]), self.links)

    def rest(self, receipt):
        if brief.origin_of(receipt) != self.origin:
            raise brief.WrongOrigin
        address = address_in(self.origin, receipt, self.forms[0].definition.result)
        if not address:
            raise InvalidRequest(*INVALID)
        second = self.forms[1]
        filled = replace(second, fixed=second.fixed | {self.links[0]: address.frame()})
        return sequence((filled, *self.forms[2:]), self.links[1:])


def method(origin, operation, values):
    if operation in ('steps', 'together'):
        return Steps.unpack(origin, values, joint=operation == 'together')
    return CommandForm.unpack(origin, operation, values)


def sequence(forms, links):
    return Steps(forms[0].origin, forms, links) if links else forms[0]


def compose(left, right, role=None):
    def parts(form):
        if isinstance(form, Steps):
            if (role is None) != (form.links is None):
                raise InvalidRequest('invalid_link', '不能把分步决定改成一次实施。可用 --step 单独取出一步。')
            return form.forms, form.links
        if not isinstance(form, CommandForm):
            raise InvalidRequest(*INVALID)
        return (form,), ()

    a, before = parts(left)
    b, after = parts(right)
    if role is None:
        return Steps(left.origin, a + b, None)
    return sequence(a + b, (*before, role, *after))


def edit(form, items, change):
    """Address roles the same way when filling, reopening or connecting a column."""
    steps = isinstance(form, Steps)
    forms = list(form.forms) if steps else [form]
    edits = {}
    for item in items:
        name, sep, value = item.partition('=')
        number, dot, role = name.rpartition('.')
        index = int(number) - 1 if dot else 0
        if not 0 <= index < len(forms) or dot and not steps:
            raise InvalidRequest('invalid_form', '请核对组合做法的步骤序号。')
        edits.setdefault(index, []).append(role + sep + value)
    for index, fields in edits.items():
        forms[index] = change(forms[index], fields)
    return replace(form, forms=tuple(forms)) if steps else forms[0]


def reopen(part, fields):
    if len(set(fields)) != len(fields) or not set(fields) <= part.fixed.keys() | part.sources.keys():
        raise InvalidRequest('invalid_form', '只能留空已经填过或接入答案列的角色，每个角色写一次。')
    return replace(part, fixed={k: v for k, v in part.fixed.items() if k not in fields},
                   sources={k: v for k, v in part.sources.items() if k not in fields})


def revise(form, pairs, blanks):
    return edit(form, blanks or pairs, reopen if blanks else fill)


def openings(form, kind):
    """Only unoccupied inputs, including those beyond the first decision."""
    if isinstance(form, Recipe):
        return
    steps = isinstance(form, Steps)
    for i, part in enumerate(form.forms if steps else (form,)):
        linked = form.links[i - 1] if i and form.links else None
        for name in part.definition.roles:
            if name != linked and name in part.vacant and part.accepts(name, kind):
                yield f'{i + 1}.{name}' if steps else name


def suggest(point, form, names):
    """Offer a column, not a snapshot. Even an empty column can be shared."""
    def connect(part, roles):
        if (len(set(roles)) != len(roles) or not set(roles) <= part.vacant
                or not all(part.accepts(name, point.kind) for name in roles)):
            raise InvalidRequest('invalid_link', '请把答案列接到类型相合的空角色。')
        return replace(part, sources=part.sources | dict.fromkeys(roles, point.ref))

    if not isinstance(form, (CommandForm, Steps)) or not point.role:
        raise InvalidRequest(*INVALID)
    return edit(form, names, connect)


def pick(reader, form, pairs):
    """Choose by stable address, never row number. Compare locally; store only the choice."""
    values = {p.partition('=')[2] for p in pairs}
    if len(values) != 1:
        raise InvalidRequest('invalid_link', '每次选一个地址，可填入多处。')
    code = values.pop()
    address = AddressBook().lookup([code])[code]
    if address.origin != reader.origin:
        raise brief.WrongOrigin
    refs = set()

    def choose(part, names):
        for name in names:
            if name not in part.sources or not part.accepts(name, address.kind):
                raise InvalidRequest('invalid_link', '请指定接入答案列且类型相合的角色。')
            refs.add(part.sources[name])
        return replace(reopen(part, names), fixed=part.fixed | dict.fromkeys(names, address.frame()))

    result = edit(form, [p.partition('=')[0] for p in pairs], choose)
    if len(refs) != 1:
        raise InvalidRequest('invalid_link', '请一次从同一列选择。')
    source, role = next(question.frames(refs.pop()))
    reading = reader.inspect(source)
    if reading.columns().get(role) not in (address.kind, '*'):
        raise InvalidRequest('invalid_link', '请核对原问题、答案列和所选地址的类型。')
    for status, rows in reading.projection(role):
        if status != 200:
            raise InvalidRequest('unavailable', '现在无法核对答案，未填写。')
        if any(row['value'] == address.frame() for row in rows):
            return result
    raise InvalidRequest('not_an_answer', '当前可见答案中没有这个地址。请重新打开这一列。')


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


def statement(origin, values, *, local):
    """Only headings belong to the relation. Keep every value and line ending intact."""
    text = values['填写']
    if '关系' not in values:
        return text
    names = AddressBook().names(bound_address(origin, values['关系'], 'K'))
    translate = names.label if local else names.role

    def line(text):
        key, sep, rest = text.partition('=')
        return translate(key) + sep + rest

    return ''.join(map(line, text.splitlines(keepends=True)))


def preview(form):
    if isinstance(form, Steps):
        parts = []
        for i, step in enumerate(form.forms):
            item = describe_step(step)
            if i and form.links:
                item['into'] = form.links[i - 1]
            if form.links is None:
                item.pop('consent')
                item.pop('produces', None)
                if step.operation == 'confirm-delivery':
                    item['effect'] = '这笔资金必须当场实付。否则不留确认，整组都不实施。'
            parts.append(item)
        if form.links is None:
            return dict(command_id=intern(form.address), title='一起办', steps=parts,
                        help=f"先填完每一步，再核对整组。用 2.角色=值 改第二步。全部生效或全部不办：确认={form.consent} '!'。")
        return dict(command_id=intern(form.address), title='接着做', steps=parts,
                    help="用 2.角色=值 改第二步，--step 序号 单独取出一步。每次 '!' 只实施第一步，核对回执后再决定。")
    return dict(command_id=intern(form.address), **describe_step(form))


def describe_step(form):
    cmd = form.definition
    roles = []
    for name, (kind, _) in cmd.roles.items():
        value = None
        if name in form.fixed:
            value = (text_refs.local(statement(form.origin, form.fixed, local=True))
                     if cmd.roles[name][1] == 'pairs' else form.local(name))
        role = dict(name=name, kind=kind, value=value)
        if name in form.sources:
            role['choose_from'] = text_refs.local(form.sources[name])
        roles.append(role)
    result = dict(title=cmd.title, roles=roles, effect=form.effect(), consent=cmd.consent)
    if field := cmd.result:
        result['produces'] = brief.TYPE[field]
    return result


def catalogue(reader, action, focus, selected):
    if action == 'effects':
        # Filling a command does not change its operation. Keep the actual C in the answer.
        operations = ESTABLISHES
        if selected:
            address = bound_address(reader.origin, selected, 'C')
            form = reader.command(address)
            if not isinstance(form, CommandForm):
                return  # No single effect describes a plan.
            operations = [form.operation]
        for op in operations:
            code = selected or text_refs.expand(command_code(reader.notes, op, {}))
            for relation in ESTABLISHES.get(op, ()):
                yield {'命令': code, '关系': relation.address(reader.origin).frame()}
        return
    for op, cmd, name, kind in roles_for(focus[2] if focus else None):
        code = command_code(reader.notes, op, {name: focus} if focus else {})
        yield {'命令': text_refs.expand(code), '名称': f"'{cmd.title}'", '角色': f"'{name}'", '类型': f"'{kind}'"}


def reviews(reader):
    for status, page in reader.pages('promises', dict(personal='review')):
        if status != 200:
            raise InvalidRequest(page.get('error', 'unavailable'), '未能核对确认邀请。')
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


def directions(reader, args):
    """Only request definitions. The guild need not know which column we have in mind."""
    for status, page in reader.pages('relations', {}):
        if status != 200:
            raise InvalidRequest(page.get('error', 'unavailable'), '未能读到关系目录。')
        for info in page['items']:
            relation = BUILTINS.get(int(info['relation_id'], 16)) or remember(reader.notes, info)
            address = relation.address(reader.origin)
            scope = args.get('scope')
            base = {'关系': address.frame(), '名称': "'" + relation.title.replace("'", "''") + "'"}
            for role in relation.accepting(args['kind'], scope):
                if 'other' not in args:
                    query = relation.along(role, args['focus'], scope)
                    yield base | {'作为': f"'{role}'", '接着问': reader.notes.keep(query).frame()}
                    continue
                for other in relation.accepting(args['other_kind'], scope):
                    if role != other:
                        query = relation.search([dict(name=role, value=args['focus']),
                                                 dict(name=other, value=args['other'])], scope)
                        yield base | {'左角色': f"'{role}'", '右角色': f"'{other}'", '接着问': reader.notes.keep(query).frame()}


def choices(reader, action, args):
    """The local catalogue is a relation over the installed operations, not a list of grants."""
    fields = question.TABLES[action]
    filters = {p['name']: p['value'] for p in args.get('bindings', ())}
    if not filters.keys() <= fields.keys():
        raise InvalidRequest(*INVALID)
    if action in ('directions', 'bridges'):
        rows = directions(reader, args)
    elif action == 'reviews':
        rows = reviews(reader)
    else:
        rows = catalogue(reader, action, args.get('focus'), filters.get('命令'))
    source = next(iter(fields))
    items = (Answer(row, row[source]).record()
             for row in rows if all(row[k] == v for k, v in filters.items()))
    yield 200, dict(node_id=hex_id(reader.origin[0]), guild_id=hex_id(reader.origin[1]), items=items)


class Reader(cli_questions.QuestionReader):
    """Local-only leaves share the regular projection and pagination lifecycle."""
    def command(self, address):
        if address.kind != 'C' or address[:2] != self.origin:
            raise brief.WrongOrigin
        key = hex_id(address.object_id)
        if saved := self.notes.stored('C:' + key):
            text = saved[0]
        else:
            status, item = self.send(self.member, 'question', dict(question_id=key), '')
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
                or not all(isinstance(v, str) for v in spec['values'].values())):
            raise InvalidRequest(*INVALID)
        operation, values = spec['type'], spec['values']
        if operation == 'arrange':
            form = Recipe.unpack(self.origin, values)
        else:
            form = method(self.origin, operation, values)
        # One canonical spelling. In particular, a letter cannot hide ignored
        # fields, substitute a confirmation or smuggle in an unshown step.
        if form.text() != text:
            raise InvalidRequest(*INVALID)
        return form

    def pages(self, action, data, deps=None):
        if action == 'common':
            return common(self, data)
        if action in question.TABLES:
            return choices(self, action, data)
        return super().pages(action, data, deps)
