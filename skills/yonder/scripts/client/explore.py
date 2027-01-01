"""Offer a few paths from this original. Opening a path is a separate decision."""

from . import answers, brief, pins, question
from .addresses import Address, AddressBook
from .cli_forms import JOINT, Steps, applications, command_code, intern, preview, roles_for
from .cli_request import InvalidRequest
from .common import hex_id
from .connections import Focus


def shortcuts(kind):
    """If an object fits several roles of one form, let the reader choose in the directory."""
    for op, cmd, name, _ in roles_for(kind):
        if sum(kind in kinds for kinds, _ in cmd.roles.values()) == 1:
            yield op, cmd.title, name


def mark(address, roll):
    code = intern(address)
    paths = [dict(title='查看完整地址', ref=f'yonder resolve {code}')]
    hint = '可以直接写进信或文章。自由标记没有所属公会，也不能撤销。'
    if address.subject.kind == 'O':
        paths.append(dict(title='核对物件与可见的说明', ref=f'yonder read object {code}'))
        hint = '这是物件地址，尚未核实。核对物件需要原公会身份。'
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
    if form.wording or {'正文', '声明'} & form.vacant:
        result['help'] += " 用 --write '关于{材料}，我想……' 写或改，留白也用 角色=值 填。"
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
    return result


def continue_from(reading, address, role, kind, paths):
    """Bind the definition, not a page of values. Even an empty answer has a type."""
    column = address.frame(':' + role)
    reader = reading.reader
    if kind not in pins.INPUTS:
        return
    if kind == 'U':
        if reading.can_project_remotely():
            bound = question.describe('ask', dict(sql='SELECT * FROM 发表', bindings=[dict(name='作者', value=column)]))
        else:
            shelf = reader.notes.keep(question.describe('search', {}))
            bound = question.describe('common', dict(kind='U', inputs=[column, shelf.frame(':作者')], include_row=True))
        paths.append(dict(title='发表的文献', ref=intern(reader.notes.keep(bound))))
    if reading.can_project_remotely():
        paths.extend(pins.paths(reader.notes, kind, column))
        paths.append(pins.shelf_path(column))


def describe_question(reader, address, suffix, result):
    key = hex_id(address.object_id)
    reading = reader.inspect(address)
    action, args = reading.action, reading.filters
    canonical = reader.notes.canonical(key)
    result['question_id'] = intern(Address(*reader.origin, 'Q', int(canonical, 16)))
    result['expression'] = action
    fields = reading.columns()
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
    if suffix and fields and suffix[1:] not in fields:
        raise InvalidRequest(*question.INVALID)
    if fields:
        result['paths'].extend(pins.suggestions(reading, fields, local['answer_roles'], suffix))
    if fields and (suffix or len(fields) == 1):
        role = suffix[1:] if suffix else next(iter(fields))
        continue_from(reading, address, role, fields[role], result['paths'])
        result.setdefault('help', '想找交集，把另一列短码也放在问号前。')
        source = dict(focus=address.frame(':' + role), kind=fields[role])
        if any(applications(reader.origin, **source)):
            menu = question.describe('choices', source)
            result['paths'].append(dict(title='从这列选一件来做什么', ref=intern(reader.notes.keep(menu))))
            result['help'] += " 也可用 --then 一份C --into 角色 '?' 接入自己的做法。选择时核对可见答案，不会实施。"
    elif len(fields) > 1:
        result['help'] = f"沿任一列接着问，例如 yonder {local['answer_roles'][0]} '?'。"
    return result


def routes(reader, subject):
    """Offer questions, not cached answers. Never select or run a C from a shelf."""
    from . import cli_forms, ydr
    for file in sorted(ydr.SHELF.glob('explore-*.ydr')):
        source = ydr.library(file.stem)
        module = ydr.Module(source, file.name, reader.origin)
        value = module.evaluate()
        title = source.splitlines()[0].removeprefix('# ')
        if isinstance(value, question.Question):
            if subject.kind == 'G':
                yield title, intern(reader.notes.keep(value))
            elif file.stem.startswith('explore-space-'):
                bound = module.bind(value, {'空间': subject})
                yield title, intern(reader.notes.keep(bound))
        elif isinstance(value, ydr.COMMAND):
            for name in cli_forms.openings(value, subject.kind):
                filled = module.bind(value, {name: subject})
                yield title + ' · ' + name, cli_forms.keep(reader.notes, filled)


def nearby(reader, address, suffix, *, scope=None):
    subject = address.subject if not suffix and not scope else address
    if subject.origin not in (None, reader.origin):
        raise brief.WrongOrigin
    # The subject fills object roles; backlinks and questions use the exact cited name.
    cited = address.citation
    focus = Focus(intern(cited), AddressBook().display_suffix(cited, suffix))
    kind, key = subject.kind, subject.object_id
    paths = []
    result = dict(subject=intern(address) if address != cited else focus.ref, paths=paths)

    def path(title, code):
        paths.append(dict(title=title, ref=code))

    def offer(title, action, **args):
        path(title, intern(reader.notes.keep(question.describe(action, args))))


    def backlinks():
        for target in focus.mentions():
            title = '提到这里的原件' if target == focus else '提到整件的原件'
            offer(title, 'mentions', targets=[cited.frame(target.suffix)], **within)
        if focus.kind in 'DZ' and not within:
            guild = intern(Address(*reader.origin, 'G', reader.origin[1]))
            path('在这座公会的信箱里找', f'yonder list mail {guild} --keyword {focus.ref}')

    within = dict(scope=scope) if scope else {}
    if kind == 'D' and not suffix and not scope:
        bound = question.describe('ask', dict(sql='SELECT * FROM 发表', bindings=[dict(name='文献', value=cited.frame())]))
        path('作者', intern(reader.notes.keep(bound, columns=dict(作者='U', 文献='D'))))
    if not suffix and kind in 'MFDVE':
        path('原文寿命 · 诞生与消逝', f'yonder read life {focus.whole}')
    elif kind == 'U':
        path('我本轮的净投入', f'yonder read stance {focus.whole}')
    elif kind == 'G':
        path('我的公共活动与消除报价', f'yonder read accusations {focus.whole}')
    if scope:
        backlinks()
        return result
    if kind == 'O':
        path('核对物件、说明与可见的内部空间', f"yonder read object {result['subject']}")
        path('谈论它用这枚标记', focus.whole)
        result['help'] = '尚未核实物件。以下是问法和做法，不代表持有、可以进入或有权交付。'
    if pins.accepts(cited.kind, suffix):
        paths.extend(pins.paths(reader.notes, cited.kind, cited.frame(suffix)))
        if cited.kind != 'Q' and subject.origin:
            paths.append(pins.shelf_path(cited.frame(suffix)))
    if suffix:
        path('整件', focus.whole)
    if kind == 'M':
        path('当时的交谈（自寄信除外）', f'yonder {focus.whole} --context')
    if kind == 'Q':
        return describe_question(reader, address, suffix, result)
    if suffix:
        backlinks()
        if kind == 'D':
            path('谁也在读这篇文章', 'yonder presence ' + focus.whole)
        return result

    if kind in 'GS':
        for title, code in routes(reader, subject):
            path(title, code)
    if kind in question.SCOPES:
        paths.extend(pins.guides(reader.notes, address))
    if kind in question.PLACES:
        path('这里的交谈', f'yonder list messages {focus.whole}')
        if kind in 'GS':
            place = dict(space_id=hex_id(key)) if kind == 'S' else {}
            offer('这里的承诺', 'promises', **place)
            offer('这里的物件', 'objects', **(place or dict(hall=True)))
    if kind == 'G':
        path('我收藏的问法', f'yonder list pins {focus.whole}')
        for title, action in [('名册', 'people'), ('书架', 'search'), ('未读修订', 'revision-updates')]:
            offer(title, action)
        offer('我尚未结束的承诺', 'promises', personal='issued', outstanding=True, include_spaces=True)
        offer('命令目录', 'choices')
        offer('等我确认的邀请', 'promises', personal='review')
        offer('等待我确认的交付', 'reviews')
    for link in focus.followups(kind):
        offer(link.title, link.action, **{link.field: hex_id(key)})
    backlinks()
    if kind in 'UYRGDFSV':
        code = focus.whole
        path('此刻在哪里' if kind in 'UY' else '谁也在这里', 'yonder presence ' + code)
        if kind == 'Y':
            path('只说给这一轮听', 'yonder say ' + code)
        elif kind in 'GDFSV':
            path('在这里说一句，隐身的人也可能听见', 'yonder say ' + code)
    if kind in brief.ORIGINAL_KINDS:
        offer('若是我写的整份原文，能用在哪里', 'choices', focus=address.frame(), reuse=True)
    if kind != 'G' and any(roles_for(kind)):
        offer('相关命令与角色', 'choices', focus=subject.frame())
    for op, title, name in shortcuts(kind):
        path(title + ' · ' + name, command_code(reader.notes, op, {name: subject.frame()}))
    if not paths:
        result['help'] = '类型说明　yonder help ' + focus.whole
    return result
