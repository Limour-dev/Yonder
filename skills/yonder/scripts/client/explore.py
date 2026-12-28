"""Offer a few paths from this original. Opening a path is a separate decision."""
import json

from . import brief, cli_questions
from .addresses import Address, AddressBook
from .cli_forms import (COMMANDS, EFFECTS, INVALID, RELATIONS, CommandForm, bind, frame, intern,
                        load, relation_info, save)
from .cli_request import InvalidRequest
from .common import encode, hex_id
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


def describe_question(book, address, result):
    key = hex_id(address.object_id)
    action, args = json.loads(load(book, address))
    if action not in cli_questions.PUBLIC | cli_questions.LOCAL:
        raise InvalidRequest(*INVALID)
    canonical = book.cache(encode(['canonical', key])) or key
    result['question_id'] = intern(Address(*book.origin, 'Q', int(canonical, 16)))
    result.update(expression=action, filters=brief.References(book.origin).shorten(args, 'show'))
    fields = cli_questions.TABLES.get(action, {})
    if action == 'find':
        source = Address(*book.origin, 'K', int(args['relation_id'], 16))
        result['title'], fields = relation_info(book, source.object_id)
        result['paths'].append(dict(title='依据关系', ref=intern(source)))
    elif cached := book.stored('columns:' + key):
        fields = {c['name']: c['kind'] for c in json.loads(cached[0])}
    if fields:
        aliases = AddressBook().names(address)
        result['columns'] = [f'{aliases.get(n, n)}:{t}' for n, t in fields.items()]
    else:
        result['columns'] = list(cli_questions.FIELDS.get(action, {}))
    if action == 'promises' and args.get('include_spaces'):
        result['help'] = '可填 告示=告示短码，只找展示在那里的承诺。'
    return result


def nearby(book, address, suffix):
    focus = Focus(intern(address), suffix)
    kind, key = address.kind, address.object_id
    paths = []
    result = dict(subject=focus.ref, paths=paths)

    def path(title, code):
        paths.append(dict(title=title, ref=code))

    def question(title, action, **args):
        path(title, save(book, 'Q', cli_questions.describe(action, args, {})))

    def relation(n):
        return Address(*book.origin, 'K', n)

    def backlinks():
        for target in focus.mentions():
            title = '提到这里的原件' if target == focus else '提到整件的原件'
            question(title, 'mentions', targets=[frame(address, target.suffix)])
        if focus.participates:
            question('实际参与的关系', 'relations', focus=frame(address))

    if suffix:
        path('整件', focus.whole)
    if kind == 'Q':
        return describe_question(book, address, result)
    if kind == 'K':
        title, fields = relation_info(book, key)
        if fields:
            aliases = AddressBook().names(address)
            result.update(title=title, columns=[f'{aliases.get(n, n)}:{t}' for n, t in fields.items()])
            if key == EFFECTS:
                return result
            if key in RELATIONS:
                path('可能建立这类事实的命令', bind(book, relation(EFFECTS), ['关系=' + focus.whole]))
        else:
            result['help'] = '本机尚未见过定义。打开关系可核对角色与出处。'
        if key not in RELATIONS:
            path('发表声明', CommandForm(book, 'relate', {'关系': frame(address)}).ref())
    if suffix:
        backlinks()
        if kind == 'D':
            path('谁也在读这篇文章', 'yonder presence ' + focus.whole)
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
        path('直接修订', bind(book, relation(3), ['原文献=' + focus.whole]))
        path('作者', bind(book, relation(1), ['文献=' + focus.whole]))
    elif kind == 'U':
        path('发表的文献', bind(book, relation(1), ['作者=' + focus.whole]))
    for link in focus.followups():
        question(link.title, link.action, **{link.field: hex_id(key)})
    if kind in 'UYRGDFISV':
        code = focus.whole
        path('此刻在哪里' if kind in 'UY' else '谁也在这里', 'yonder presence ' + code)
        if kind == 'Y':
            path('只说给这一轮听', 'yonder say ' + code)
        elif kind in 'GDFISV':
            path('在这里说一句，隐身的人也可能听见', 'yonder say ' + code)
    backlinks()
    if kind != 'G' and any(kind in t for cmd in COMMANDS.values() for t, _ in cmd.roles.values()):
        question('相关命令与角色', 'choices', focus=frame(address))
    # A few paths, not an exhaustive menu. The directory remains queryable.
    for op in TRAILS.get(kind, ()):
        cmd = COMMANDS[op]
        for name, (accepted, _) in cmd.roles.items():
            if kind in accepted:
                path(cmd.title + ' · ' + name, CommandForm(book, op, {name: frame(address)}).ref())
    if not paths:
        result['help'] = '类型说明　yonder help ' + focus.whole
    return result
