"""Commands fix content, not decisions. A reader can open or keep an original."""
import json
import re
from dataclasses import dataclass, field, replace
from enum import Enum
from types import MappingProxyType

from . import brief, cli_questions, question, text_refs
from .addresses import Address, AddressBook, ORIGINAL_KINDS, address_in
from .answers import Answer, common
from .cli_request import InvalidRequest
from .enclosures import LOCAL
from .common import SEND_FORMS, encode, hex_id, valid_receipt
from .secret_files import require_memory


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
    results: dict = field(default_factory=dict)  # Only trusted, typed receipt fields, in default order.


# Role names, types and effects belong to the trusted reader, not to the letter.
# The wire contains only the operation and the fixed values, never flags or argv.
COMMANDS = {
    'accuse': Command('指控', {'成员': ('U', 'member_id'), '金额': ('number', 'amount_g')}, '本人直接消耗所填整 G，不可撤销。限制对方在本会的公共活动，不公开名单。', '指控'),
    'support': Command('声援', {'成员': ('U', 'member_id'), '金额': ('number', 'amount_g')}, '本人直接消耗所填整 G，不可撤销。抵减对方在本会受到的指控，不公开名单。', '声援'),
    'clear-accusations': Command('消除指控', {'报价': ('E', 'revision_id'), '金额': ('number', 'amount_g')}, '本人按本会当前报价消耗整 G，结束自己的本轮限制，不可撤销。', '消除'),
    'make-eternal': Command('赋予永恒', {'原文': (ORIGINAL_KINDS, 'use_id'), '金额': ('number', 'cost_g')}, '本人不可撤销地消耗 1 G（金额填 1）。同一原文的所有用处永恒，不公开，不更改署名、受众或阅读资格。', '永恒'),
    'keep-from-object': Command('用随身物赋予永恒', {'来源': ('O', 'source_id'), '原文': (ORIGINAL_KINDS, 'use_id'), '金额': ('number', 'cost_g')}, '不可撤销地消耗随身物里的 1 G，保留整份原文，不改变阅读资格。', '永恒'),
    'set-inlet': Command('开放入口', {'名称': ('text', 'title'), '寄件': ('text', 'sender_policy'), '历史': ('text', 'history_policy'), '通知': ('text', 'notification_policy')}, '由本人接收；public 向全体居民公开。', '开放', results=dict(入口='inlet_id')),
    'named-inlet': Command('指定读者', {'名称': ('text', 'title'), '寄件': ('text', 'sender_policy'), '历史': ('text', 'history_policy'), '通知': ('text', 'notification_policy'), '读者': ('U', 'member_ids')}, '只向列出的读者开放。granted 可撤回。', '开放', results=dict(入口='inlet_id')),
    'scoped-inlet': Command('跟随空间', {'名称': ('text', 'title'), '寄件': ('text', 'sender_policy'), '历史': ('text', 'history_policy'), '通知': ('text', 'notification_policy'), '范围': ('S', 'space_id')}, '动态范围，未来到访者也能阅读旧信。', '开放', results=dict(入口='inlet_id')),
    'deliver': Command('按入口版本投递', {'入口': ('R', 'inlet_id'), '收件人': ('U', 'owner_id'), '受众': ('R', 'audience_id'), '规则版': ('number', 'version'), '接受历史': ('text', 'accept_history'), '正文': ('text', 'body')}, '核对入口后寄出。dynamic 含未来成员，public 全体居民可读。', '寄出', results=dict(信件='message_id')),
    'solicit': Command('具名征答', {'会话': ('R', 'room_id'), '期限秒': ('number', 'invite_responses_seconds'), '正文': ('text', 'body')}, '截止后向固定读者展示具名回应。', '征答', results=dict(信件='message_id')),
    'dm': Command('寄信', {'收件人': ('U', 'member_id'), '正文': ('text', 'body')}, '私信；邮局可读。', advance=Advance.LETTER, results=dict(信件='message_id')),
    'send': Command('在会话中发言', {'会话': ('R', 'room_id'), '正文': ('text', 'body')}, '会话成员可见。', results=dict(信件='message_id')),
    'send-space': Command('在空间留言', {'空间': ('S', 'space_id'), '正文': ('text', 'body')}, '现在和以后在空间里的人都能读到仍留存的信。', results=dict(信件='message_id')),
    'chat': Command('在公屏发言', {'公会': ('G', 'guild_id'), '正文': ('text', 'body')}, '全公会可见。', '公开'),
    'watch-article': Command('关注修订', {'文献': ('D', 'article_id')}, '把后续修订列入自己的关注。', advance=Advance.WATCH),
    'unwatch-article': Command('取消关注', {'文献': ('D', 'article_id')}, '不再关注这篇文献。', advance=Advance.WATCH),
    'publish-article': Command('发表文献', {'公会': ('G', 'guild_id'), '标题': ('text', 'title'), '正文': ('text', 'body')}, '署名发表，全公会可见，不能撤回。', '公开', results=dict(文献='article_id')),
    'revise': Command('发表修订', {'原文献': ('D', 'original'), '标题': ('text', 'title'), '正文': ('text', 'body')}, '发表新文献，保留原作。', '公开', results=dict(文献='article_id')),
    'mark-revision': Command('标读修订', {'新文献': ('D', 'revision_id')}, '只标读这一篇修订。'),
    'inscribe': Command('留下原文', {'空间': ('S', 'space_id'), '正文': ('text', 'body'), '在场权限': ('text', 'space_access')}, '仅本人及指定范围可读。none 不向在场者授权，read 可读，continue 可续写。', '留下', results=dict(手稿='draft_id')),
    'grant-read': Command('授予阅读', {'手稿': ('F', 'draft_id'), '读者': ('U', 'read_member_id')}, '改变这一版的个人授权为只读。', '授权'),
    'grant-continuation': Command('授予续写', {'手稿': ('F', 'draft_id'), '读者': ('U', 'continue_member_id')}, '允许阅读、引用和续写这一版。', '授权'),
    'revoke-read': Command('撤回个人授权', {'手稿': ('F', 'draft_id'), '读者': ('U', 'revoke_member_id')}, '不影响其他途径取得的权限。', '撤回'),
    'place-reference': Command('陈列引用', {'空间': ('S', 'space_id'), '目标': ('DQC', 'display_ref')}, '在场者可见，不授予额外权限。', '陈列'),
    'publish-with-source': Command('署明出处发表', {'公会': ('G', 'guild_id'), '标题': ('text', 'title'), '正文': ('text', 'body'), '底稿': ('F', 'draft_sources')}, '公开正文。只有底稿读者能看到出处。', '公开', results=dict(文献='article_id')),
    'write-draft': Command('写手稿', {'空间': ('S', 'space_id'), '正文': ('text', 'body')}, '提交不可改写的一版，含后来加入的成员。', '空间分享', results=dict(手稿='draft_id')),
    'continue-draft': Command('续写手稿', {'空间': ('S', 'space_id'), '原稿': ('F', 'parent_draft_id'), '正文': ('text', 'body')}, '在指定空间另写一版，不复制原文与授权。', '空间分享', results=dict(手稿='draft_id')),
    'publish-profile': Command('写自述', {'公会': ('G', 'guild_id'), '正文': ('text', 'body')}, '替换自己的公开自述。', '公开', results=dict(版本='event_id')),
    'describe-object': Command('给物件写说明', {'物件': ('O', 'object_id'), '正文': ('text', 'body')}, '替换直接持有物的公开说明，署名随物保留。', '公开', results=dict(版本='event_id')),
    'ask': Command('留下问题', {'公会': ('G', 'place'), '查询': ('text', 'sql')}, '把 SELECT 和条件交给公会检查；保存问题，不执行查询。'),
    'make-promise': Command('签署承诺', {'对象': ('GSV', 'target'), '声明': ('text', 'statement')}, '以本人身份签署；与对象同范围可见，引据承诺会留下出处。', results=dict(承诺='promise_id')),
    'withdraw-promise': Command('撤回承诺', {'承诺': ('V', 'promise_id')}, '原签名仍可查阅。'),
    'fulfil-promise': Command('交付', {'承诺': ('V', 'promise_id'), '正文': ('text', 'body')}, '一次性交付，不可修改。', '交付', results=dict(交付凭据='event_id')),
    'confirm-delivery': Command('确认交付', {'交付凭据': ('E', 'delivery_id'), '资金承诺': ('V', 'promise_ids')}, '不可撤销；最后一份确认会立即付款。', '确认交付'),
    'create-object': Command('创造唯一物', {'公会': ('G', 'guild_id')}, '从自己的钱包消耗 1 G，得到一件唯一物。', '创造', results=dict(物品='object_id')),
    'give-object': Command('交付唯一物', {'物品': ('O', 'object_id'), '接收人': ('U', 'member_id')}, '移交随身物，连同余额、钥匙等附带的能力。不能自行取回。', '交付物品', results=dict(物品='object_id')),
    'unfix-object': Command('凭同意解开交付', {'物品': ('O', 'object_id'), '空间': ('S', 'space_id'), '同意': ('E', 'release_id'), '接收人': ('U', 'recipient_id')}, '须在场。使用这一次同意，物品连同钥匙和附带的能力一起交出。', '解开交付', results=dict(物品='object_id')),
    'invite': Command('邀请居住', {'空间': ('S', 'space_id'), '物品': ('O', 'object_id')}, '本人付三日积累，寄存随身物。持信者可领取并进入，凭据须私下交付。', '邀请', results=dict(邀请='invite_id')),
    'invite-through': Command('按在场授权邀请', {'空间': ('S', 'space_id'), '来处': ('S', 'via_space_id')}, '允许来处的现在和未来在场者发出进入邀请。可撤回，不收回已取得的资格。', '赋予'),
    'register-question': Command('发表定义', {'公会': ('G', 'guild_id'), '源码': ('text', 'definition')}, '以本人名义公开 Q 或 C 定义，不实施、不公开答案；原文会消逝。', '公开'),
    'create-space': Command('开辟自身内部', {'名称': ('text', 'title')}, '在本人内部开辟空间并到访。', '开辟', results=dict(空间='space_id')),
    'enter-space': Command('到访', {'空间': ('S', 'space_id')}, '进入空间，或从居住原地改为访问。'),
    'reside': Command('居住', {'空间': ('S', 'space_id')}, '凭进入资格开始居住，不能持有容纳自己的物品。', '居住'),
    'grant-through': Command('按在场授权', {'空间': ('S', 'space_id'), '来处': ('S', 'via_space_id')}, '允许来处当前及未来在场者进入。', '赋予'),
    'fix-object': Command('放置并固定', {'物品': ('O', 'object_id'), '空间': ('S', 'space_id')}, '首次以本人 1 G 创造钥匙。', '固定', results=dict(钥匙='key_id', 物品='object_id')),
    'open-interior': Command('开辟内部空间', {'物品': ('O', 'object_id'), '名称': ('text', 'title')}, '从自己的钱包消耗 1 G，开辟空间并取得邀请凭物。', '开辟', results=dict(空间='space_id', 邀请凭物='authority_id', 物品='object_id')),
    'grant-entry': Command('赋予进入资格', {'空间': ('S', 'space_id'), '居民': ('U', 'member_id')}, '给对方本人进入资格，不替对方进入。', '赋予'),
    'deposit-g': Command('存入唯一物', {'物品': ('O', 'object_id'), '金额': ('number', 'amount_g')}, '自己的 G 存入随身物，不能直接取回。', '存入', results=dict(物品='object_id')),
    'move-g': Command('物间转存', {'来源': ('O', 'source_id'), '物品': ('O', 'object_id'), '金额': ('number', 'amount_g')}, '两件物品都须持有。', '转存', results=dict(物品='object_id')),
    'place-object': Command('放置唯一物', {'物品': ('O', 'object_id'), '空间': ('S', 'space_id')}, '放入所在空间，他人可取走。', '放置'),
    'back-promise': Command('出资保障', {'工作承诺': ('V', 'work_id'), '受益人': ('U', 'recipient_id'), '声明': ('text', 'statement'), '金额': ('number', 'amount_g'), '期限秒': ('number', 'duration_seconds'), '确认人': ('U', 'reviewer_ids')}, '全公会可见。立即从自己的钱包划出资金保管；期限内全体确认后付款，否则退回。', '出资', results=dict(承诺='promise_id')),
    'back-from-object': Command('从物品出资保障', {'来源': ('O', 'source_id'), '工作承诺': ('V', 'work_id'), '受益人': ('U', 'recipient_id'), '声明': ('text', 'statement'), '金额': ('number', 'amount_g'), '期限秒': ('number', 'duration_seconds'), '确认人': ('U', 'reviewer_ids')}, '全公会可见。从随身物锁定 G；期限内全体确认后付款，否则退回原物。', '出资', results=dict(承诺='promise_id')),
    'read-chat': Command('标为已读', {'信件': ('M', 'message_ids')}, '只标读所列信件。'),
}

JOINT = frozenset({'create-object', 'deposit-g', 'move-g', 'place-object', 'give-object', 'unfix-object', 'grant-entry', 'confirm-delivery'})
INVALID = ('invalid_form', '请核对命令定义、角色、值的类型和所属公会；不可重复填写。')




def roles_for(kind=None):
    """The directory and the original offer exactly the same bindings."""
    for op, cmd in COMMANDS.items():
        for name, (accepted, _) in cmd.roles.items():
            if kind is None or kind in accepted:
                yield op, cmd, name, accepted


def intern(address):
    return AddressBook().intern([address])[address]


REUSABLE = SEND_FORMS | {'send', 'describe-object', 'write-draft', 'continue-draft', 'publish-article',
                         'inscribe', 'publish-with-source', 'revise', 'make-promise', 'back-promise', 'back-from-object'}


def multiple(field):
    return field.endswith('_ids') or field in ('original', 'draft_sources')


# Skip complete references before looking for braces. A frame's braces belong
# to the address, even immediately beside an escaped brace or another role.
_TOKEN = re.compile(text_refs.FRAME.pattern + r'|\{\{|\}\}|\{[^{}]*\}|[{}]')
_BRACE = re.compile(text_refs.FRAME.pattern + r'|[{}]')
INVALID_WORDING = ('invalid_wording', '请用 {名称}、{材料:D} 或本步已有的角色；原样写括号用 {{ 和 }}。不能填入确认。')
_CITABLE = text_refs.CROSS_GUILD + 'M'


@dataclass(frozen=True)
class Wording:
    field: str
    parts: tuple[tuple[str, str], ...]  # literal prefix, then an optional role

    @classmethod
    def read(cls, text, roles):
        """Replace the prose destination by its inputs in this step's signature."""
        target = next((name for name, (_, key) in roles.items() if key in ('body', 'statement')), None)
        if not target or not text.strip() or text_refs.expand(text_refs.local(text)) != text:
            raise InvalidRequest(*INVALID_WORDING)
        _, field = roles.pop(target)
        parts = []
        start = 0
        for match in _TOKEN.finditer(text):
            token = match[0]
            if token.startswith('\0'):
                continue
            prefix = text[start:match.start()]
            start = match.end()
            if token in ('{{', '}}'):
                parts.append((prefix + token[0], ''))
                continue
            name, colon, annotation = token[1:-1].partition(':')
            if (not name.isidentifier() or name == '定义' or name.startswith('取_')
                    or name in ('确认', '复用', '写入', '原文', '正文', '声明')):
                raise InvalidRequest(*INVALID_WORDING)
            kind, _ = roles.setdefault(name, (annotation if colon else 'text', 'mention'))
            if kind not in ('text', 'number', 'O', *_CITABLE) or colon and annotation != kind:
                raise InvalidRequest(*INVALID_WORDING)
            parts.append((prefix, name))
        parts.append((text[start:], ''))
        return cls(field, tuple(parts))

    def render(self, values, *, draft):
        if not draft and any(name and name not in values for _, name in self.parts):
            return None
        # A short received definition can repeat one long value thousands of times.
        require_memory(4 * sum(len(prefix) + len(values.get(name, '')) for prefix, name in self.parts))
        if draft:
            # Even if the value itself says {书}, only an unfilled role gets single braces.
            def literal(text):
                return _BRACE.sub(lambda m: m[0] * 2 if len(m[0]) == 1 else m[0], text)

            def slot(name):
                return literal(values[name]) if name in values else '{' + name + '}'

            return ''.join(literal(prefix) + (slot(name) if name else '') for prefix, name in self.parts)
        return ''.join(prefix + (values[name] if name else '') for prefix, name in self.parts)


def signature(operation, reuse, writing):
    cmd = COMMANDS.get(operation)
    if not cmd or reuse and writing:
        raise InvalidRequest(*INVALID)
    if writing:
        roles = cmd.roles.copy()
        wording = Wording.read(writing, roles)
        return replace(cmd, roles=roles, advance=None), wording
    if reuse:
        if operation not in REUSABLE:
            raise InvalidRequest(*INVALID)
        roles = {k: v for k, v in cmd.roles.items() if v[1] not in ('body', 'statement')}
        cmd = replace(cmd, roles=roles | {'原文': (ORIGINAL_KINDS, 'original_id')}, advance=None,
                      effect=cmd.effect + '复用自己写的整份原文，不是引用。请先读完，核对新受众。',
                      consent='+'.join(filter(None, (cmd.consent, '复用原文'))))
    return cmd, None


def validate(origin, cmd, values):
    if not values.keys() <= cmd.roles.keys():
        raise InvalidRequest(*INVALID)
    for name, value in values.items():
        kind, field = cmd.roles[name]
        if not isinstance(value, str) or not value.strip():
            raise InvalidRequest(*INVALID)
        if kind == 'text':
            if text_refs.expand(text_refs.local(value)) != value:
                raise InvalidRequest(*INVALID)
        elif kind == 'number':
            if not value.isascii() or not value.isdecimal() or len(value) > 19 or not 0 < int(value) < 2**63:
                raise InvalidRequest(*INVALID)
            if field == 'cost_g' and int(value) != 1:
                raise InvalidRequest(*INVALID)
        else:
            if kind == 'U' and value == 'self':
                continue  # A late-bound actor, never the member who saved this original.
            items = value.split(',') if multiple(field) else [value]
            if len(set(items)) != len(items):
                raise InvalidRequest(*INVALID)
            for item in items:
                match = text_refs.FRAME.fullmatch(item)
                if not match or match[2]:
                    raise InvalidRequest(*INVALID)
                address = Address.parse(match[1])
                if kind == 'O':
                    # Name the object by its birth mark. A method is never a parcel.
                    address = address.subject
                    values[name] = address.citation.frame()
                if address.kind not in kind:
                    raise InvalidRequest(*INVALID)
                if address.origin != origin and not (kind == 'Z' and address.origin is None):
                    raise brief.WrongOrigin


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
    reuse: bool = False
    writing: str = ''
    relation: tuple[tuple[str, str], ...] = ()
    wording: Wording | None = field(init=False, compare=False)
    definition: Command = field(init=False, compare=False)

    def __post_init__(self):
        values = dict(self.fixed)
        cmd, wording = signature(self.operation, self.reuse, self.writing)
        validate(self.origin, cmd, values)
        if self.relation:
            if (self.operation not in {'deliver', 'dm', 'send', 'send-space', 'chat', 'publish-article', 'revise'}
                    or len({k for k, _ in self.relation if isinstance(k, str)}) != len(self.relation)
                    or any(not isinstance(name, str) or not name.isidentifier() or kind not in (*'UDEVMQZ*', 'text', 'time', 'number')
                           for name, kind in self.relation)):
                raise InvalidRequest(*INVALID)
            cmd = replace(cmd, advance=None)
        object.__setattr__(self, 'definition', cmd)
        object.__setattr__(self, 'wording', wording)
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
        values = self.fixed | {'取_' + k: v for k, v in self.sources.items()}
        # The guild is already named by the command's origin, not a prose attachment.
        if self.definition.roles.get('公会') == ('G', 'guild_id') and '公会' in values:
            values['公会'] = '公会'
        if self.operation == 'make-promise' and values.get('对象') == Address(*self.origin, 'G', self.origin[1]).frame():
            values['对象'] = '公会'
        if self.relation:
            values['定义'] = encode(self.relation).decode()
        if self.writing:
            values['写入'] = self.writing
        return values | {'复用': '原文'} if self.reuse else values

    @classmethod
    def unpack(cls, origin, operation, values):
        fixed = dict(values)
        if fixed.get('公会') == '公会' and operation in COMMANDS and COMMANDS[operation].roles.get('公会') == ('G', 'guild_id'):
            fixed['公会'] = Address(*origin, 'G', origin[1]).frame()
        if operation == 'make-promise' and fixed.get('对象') == '公会':
            fixed['对象'] = Address(*origin, 'G', origin[1]).frame()
        sources = {k[2:]: fixed.pop(k) for k in values if k.startswith('取_')}
        reuse = fixed.pop('复用', None) == '原文'
        writing = fixed.pop('写入', '')
        try:
            roles = tuple((k, v) for k, v in json.loads(fixed.pop('定义', '[]')))
        except (ValueError, TypeError, RecursionError):
            raise InvalidRequest(*INVALID) from None
        return cls(origin, operation, fixed, sources, reuse, writing, roles)

    def enclosed_questions(self):
        # A column is an explicit dependency. A Q buried in prose is not.
        content = (v for k, v in self.wire.items() if not k.startswith('取_'))
        if any(m[1][0] not in 'UDVZz' for v in content for m in text_refs.FRAME.finditer(v)):
            raise InvalidRequest(*LOCAL)
        return set(question.frames(dict(self.sources)))

    def accepts(self, name, kind):
        """A column may contain a suitable address. Check the actual pick separately."""
        accepted, field = self.definition.roles.get(name, ('', ''))
        if field in ('body', 'statement') or field == 'mention' and accepted == 'text':
            accepted = _CITABLE
        return accepted.isupper() and (kind == '*' or kind in accepted or kind == 'Z' and accepted == 'O')

    def written(self, *, draft=False):
        """Local spelling of the exact prose sent through the ordinary write path."""
        values = {k: str(int(v)) if self.definition.roles[k][0] == 'number' else v for k, v in self.fixed.items()}
        text = self.wording.render(values, draft=draft)
        return text_refs.local(text) if text is not None else None

    def local(self, name):
        kind, field = self.definition.roles[name]
        if kind == 'O':
            mark = Address.parse(text_refs.FRAME.fullmatch(self.fixed[name])[1])
            return intern(mark.subject)
        return text_refs.local(self.fixed[name], sql=field == 'sql')

    @property
    def vacant(self):
        return self.definition.roles.keys() - self.fixed.keys() - self.sources.keys()

    def place_role(self, kind):
        """Only an open destination, never an article, beneficiary or subject of a promise."""
        for role, (accepted, target) in self.definition.roles.items():
            if role in self.vacant and kind in accepted and target in ('space_id', 'room_id', 'guild_id'):
                return role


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
            elif kind == 'number':
                values[name] = raw
            else:
                codes = raw.split(',') if multiple(field) else [raw]
                addresses = AddressBook().lookup(codes)
                values[name] = ','.join(addresses[code].frame() for code in codes)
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
        if any(a.origin not in (None, self.origin) or a.kind not in 'UDVQZ' for a in frames.values()):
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


Slot = tuple[int, str]  # position in this original, trusted role or receipt name


def position(slot):
    i, role = slot
    return f'{i + 1}.{role}'


def slot_at(name, default=0):
    number, dot, role = name.rpartition('.')
    if dot and not (number.isascii() and number.isdecimal() and len(number) <= 19):
        raise InvalidRequest(*INVALID)
    return (int(number) - 1 if dot else default), role


def shift(slot, offset):
    return slot[0] + offset, slot[1]


@dataclass(frozen=True)
class Steps(Original):
    """Positions are private to the composition. Names, never equal values, tie inputs together."""
    forms: tuple[CommandForm, ...]
    links: dict[Slot, Slot] = field(default_factory=dict)
    roles: dict[Slot, str] = field(default_factory=dict)
    results: dict[Slot, str] = field(default_factory=dict)
    joined: frozenset[int] = frozenset()  # these positions share the preceding decision

    @property
    def operation(self):
        return 'together' if self.joined and self.first_end == len(self.forms) else 'steps'

    @property
    def first_end(self):
        return next((i for i in range(1, len(self.forms)) if i not in self.joined), len(self.forms))

    @property
    def consent(self):
        return '+'.join(form.definition.consent for form in self.forms[:self.first_end])

    def joint(self, i):
        return i in self.joined or i + 1 in self.joined

    def __post_init__(self):
        if not self.forms or not self.joined <= set(range(1, len(self.forms))):
            raise InvalidRequest(*INVALID)
        for i, form in enumerate(self.forms):
            if not isinstance(form, CommandForm) or form.origin != self.origin:
                raise InvalidRequest(*INVALID)
            if self.joint(i) and form.operation not in JOINT:
                raise InvalidRequest('invalid_link', '这项不能一起办，请分步实施。')
        for attr in ('links', 'roles', 'results'):
            object.__setattr__(self, attr, MappingProxyType(dict(getattr(self, attr))))
        for name in (*self.roles.values(), *self.results.values()):
            if not name.isidentifier() or name == '确认':
                raise InvalidRequest(*INVALID)
        if len(set(self.results.values())) != len(self.results):
            raise InvalidRequest(*INVALID)
        for slot in self.results:
            self.output(slot)
        shared = {}
        for slot in self.roles.keys() | self.links.keys():
            i, role = slot
            if not 0 <= i < len(self.forms) or role not in self.forms[i].definition.roles:
                raise InvalidRequest(*INVALID)
            form = self.forms[i]
            if source := self.links.get(slot):
                kind = brief.TYPE[self.output(source)]
                if source[0] >= i or role not in form.vacant or not form.accepts(role, kind):
                    raise InvalidRequest('invalid_link', f'请把较早一步的 {kind} 接到类型相合的空角色。')
                if self.joint(source[0]) and (form.operation not in ('deposit-g', 'move-g', 'place-object') or
                        role != '物品' or not all(j in self.joined for j in range(source[0] + 1, i + 1))):
                    raise InvalidRequest('invalid_link', '一起办时只能引用同组较早创造的物品。')
            if name := self.roles.get(slot):
                kind, key = form.definition.roles[role]
                binding = kind, multiple(key), form.fixed.get(role), form.sources.get(role), source
                if shared.setdefault(name, binding) != binding:
                    raise InvalidRequest('invalid_link', f'「{name}」的类型或填写不一致。请先分别留空。')

    def output(self, slot):
        i, name = slot
        if 0 <= i < len(self.forms) and (not self.joint(i) or self.forms[i].operation in ('create-object', 'deposit-g', 'move-g')):
            if key := self.forms[i].definition.results.get(name):
                return key
        raise InvalidRequest('invalid_link', '请核对结果名；一起办的各项没有单独回执。')

    def result(self, name):
        last = len(self.forms) - 1
        if name:
            slot = next((s for s, label in self.results.items() if label == name), None)
            return slot or slot_at(name, last)
        return last, next(iter(self.forms[last].definition.results), '')

    def slots(self, name, *, regroup=False):
        named = [s for s, label in self.roles.items() if label == name]
        if named:
            return named
        slot = i, role = slot_at(name)
        if not 0 <= i < len(self.forms) or role not in self.forms[i].definition.roles:
            raise InvalidRequest(*INVALID)
        if not regroup and slot in self.roles:
            raise InvalidRequest('invalid_form', '请用整体角色「' + self.roles[slot] + '」。')
        return [slot]

    def compact(self):
        return self.forms[0] if len(self.forms) == 1 and not (self.roles or self.results) else self

    @property
    def wire(self):
        # Each value stays visible to the post office. A single adjacent default
        # result has a shorter spelling, including on originals already in letters.
        values = {}
        for i, form in enumerate(self.forms):
            values[f'动作{i}'] = form.operation
            values.update({f'填{i}_{k}': v for k, v in form.wire.items()})
            if i in self.joined and self.operation != 'together':
                values[f'同办{i}'] = '是'
            for role in form.definition.roles:
                if source := self.links.get((i, role)):
                    if source == (i - 1, next(iter(self.forms[i - 1].definition.results), None)) and f'接入{i}' not in values:
                        values[f'接入{i}'] = role
                    else:
                        values[f'接{i}_{role}'] = position(source)
        for prefix, names in (('角色', self.roles), ('结果', self.results)):
            values.update({f'{prefix}{i}_{role}': name for (i, role), name in names.items()})
        return values

    @classmethod
    def unpack(cls, origin, values, *, joint):
        count = sum(key.startswith('动作') for key in values)
        fixed = [{} for _ in range(count)]
        roles, results, links = {}, {}, {}
        for key, value in values.items():
            head, sep, role = key.partition('_')
            if not sep:
                continue
            prefix = head.rstrip('0123456789')
            number = head[len(prefix):]
            if not number or len(number) > 19 or int(number) >= count:
                raise InvalidRequest(*INVALID)
            i = int(number)
            if prefix == '填':
                fixed[i][role] = value
            elif prefix == '接':
                links[i, role] = slot_at(value)
            elif prefix in ('角色', '结果'):
                (roles if prefix == '角色' else results)[i, role] = value
        forms = tuple(CommandForm.unpack(origin, values.get(f'动作{i}'), v) for i, v in enumerate(fixed))
        for i in range(1, count):
            if name := values.get(f'接入{i}'):
                links[i, name] = i - 1, next(iter(forms[i-1].definition.results), '')
        joined = frozenset(i for i in range(1, count) if joint or f'同办{i}' in values)
        return cls(origin, forms, links, roles, results, joined).compact()

    def enclosed_questions(self):
        return {ref for form in self.forms for ref in form.enclosed_questions()}

    def section(self, start, end, receipt=None):
        """Cut across incoming edges, either leaving blanks or substituting actual receipt addresses."""
        if not 0 <= start < end <= len(self.forms):
            raise InvalidRequest(*INVALID)
        forms = list(self.forms[start:end])
        links = {}
        for slot, source in self.links.items():
            i, name = shift(slot, -start)
            if not 0 <= i < len(forms):
                continue
            if source[0] >= start:
                links[i, name] = shift(source, -start)
            elif receipt is not None:
                address = address_in(self.origin, receipt, self.output(source))
                if not address:
                    raise InvalidRequest(*INVALID)
                forms[i] = replace(forms[i], fixed=forms[i].fixed | {name: address.frame()})

        def within(names):
            return {shift(s, -start): v for s, v in names.items() if start <= s[0] < end}
        joined = frozenset(i - start for i in self.joined if start < i < end)
        return Steps(self.origin, tuple(forms), links, within(self.roles), within(self.results), joined).compact()

    def rest(self, receipt):
        if brief.origin_of(receipt) != self.origin:
            raise brief.WrongOrigin
        saved = (self.forms[0].operation == 'ask' and receipt.get('saved_only') is True
                 and address_in(self.origin, receipt, 'question_id'))
        if receipt.get('queued') or receipt.get('undelivered') or not (saved or valid_receipt(receipt)):
            raise InvalidRequest(*INVALID)
        return self.section(self.first_end, len(self.forms), receipt)


def method(origin, operation, values):
    if operation in ('steps', 'together'):
        return Steps.unpack(origin, values, joint=operation == 'together')
    return CommandForm.unpack(origin, operation, values)


def parts(form):
    if isinstance(form, Steps):
        return form
    if isinstance(form, CommandForm):
        return Steps(form.origin, (form,))
    raise InvalidRequest(*INVALID)


def compose(left, right, role=None, source=None, *, joint=False):
    a, b = parts(left), parts(right)
    n = len(a.forms)
    joined = a.joined | {i + n for i in b.joined}
    if joint or role is None:
        if any(p.first_end != len(p.forms) for p in (a, b)):
            raise InvalidRequest('invalid_link', '不能把分步决定改成一次实施。可用 --step 单独取出一步。')
        joined = joined | {n}
    links = dict(a.links)
    links.update({shift(k, n): shift(v, n) for k, v in b.links.items()})
    if role:
        result = a.result(source)
        a.output(result)
        for name in role.split(','):
            for slot in b.slots(name):
                target = shift(slot, n)
                if target in links:
                    raise InvalidRequest(*INVALID)
                links[target] = result

    def combine(first, second):
        # No accidental capture when the same method is used twice.
        occupied = set(first.values())
        taken = occupied | set(second.values())
        renamed = {}
        for name in sorted(occupied.intersection(second.values())):
            suffix = 2
            while f'{name}_{suffix}' in taken:
                suffix += 1
            renamed[name] = f'{name}_{suffix}'
            taken.add(renamed[name])
        return first | {shift(k, n): renamed.get(v, v) for k, v in second.items()}
    return Steps(a.origin, a.forms + b.forms, links, combine(a.roles, b.roles), combine(a.results, b.results), joined)


def write(form, text):
    """Rewrite only the first step. Retain bindings by name and type, never by position."""
    plan = parts(form)
    part = plan.forms[0]
    if part.reuse or not text and not part.writing:
        raise InvalidRequest('invalid_wording', '请先留空正文或声明，不与复用原文合用。')
    writing = text_refs.expand(text)
    cmd, _ = signature(part.operation, False, writing)
    old = part.definition.roles
    if any(old[k] != cmd.roles[k] for k in old.keys() & cmd.roles.keys() - part.vacant):
        raise InvalidRequest('invalid_wording', '角色类型改变了，请先留空或另起一个名字。')
    removed = old.keys() - cmd.roles.keys()
    other = replace(part, writing=writing,
                    fixed={k: v for k, v in part.fixed.items() if k not in removed},
                    sources={k: v for k, v in part.sources.items() if k not in removed})
    # A connection to an earlier receipt cannot end at the first step.
    roles = {s: v for s, v in plan.roles.items() if s[0] or s[1] not in removed}
    return replace(plan, forms=(other, *plan.forms[1:]), roles=roles).compact()


def reuse_text(form):
    plan = parts(form)
    part = plan.forms[0]
    if len(plan.forms) != 1 or not {'正文', '声明', '原文'} & part.vacant:
        raise InvalidRequest('invalid_form', '请先取出单项做法，留空正文、声明或原文。')
    other = replace(part, reuse=not part.reuse)
    renamed = next(iter(other.definition.roles.keys() - part.definition.roles.keys()))
    roles = {(i, name if name in other.definition.roles else renamed): label for (i, name), label in plan.roles.items()}
    return replace(plan, forms=(other,), roles=roles).compact()


def name_roles(form, inputs, outputs):
    plan = parts(form)
    roles, results = dict(plan.roles), dict(plan.results)
    for specs, mapping in ((inputs, roles), (outputs, results)):
        changed = set()
        for spec in specs:
            name, _, names = spec.partition('=')
            for target in names.split(','):
                slots = plan.slots(target, regroup=True) if mapping is roles else [plan.result(target)]
                for slot in slots:
                    if slot in changed or not target:
                        raise InvalidRequest(*INVALID)
                    changed.add(slot)
                    mapping[slot] = name
    return replace(plan, roles=roles, results=results)


def edit(form, items, change):
    """All ways of supplying an input go through the same signature."""
    if not isinstance(form, Steps):
        return change(form, items)
    forms = list(form.forms)
    edits = {}
    for item in items:
        name, sep, value = item.partition('=')
        for i, role in form.slots(name):
            if (i, role) in form.links:
                raise InvalidRequest('invalid_link', '已接入实施结果，不能另填。')
            edits.setdefault(i, []).append(role + sep + value)
    for index, fields in edits.items():
        forms[index] = change(forms[index], fields)
    return replace(form, forms=tuple(forms))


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
    plan = parts(form)
    seen = set()
    for i, part in enumerate(plan.forms):
        for name in part.definition.roles:
            slot = i, name
            if slot in plan.links or name not in part.vacant:
                continue
            label = plan.roles.get(slot, position(slot) if isinstance(form, Steps) else name)
            if label not in seen and all(plan.forms[j].accepts(role, kind) for j, role in plan.slots(label)):
                seen.add(label)
                yield label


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
    choices = {}
    questions = set()

    def choose(part, fields):
        values = {}
        for pair in fields:
            name, _, code = pair.partition('=')
            address = AddressBook().lookup([code])[code].citation
            # Keep a mark for a citation. Object roles also check its origin and
            # reject free marks in validate(), just like a hand-filled command.
            if address.origin not in (None, reader.origin):
                raise brief.WrongOrigin
            if name not in part.sources or name in values or not part.accepts(name, address.kind):
                raise InvalidRequest('invalid_link', '请指定接入答案列且类型相合的角色。')
            q, column = next(question.frames(part.sources[name]))
            questions.add(q)
            if choices.setdefault(column, address) != address:
                raise InvalidRequest('invalid_link', '同一列要选不同地址，请分次选择。')
            values[name] = address.frame()
        return replace(reopen(part, values), fixed=part.fixed | values)

    result = edit(form, pairs, choose)
    if len(questions) != 1:
        raise InvalidRequest('invalid_link', '请一次从同一问题选择。')
    reading = reader.inspect(questions.pop())
    columns = reading.columns()
    if any(columns.get(k) not in (a.kind, a.subject.kind, '*') for k, a in choices.items()):
        raise InvalidRequest('invalid_link', '请核对原问题、答案列和所选地址的类型。')
    # Separate projections lose co-occurrence. Stop at the first visible witness.
    role = next(iter(choices)) if len(choices) == 1 else None
    expected = {k: {a.frame(), a.subject.frame()} for k, a in choices.items()}
    for status, rows in reading.projection(role):
        if status != 200:
            raise InvalidRequest('unavailable', '现在无法核对答案，未填写。')
        for row in rows:
            values = {role: row['value']} if role else row.values
            if all(values.get(k) in alternatives for k, alternatives in expected.items()):
                return result
    raise InvalidRequest('not_an_answer', '当前可见答案中没有这样的一行。请重新打开原问题。')


def store(notes, form):
    if form.origin != notes.origin:
        raise brief.WrongOrigin
    text = form.text()
    slot = 'C:' + question.identity(text)
    prior = notes.stored(slot)
    if not prior or prior[0] != text:
        notes.store(slot, text, {})
    return form.address


def keep(notes, form):
    return intern(store(notes, form))


def command_code(notes, operation, values):
    return keep(notes, CommandForm(notes.origin, operation, values))


def fill(form, pairs):
    if not isinstance(form, CommandForm):
        raise InvalidRequest(*INVALID)
    fields = []
    for pair in pairs:
        name, _, raw = pair.partition('=')
        if name not in form.definition.roles and form.operation == 'make-promise' and name in ('引据', '公会', '空间'):
            if raw[1:2] != {'引据': 'V', '公会': 'G', '空间': 'S'}[name]:
                raise InvalidRequest(*INVALID)
            name = '对象'
        fields.append((name, raw))
    return form.filled(fields)




def preview(form):
    if isinstance(form, Steps):
        steps, inputs, outputs = [], {}, {}
        for i, step in enumerate(form.forms):
            item = describe_step(step)
            for role in item['roles']:
                slot = i, role['name']
                label = form.roles.get(slot, position(slot))
                role['input'] = label
                if source := form.links.get(slot):
                    role['from_result'] = form.results.get(source, position(source))
                elif slot in form.roles:
                    inputs.setdefault(label, dict(role, name=label))
            if form.joint(i):
                item.pop('consent')
                item.pop('results', None)
                item['joint'] = True
                if i not in form.joined:
                    end = i + 1
                    while end in form.joined:
                        end += 1
                    item['group'] = f'{i + 1}–{end}'
                    item['consent'] = '+'.join(f.definition.consent for f in form.forms[i:end])
                if step.operation == 'confirm-delivery':
                    item['effect'] = '这笔资金必须当场实付。否则不留确认，整组都不实施。'
            else:
                for result in item.get('results', []):
                    slot = i, result['name']
                    result['output'] = form.results.get(slot, position(slot))
                    if slot in form.results:
                        outputs[result['output']] = result['kind']
            steps.append(item)
        title = '一起办' if form.operation == 'together' else '接着做' if len(steps) > 1 else steps[0]['title']
        return dict(command_id=intern(form.address), title=title, steps=steps, roles=list(inputs.values()), outputs=outputs,
                    help="用整体角色或 序号.角色 填写，--step 序号 取出一步。每次 '!' 只办开头一步或明确标出的一组；一起办须先填完，全部生效或全部不办。")
    return dict(command_id=intern(form.address), **describe_step(form))


def describe_step(form):
    cmd = form.definition
    roles = []
    for name, (kind, _) in cmd.roles.items():
        value = None
        if name in form.fixed:
            value = form.local(name)
        role = dict(name=name, kind=kind, value=value)
        if kind == 'U' and value == 'self':
            role['actor'] = True
        if multiple(cmd.roles[name][1]):
            role['many'] = True
        if name in form.sources:
            role['choose_from'] = text_refs.local(form.sources[name])
        roles.append(role)
    result = dict(actor='self', title=cmd.title, roles=roles, effect=cmd.effect, consent=cmd.consent)
    if form.relation:
        result['relation'] = dict(form.relation)
    if form.wording:
        result.update(writing=text_refs.local(form.writing), written=form.written(),
                      destination='声明' if form.wording.field == 'statement' else '正文')
        if result['written'] is None:
            result['draft'] = form.written(draft=True)
    if cmd.results:
        result['results'] = [dict(name=k, kind=brief.TYPE[v]) for k, v in cmd.results.items()]
    return result


def applications(origin, focus=None, *, kind=None, reuse=False):
    """An unfocused catalogue, a whole original or a column. Never read the answers."""
    if not kind and not reuse:
        subject = Address.parse(text_refs.FRAME.fullmatch(focus)[1]).subject if focus else None
        for op, _, name, _ in roles_for(subject.kind if subject else None):
            yield CommandForm(origin, op, {name: subject.frame()} if subject else {}), name
        return
    for op in COMMANDS:
        if kind:
            form = CommandForm(origin, op, {})
            for name in openings(form, kind):
                yield replace(form, sources={name: focus}), name
        if op in REUSABLE and (reuse or kind == '*' or kind in ORIGINAL_KINDS):
            fixed = {'原文': focus} if reuse else {}
            sources = {} if reuse else {'原文': focus}
            yield CommandForm(origin, op, fixed, sources, reuse=True), '原文'


def catalogue(reader, args):
    forms = applications(reader.origin, args.get('focus'), kind=args.get('kind'), reuse=args.get('reuse'))
    for form, name in forms:
        title = ('复用原文 · ' if form.reuse else '') + form.definition.title
        yield {'命令': store(reader.notes, form).frame(), '名称': f"'{title}'", '角色': f"'{name}'",
               '类型': f"'{form.definition.roles[name][0]}'"}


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




def choices(reader, action, args):
    """The local catalogue is a relation over the installed operations, not a list of grants."""
    fields = question.TABLES[action]
    filters = {p['name']: p['value'] for p in args.get('bindings', ())}
    if not filters.keys() <= fields.keys():
        raise InvalidRequest(*INVALID)
    rows = reviews(reader) if action == 'reviews' else catalogue(reader, args)
    source = next(iter(fields))
    items = (Answer(row, row[source]).record()
             for row in rows if all(row[k] == v for k, v in filters.items()))
    yield 200, dict(node_id=hex_id(reader.origin[0]), guild_id=hex_id(reader.origin[1]), items=items)


def command_original(origin, text):
    """One decoder for the notebook, a letter and a .ydr exact literal."""
    try:
        tag, spec = json.loads(text)
    except (TypeError, ValueError, RecursionError):
        raise InvalidRequest(*INVALID) from None
    if (tag != 'command' or not isinstance(spec, dict) or spec.keys() != {'type', 'values'}
            or not isinstance(spec['type'], str) or not isinstance(spec['values'], dict)
            or not all(isinstance(v, str) for v in spec['values'].values())):
        raise InvalidRequest(*INVALID)
    operation, values = spec['type'], spec['values']
    form = Recipe.unpack(origin, values) if operation == 'arrange' else method(origin, operation, values)
    # No ignored fields, hidden confirmation or unshown step.
    if form.text() != text:
        raise InvalidRequest(*INVALID)
    return form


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
        return command_original(self.origin, text)

    def pages(self, action, data):
        if action == 'common':
            return common(self, data)
        if action in question.TABLES:
            return choices(self, action, data)
        return super().pages(action, data)
