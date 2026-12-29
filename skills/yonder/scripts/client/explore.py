"""Offer a few paths from this original. Opening a path is a separate decision."""
import json

from . import answers, brief, question
from .relation import BUILTINS, EFFECTS, MENTIONED, PUBLISHED, REVISED, known
from .addresses import Address, AddressBook
from .cli_forms import COMMANDS, ESTABLISHES, command_code, intern, preview
from .cli_request import InvalidRequest
from .common import hex_id
from .connections import Focus


TRAILS = {
    'G': ('publish-article', 'post-issue', 'ask', 'define-relation'),
    'D': ('watch-article', 'revise'), 'U': ('dm', 'gift'),
    'I': ('make-promise', 'attach-promise', 'edit-issue', 'close-issue'),
    'V': ('fulfil-promise', 'attach-promise', 'back-promise'),
    'S': ('send-space', 'write-draft'), 'R': ('send',), 'M': ('read-chat',),
    'F': ('continue-draft',), 'L': ('poll-vote', 'space-vote'), 'A': ('withdraw-assertion',),
}


def distant(address, suffix):
    """A type is enough to explain a doorway, even without a local membership."""
    focus = Focus(intern(address), suffix)
    paths = [dict(title='整件', ref=focus.whole)] if suffix else []
    uses = [COMMANDS[op].title for op in TRAILS.get(address.kind, ())]
    hint = '本机没有原公会的身份。这里只说明类型，不核对原件或权限。'
    if uses:
        hint += '\n常见行动　' + '、'.join(uses)
    return dict(subject=focus.ref, paths=paths, help=hint + f'\n类型说明　yonder help {focus.whole}')


def command(form):
    result = preview(form)
    result['help'] = "用 角色=值 填写。核对内容和受众后，决定实施才在末尾单独加 '!'。"
    if advance := form.definition.advance:
        result['help'] += f' 若家里已获许可，可安排届时实施。{advance.value}。'
    else:
        result['help'] += ' 家里只能提前准备这条命令，不能代为实施。'
    result['paths'] = [dict(title='可能建立 · ' + r.title, ref=intern(r.address(form.origin)))
                       for r in ESTABLISHES.get(form.operation, ())]
    return result


def describe_question(reader, address, result):
    key = hex_id(address.object_id)
    status, reading = reader.resolve(key)
    if status != 200:
        raise InvalidRequest('unavailable', '原信或定义已不可读。')
    action, args = reading.action, reading.filters
    canonical = reader.notes.canonical(key)
    result['question_id'] = intern(Address(*reader.origin, 'Q', int(canonical, 16)))
    result['expression'] = action
    fields = question.TABLES.get(action, {})
    if action == 'find':
        source = known(reader.notes, int(args['relation_id'], 16))
        result['title'], fields = source.title, source.roles
        result['paths'].append(dict(title='依据关系', ref=intern(source.address(reader.origin))))
    elif cached := reader.notes.stored('columns:' + key):
        fields = {c['name']: c['kind'] for c in json.loads(cached[0])}
    roles = list(fields) or answers.domain_roles(action, args)
    definition = dict(question_id=key, filters=args, answer_roles=answers.role_refs(address, roles),
                      columns=[dict(name=name, kind=kind) for name, kind in fields.items()])
    local = brief.References(reader.origin).shorten(definition, 'show')
    result.update(filters=local['filters'], answer_roles=local['answer_roles'])
    result['columns'] = [f"{c['name']}:{c['kind']}" for c in local['columns']] or roles
    if reading.offers_evidence():
        result['paths'].append(dict(title='逐份核对依据', ref=f"yonder {local['question_id']} --evidence"))
    if action == 'promises' and args.get('include_spaces'):
        result['help'] = '可填 告示=告示短码，只找展示在那里的承诺。'
    return result


def nearby(reader, address, suffix):
    if address[:2] != reader.origin:
        raise brief.WrongOrigin
    focus = Focus(intern(address), suffix)
    if suffix and address.kind in 'KQ':
        name = AddressBook().names(address).get(suffix[1:], suffix[1:])
        focus = Focus(focus.whole, ':' + name)
    kind, key = address.kind, address.object_id
    paths = []
    result = dict(subject=focus.ref, paths=paths)

    def path(title, code):
        paths.append(dict(title=title, ref=code))

    def offer(title, action, **args):
        path(title, intern(reader.notes.keep(question.describe(action, args))))

    def follow(title, relation, role):
        path(title, intern(reader.notes.keep(relation.about(role, address))))

    def backlinks():
        for target in focus.mentions():
            title = '提到这里的原件' if target == focus else '提到整件的原件'
            offer(title, 'mentions', targets=[address.frame(target.suffix)])
        if focus.participates:
            offer('实际参与的关系', 'relations', focus=address.frame())

    if suffix:
        path('整件', focus.whole)
    if kind == 'Q':
        return describe_question(reader, address, result)
    if kind == 'K':
        relation = known(reader.notes, key)
        if relation.roles:
            aliases = AddressBook().names(address)
            result.update(title=relation.title, columns=[f'{aliases.get(n, n)}:{t}' for n, t in relation.roles.items()])
        else:
            result['help'] = '本机尚未见过定义。打开关系可核对角色与出处。'
        if relation is EFFECTS:
            return result
        if key in BUILTINS:
            follow('可能建立这类事实的命令', EFFECTS, '关系')
        else:
            path('发表声明', command_code(reader.notes, 'relate', {'关系': address.frame()}))
    if suffix:
        backlinks()
        if kind == 'D':
            path('谁也在读这篇文章', 'yonder presence ' + focus.whole)
        return result

    if kind == 'G':
        for relation in (PUBLISHED, MENTIONED, REVISED, EFFECTS):
            path(relation.title, intern(relation.address(reader.origin)))
        for title, action in [('名册', 'people'), ('书架', 'search'), ('告示板', 'issues'), ('格式条款', 'clauses'),
                              ('关系目录', 'relations'), ('空间邀请', 'space-offers'), ('未读修订', 'revision-updates')]:
            offer(title, action)
        offer('我尚未结束的承诺', 'promises', personal='issued', outstanding=True, include_spaces=True)
        offer('命令目录', 'choices')
        offer('等我确认的邀请', 'promises', personal='review')
        offer('等待我确认的交付', 'reviews')
    elif kind == 'D':
        follow('直接修订', REVISED, '原文献')
        follow('作者', PUBLISHED, '文献')
    elif kind == 'U':
        follow('发表的文献', PUBLISHED, '作者')
    for link in focus.followups():
        offer(link.title, link.action, **{link.field: hex_id(key)})
    if kind in 'UYRGDFISV':
        code = focus.whole
        path('此刻在哪里' if kind in 'UY' else '谁也在这里', 'yonder presence ' + code)
        if kind == 'Y':
            path('只说给这一轮听', 'yonder say ' + code)
        elif kind in 'GDFISV':
            path('在这里说一句，隐身的人也可能听见', 'yonder say ' + code)
    backlinks()
    if kind != 'G' and any(kind in t for cmd in COMMANDS.values() for t, _ in cmd.roles.values()):
        offer('相关命令与角色', 'choices', focus=address.frame())
    # A few paths, not an exhaustive menu. The directory remains queryable.
    for op in TRAILS.get(kind, ()):
        cmd = COMMANDS[op]
        for name, (accepted, _) in cmd.roles.items():
            if kind in accepted:
                path(cmd.title + ' · ' + name, command_code(reader.notes, op, {name: address.frame()}))
    if not paths:
        result['help'] = '类型说明　yonder help ' + focus.whole
    return result
