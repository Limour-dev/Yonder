"""Offer a few paths from this original. Opening a path is a separate decision."""

from . import answers, brief, pins, question
from .relation import BUILTINS, EFFECTS, MENTIONED, PUBLISHED, REVISED, column_scope, known
from .addresses import Address, AddressBook
from .cli_forms import ESTABLISHES, JOINT, Steps, command_code, intern, preview, roles_for
from .cli_request import InvalidRequest
from .common import hex_id
from .connections import Focus, column_paths


def shortcuts(kind):
    """If an object fits several roles of one form, let the reader choose in the directory."""
    for op, cmd, name, _ in roles_for(kind):
        if sum(kind in kinds for kinds, _ in cmd.roles.values()) == 1:
            yield op, cmd.title, name


def mark(address, roll):
    code = intern(address)
    paths = [dict(title='查看完整地址', ref=f'yonder resolve {code}')]
    hint = '可以直接写进信或文章。标记没有所属公会，也不能撤销。'
    if roll.root:
        _, memberships = roll.listing()
        for guild in memberships['guilds']:
            name = memberships.get('names', {}).get(guild, guild)
            paths.append(dict(title=f'在 {name} 接着问', ref=f"yonder {code} --in {guild} '?'"))
    if len(paths) == 1:
        hint += f"\n选一座公会接着问（换成自己的公会短码）：yonder {code} --in ⟬G1⟭ '?'"
    return dict(subject=code, title='标记', paths=paths, help=hint + '\n查提及或关系时，所选公会会收到标记地址。')


def distant(address, suffix):
    """A type is enough to explain a doorway, even without a local membership."""
    focus = Focus(intern(address), AddressBook().display_suffix(address, suffix))
    paths = [dict(title='整件', ref=focus.whole)] if suffix else []
    uses = [title for _, title, _ in shortcuts(address.kind)]
    hint = '本机没有原公会的身份。这里只说明类型，不核对原件或权限。'
    if uses:
        hint += '\n常见行动　' + '、'.join(uses)
    return dict(subject=focus.ref, paths=paths, help=hint + f'\n类型说明　yonder help {focus.whole}')


def command(form):
    result = preview(form)
    if isinstance(form, Steps):
        return result
    result['help'] = "用 角色=值 填写，角色= 加 '?' 可重新留空。核对后，决定实施才在末尾加 '!'。"
    result['help'] += ' 用 --then 另一份C 接着做，--role 名称=角色 留下整体角色。'
    if result.get('results'):
        result['help'] += ' 加 --into 角色 接入回执。'
    if form.operation in JOINT:
        result['help'] += ' 用 --together 另一份C 把两件事放在一起办，先核对，不实施。'
    if form.sources:
        result['help'] += ' 先打开答案列，再用 --pick 角色=短码 选一件。只准备，不实施。'
    elif advance := form.definition.advance:
        result['help'] += f' 若家里已获许可，可安排届时实施。{advance.value}。'
    else:
        result['help'] += ' 家里只能提前准备这条命令，不能代为实施。'
    result['paths'] = [dict(title='可能建立 · ' + r.title, ref=intern(r.address(form.origin)))
                       for r in ESTABLISHES.get(form.operation, ())]
    return result


def continue_from(reading, address, role, kind, paths):
    """Bind the definition, not a page of values. Even an empty answer has a type."""
    if kind not in pins.INPUTS:
        return
    column = address.frame(':' + role)
    reader = reading.reader
    if reading.can_project_remotely():
        paths.extend(pins.paths(reader.notes, kind, column))
        paths.append(pins.shelf_path(column))
    scope = column_scope(kind, reading.filters)
    for title, relation, name in column_paths(kind, BUILTINS.values(), scope):
        query = relation.along(name, column, scope)
        paths.append(dict(title=title, ref=intern(reader.notes.keep(query))))
    args = dict(focus=column, kind=kind)
    if scope:
        args['scope'] = scope
    menu = question.describe('directions', args)
    paths.append(dict(title='按关系和角色接着问', ref=intern(reader.notes.keep(menu))))


def describe_question(reader, address, suffix, result):
    key = hex_id(address.object_id)
    reading = reader.inspect(address)
    action, args = reading.action, reading.filters
    canonical = reader.notes.canonical(key)
    result['question_id'] = intern(Address(*reader.origin, 'Q', int(canonical, 16)))
    result['expression'] = action
    fields = reading.columns()
    if source := reading.relation:
        result['title'] = source.title
        result['paths'].append(dict(title='依据关系', ref=intern(source.address(reader.origin))))
    definition = dict(question_id=key, filters=args, answer_roles=answers.role_refs(address, fields),
                      columns=[dict(name=name, kind=kind) for name, kind in fields.items()])
    local = brief.References(reader.origin).shorten(definition, 'show')
    result.update(filters=local['filters'], answer_roles=local['answer_roles'])
    result['columns'] = [f"{c['name']}:{c['kind']}" for c in local['columns']]
    if reading.removable():
        # Show filled roles in reading order, not the canonical Unicode sort order.
        order = {c['name']: i for i, c in enumerate(local['columns'])}
        bound = result['filters']['bindings']
        bound.sort(key=lambda p: order.get(p['name'], len(order)))
        command = f'yonder {local["question_id"]} '
        names = [p['name'] for p in bound]
        for name in names:
            result['paths'].append(dict(title='留空' + name, ref=f"{command}{name}= '?'"))
        if len(names) > 1:
            result['paths'].append(dict(title='留空这些角色', ref=command + '= '.join(names) + "= '?'"))
    if reading.offers_evidence():
        result['paths'].append(dict(title='逐份核对依据', ref=f"yonder {local['question_id']} --evidence"))
    if action == 'promises' and args.get('include_spaces'):
        result['help'] = '可填 告示=告示短码，只找展示在那里的承诺。'
    if suffix and fields and suffix[1:] not in fields:
        raise InvalidRequest(*question.INVALID)
    if fields:
        result['paths'].extend(pins.suggestions(reading, fields, local['answer_roles'], suffix))
    if fields and (suffix or len(fields) == 1):
        role = suffix[1:] if suffix else next(iter(fields))
        continue_from(reading, address, role, fields[role], result['paths'])
        result.setdefault('help', '想找交集或联系，把另一列短码也放在问号前。')
        if fields[role] == '*' or fields[role].isupper() and any(roles_for(fields[role])):
            result['help'] += " 用 --then 一份C --into 角色 '?' 让人从这列里选。"
    elif len(fields) > 1:
        result['help'] = f"沿任一列接着问，例如 yonder {local['answer_roles'][0]} '?'。"
    return result


def nearby(reader, address, suffix, *, scope=None):
    if address.origin not in (None, reader.origin):
        raise brief.WrongOrigin
    focus = Focus(intern(address), AddressBook().display_suffix(address, suffix))
    kind, key = address.kind, address.object_id
    paths = []
    result = dict(subject=focus.ref, paths=paths)

    def path(title, code):
        paths.append(dict(title=title, ref=code))

    def offer(title, action, **args):
        path(title, intern(reader.notes.keep(question.describe(action, args))))

    def follow(title, relation, role):
        path(title, intern(reader.notes.keep(relation.about(role, address, suffix))))

    def backlinks():
        for target in focus.mentions():
            title = '提到这里的原件' if target == focus else '提到整件的原件'
            offer(title, 'mentions', targets=[address.frame(target.suffix)], **within)
        if kind in 'DZ' and not within:
            guild = intern(Address(*reader.origin, 'G', reader.origin[1]))
            path('在这座公会的信箱里找', f'yonder list mail {guild} --keyword {focus.ref}')
        if focus.has_prose:
            follow('这里提到了什么', MENTIONED, '出处')
        if focus.participates:
            offer('实际参与的关系', 'relations', focus=address.frame(), **within)

    within = dict(scope=scope) if scope else {}
    if scope:
        backlinks()
        return result
    if pins.accepts(kind, suffix):
        paths.extend(pins.paths(reader.notes, kind, address.frame(suffix)))
        if kind not in 'KQZ':
            paths.append(pins.shelf_path(address.frame(suffix)))
    if suffix:
        path('整件', focus.whole)
    if kind == 'M':
        path('当时的交谈（自寄信除外）', f'yonder {focus.whole} --context')
    if kind == 'Q':
        return describe_question(reader, address, suffix, result)
    if kind == 'K':
        relation = known(reader.notes, key)
        if relation.roles:
            names = AddressBook().names(address)
            result.update(title=relation.title, columns=[f'{names.label(n)}:{t}' for n, t in relation.roles.items()])
        else:
            result['help'] = '本机尚未见过定义。打开关系可核对角色与出处。'
        if suffix and relation.roles and relation is not EFFECTS:
            query = reader.notes.keep(relation.search())
            return describe_question(reader, query, suffix, result)
        if relation is EFFECTS or suffix:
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

    if kind in question.SCOPES:
        paths.extend(pins.guides(reader.notes, address))
    if kind in question.PLACES:
        path('这里提到过什么', intern(reader.notes.keep(MENTIONED.search(scope=question.scope_of(address)))))
        path('这里的交谈', f'yonder list messages {focus.whole}')
        if kind in 'GS':
            board = dict(space_id=hex_id(key)) if kind == 'S' else {}
            offer('告示板', 'issues', **board)
            offer('这里的承诺', 'promises', **board)
    if kind == 'G':
        path('我收藏的问法', f'yonder list pins {focus.whole}')
        for relation in (PUBLISHED, MENTIONED, REVISED, EFFECTS):
            path(relation.title, intern(relation.address(reader.origin)))
        for title, action in [('名册', 'people'), ('书架', 'search'), ('格式条款', 'clauses'),
                              ('关系目录', 'relations'), ('空间邀请', 'space-offers'), ('未读修订', 'revision-updates')]:
            offer(title, action)
        offer('我尚未结束的承诺', 'promises', personal='issued', outstanding=True, include_spaces=True)
        offer('命令目录', 'choices')
        offer('等我确认的邀请', 'promises', personal='review')
        offer('等待我确认的交付', 'reviews')
    for title, relation, role in focus.directions(BUILTINS.values()):
        follow(title, relation, role)
    for link in focus.followups():
        offer(link.title, link.action, **{link.field: hex_id(key)})
    backlinks()
    if kind in 'UYRGDFISV':
        code = focus.whole
        path('此刻在哪里' if kind in 'UY' else '谁也在这里', 'yonder presence ' + code)
        if kind == 'Y':
            path('只说给这一轮听', 'yonder say ' + code)
        elif kind in 'GDFISV':
            path('在这里说一句，隐身的人也可能听见', 'yonder say ' + code)
    if kind not in 'GK' and any(roles_for(kind)):
        offer('相关命令与角色', 'choices', focus=address.frame())
    if kind not in 'KE':  # Claims require a resident definition; receipts can play unrelated roles.
        for op, title, name in shortcuts(kind):
            path(title + ' · ' + name, command_code(reader.notes, op, {name: address.frame()}))
    if not paths:
        result['help'] = '类型说明　yonder help ' + focus.whole
    return result
