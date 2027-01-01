"""The editor consumes stdin, never paths or authority from a work."""
import json

from . import cli_forms as c, question as q, reading, text_refs
from .addresses import Address, WrongOrigin
from .cli_request import InvalidRequest
from .common import hex_id
from .ydr import COMMAND, CONSTRUCTORS, Module, kind, library
from .ydr_syntax import LIMIT, Parser


def register(commands):
    editor = commands.add_parser('ydr', help='check or keep .ydr from stdin; export a Q or C')
    editor.add_argument('operation', choices=('catalog', 'source', 'fmt', 'check', 'import', 'export', 'wait'))
    editor.add_argument('target', nargs='?', help='guild for check/import; Q or C for export')
    editor.add_argument('--name', default='stdin.ydr', help='diagnostic label, not a path to open')
    editor.add_argument('--state', help='previous wait fingerprint; omit for baseline')
    editor.add_argument('--seconds', type=int, default=30)


def editable(source, origin):
    """Recover lexical edges in SELECTs and ordinary calls without re-running the work.

    The exact literal is part of the grammar: keep it whenever a nicer spelling
    would lose information (e.g. an exact scope, a locator or a receipt graph).
    """
    definitions, normalized = Parser(source, 'export.ydr').module()
    names, lines = {}, []

    def quote(value):
        return json.dumps(value, ensure_ascii=False)

    def string(value):
        parts, at = [], 0
        for match in text_refs.FRAME.finditer(value):
            if match[2] or match[1] not in names:
                return None
            if at < match.start():
                parts.append(quote(value[at:match.start()]))
            parts.append(names[match[1]])
            at = match.end()
        if not parts:
            return quote(value) if '\0' not in value else None
        if at < len(value):
            parts.append(quote(value[at:]))
        return 'text(' + ', '.join(parts) + ')'

    def expression(op, data):
        if op == 'ask' and data.keys() == {'sql'}:
            if sql := string(data['sql']):
                return 'ask(' + sql + ')'
        if op in ('search', 'people') and data.keys() <= {'keyword'}:
            if not data:
                return op + '()'
            if keyword := string(data['keyword']):
                return op + '(keyword=' + keyword + ')'
        if op != 'command' or data['type'] not in c.COMMANDS:
            return None
        cmd = c.COMMANDS[data['type']]
        args = []
        for role, raw in data['values'].items():
            if role not in cmd.roles:
                return None
            accepted, _ = cmd.roles[role]
            if accepted == 'text':
                if not (term := string(raw)):
                    return None
            elif accepted == 'U' and raw == 'self':
                term = 'self'
            elif accepted == 'number' and raw.isdecimal() and not raw.startswith('0'):
                term = raw
            elif (match := text_refs.FRAME.fullmatch(raw)) and not match[2] and match[1][0] not in 'QC':
                term = 'address(' + quote(match[1]) + ')'
            else:
                return None
            args.append(role + '=' + term)
        return data['type'] + '(' + ', '.join(args) + ')'

    for name, item in definitions.items():
        raw = item.body.word
        if item.kind == 'return':
            lines.append(item.render(name))
        elif raw.startswith('['):
            op, data = json.loads(raw)
            text = expression(op, data) or raw
            lines.append(f'{item.kind} {name} = {text};')
            address = Address(*origin, item.kind, int(q.identity(raw), 16))
            names[address.stable] = name
        else:
            return normalized
    result = '\n'.join(lines) + '\n'
    return result if len(result.encode()) <= LIMIT else normalized


def export(reader, root):
    """Walk exact preimages. Never resolve a local short code inside an original."""
    done, active = {}, set()
    remaining = LIMIT

    def visit(address):
        nonlocal remaining
        if address in done:
            return
        if address in active or len(active) >= 48 or len(done) >= 128:
            raise InvalidRequest('resource_unavailable', '定义引用循环或过多。')
        if address.origin != reader.origin:
            raise WrongOrigin
        active.add(address)
        key = hex_id(address.object_id)
        saved = reader.notes.stored(('C:' if address.kind == 'C' else '') + key)
        if not saved:
            status, result = reader.send(reader.member, 'question', dict(question_id=key, with_source=True), '')
            if status != 200:
                raise InvalidRequest(result.get('error', 'unavailable'), '定义不可读或依赖过多。')
            if address == root:
                return result['source']
            text = result['definition']
        else:
            text = saved[0]
        remaining -= len(text.encode())
        if remaining < 0:
            raise InvalidRequest('resource_unavailable', '源码超过导出预算。')
        tag, data = json.loads(text)
        if q.identity(text) != key or (tag == 'command') != (address.kind == 'C'):
            raise InvalidRequest(*q.INVALID)
        if tag != 'command' and q.local_only(tag, data):
            raise InvalidRequest(*q.PRIVATE)
        for dep, _ in q.frames(data, 'QC'):
            if dep.origin == reader.origin:
                visit(dep)
        active.remove(address)
        name = address.kind.lower() + format(address.object_id, 'x')
        done[address] = f'{address.kind} {name} = {text};'
        if address == root:
            return '\n'.join([*done.values(), 'return ' + name + ';', ''])

    return editable(visit(root), reader.origin)


def inspect(module, value):
    if isinstance(value, COMMAND):
        return c.preview(value)
    if isinstance(value, q.Question):
        action, args = value.unpack()
        return dict(question_id=c.intern(module.address(value)), operation=action,
                    roles=module.columns[value.key], conditions=text_refs.diagnostic(args))
    raise InvalidRequest('invalid_ydr', '请用 return 导出整道 Q 或 C。')


def edit(visits, data, stdin, output):
    op, target = data['operation'], data['target']
    if op == 'source':
        return 200, dict(source=library(target))
    if op == 'catalog':
        from .api_generated import SQL_TABLES
        from .addresses import TYPE
        return 200, dict(relations=SQL_TABLES, constructors=CONSTRUCTORS, commands={
            name: dict(roles={k: kind for k, (kind, _) in cmd.roles.items()},
                       results={k: TYPE[field] for k, field in cmd.results.items()},
                       effect=cmd.effect, consent=cmd.consent, atomic=name in c.JOINT)
            for name, cmd in c.COMMANDS.items()})
    if op != 'export':
        raw = stdin.read(LIMIT + 1)
        if len(raw) > LIMIT:
            raise InvalidRequest('resource_unavailable', '单份源码超过 512 KiB。')
        source = raw.decode()
    if op == 'fmt':
        if target:
            raise InvalidRequest('invalid_ydr', 'fmt 只读标准输入。')
        source = Parser(source, data['name']).module()[1]
    else:
        ref = reading.Original.resolve(target) if target else None
        if not ref or ref.suffix or ref.address.kind not in ('QC' if op == 'export' else 'G'):
            raise InvalidRequest('invalid_ydr', '请指定公会；导出时指定整道 Q 或 C。')
        reader = visits.at(ref.address.origin).reader(local=True)
        if op == 'export':
            source = export(reader, ref.address)
        else:
            module = Module(source, data['name'], reader.origin, reader)
            value = module.evaluate()
            result = inspect(module, value)
            if op == 'wait':
                if not isinstance(value, q.Question):
                    raise InvalidRequest('invalid_ydr', '等待需要返回 SELECT 问题。')
                request = dict(question_id=value.key, questions=[v.text for v in module.questions.values()],
                               timeout_seconds=data['seconds'])
                if data.get('state'):
                    request['state'] = data['state']
                status, result = reader.send(reader.member, 'wait-query', request, '')
                if status == 200:
                    result = {k: result[k] for k in ('state', 'status', 'count')}
                return status, result
            if op == 'import':
                module.save()
            return 200, dict(kind=kind(value), saved=op == 'import', export=result,
                             definitions=[dict(name=k, parameters=v.parameters, kind=v.kind,
                                               dependencies=module.dependencies[k]) for k, v in module.defs.items()])
    if output.text is not None:
        raw = source.encode()
        if output.text.write(raw) != len(raw):
            raise OSError('incomplete export')
        output.text.flush()
    return 200, dict(source=source)
