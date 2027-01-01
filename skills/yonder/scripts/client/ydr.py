"""Elaborate pure expressions to the same Q and C originals as the interactive editor.

No argv, endpoint, authority, answers or receipts in the language environment.
"""
from dataclasses import replace
import json
from pathlib import Path
import re

from . import cli_forms as c, crossings, question as q, relation, text_refs
from .addresses import Address, origin_of
from .cli_request import InvalidRequest
from .common import hex_id
from .ydr_syntax import LIMIT, Parser


SHELF = Path(__file__).parent.parent / 'stdlib'


def library(name):
    """Only flat release names, never a path or a lookup relative to user input."""
    if not isinstance(name, str) or not re.fullmatch('[a-z][a-z0-9-]{0,63}', name):
        raise InvalidRequest('invalid_ydr', '请使用发行作品名。')
    path = SHELF / (name + '.ydr')
    if path.is_symlink() or not path.is_file():
        raise InvalidRequest('invalid_ydr', '没有这份作品：' + name)
    with path.open('rb') as stream:
        return stream.read(LIMIT + 1).decode()


SELF = object()
COMMAND = (c.CommandForm, c.Steps)
TYPES = {'Q', 'C', 'text', 'number', 'column', *'UDGOSMRFVEZ'}
# Constructor name -> positional arity, whether named arguments are accepted.
CONSTRUCTORS = {
    'address': (1, False), 'text': (None, False), 'ask': (1, True),
    'search': (0, True), 'people': (0, True), 'mentions': (None, False),
    'union': (None, False), 'intersect': (None, False), 'bind': (1, True),
    'then': (2, True), 'together': (2, True), 'step': (2, False),
    'role': (1, True), 'result': (1, True), 'write': (2, False),
    'reuse': (1, False), 'define': (1, True), 'scope': (2, False),
    'use': (1, True), 'parameter': (2, False), 'source': (1, False),
}


def kind(value):
    if isinstance(value, q.Question):
        return 'Q'
    if isinstance(value, COMMAND):
        return 'C'
    if isinstance(value, crossings.Point):
        return 'column'
    if isinstance(value, Address):
        return value.subject.kind
    if value is SELF:
        return 'U'
    return 'number' if isinstance(value, int) else 'text'


def original(origin, text):
    if text.startswith('["command",'):
        value = c.command_original(origin, text)
        if not isinstance(value, COMMAND):
            raise InvalidRequest(*c.INVALID)
        return value
    value = q.Question(text)
    if q.local_only(*value.unpack()):
        raise InvalidRequest(*q.PRIVATE)
    return value


class Module:
    def __init__(self, source, filename, origin, reader=None, *, parameters=None, parent=None):
        self.defs, self.source = Parser(source, filename).module()
        self.reader, self.origin = reader, origin
        self.values = {}
        self.questions, self.columns, self.commands = ({}, {}, {}) if not parent else (
            parent.questions, parent.columns, parent.commands)
        self.parameters = parameters or {}
        self.used = set()
        self.modules = {} if not parent else parent.modules
        self.budget = [4096, 8 * LIMIT] if not parent else parent.budget
        self.charge(len(source.encode()), self.defs['return'].body.site)
        self.dependencies = {}
        self.check()

    def check(self):
        active = set()
        known = set(CONSTRUCTORS) | set(c.COMMANDS) | {'self', 'guild'}

        def visit(name):
            item = self.defs[name]
            site = item.body.site
            if name in active:
                raise site.error('定义不能循环引用。')
            if name in self.dependencies:
                return
            if len(active) >= 48:
                raise site.exhausted()
            if name in known or not set(item.parameters.values()) <= TYPES:
                raise site.error('请核对原语名和参数类型。')
            active.add(name)
            deps = set()
            for expr in item.body.walk():
                word = expr.word
                if word.startswith(('"', '[')) or word.isdecimal() or word in item.parameters:
                    continue
                if word in self.defs:
                    deps.add(word)
                elif word not in known:
                    raise expr.site.error('未定义：' + word)
                elif word in c.COMMANDS:
                    names = {k for k, _ in expr.arguments or () if k}
                    if word != 'ask' and not names <= c.COMMANDS[word].roles.keys():
                        raise expr.site.error('请核对 ' + word + ' 的角色。')
            deps = sorted(deps)
            for dep in deps:
                visit(dep)
            self.dependencies[name] = deps
            active.remove(name)

        for name in self.defs:
            visit(name)

    def evaluate(self):
        for name in self.dependencies:
            if not self.defs[name].parameters:
                self.call(name, [], {})
        for work, site in self.commands.values():
            for part in c.parts(work).forms:
                for role, ref in part.sources.items():
                    address, column = next(q.frames(ref))
                    schema = self.columns.get(hex_id(address.object_id), {})
                    if column not in schema or not part.accepts(role, schema[column]):
                        raise site.error('请带上答案列的原问题，并核对选择角色 ' + role)
        if unused := self.parameters.keys() - self.used:
            raise self.defs['return'].body.site.error('未知参数：' + '、'.join(sorted(unused)))
        return self.values['return']

    def address(self, value):
        if isinstance(value, q.Question):
            return Address(*self.origin, 'Q', int(value.key, 16))
        if isinstance(value, COMMAND):
            return value.address
        if isinstance(value, Address):
            return value.citation
        raise InvalidRequest(*c.INVALID)

    def wire(self, value):
        if isinstance(value, (str, int)):
            return str(value)
        if isinstance(value, crossings.Point):
            return value.ref
        return self.address(value).frame()

    def describe(self, value, site):
        if not isinstance(value, q.Question):
            raise site.error('这里需要 Q。')
        if value.key not in self.columns:
            if not self.reader or len(self.columns) >= 48:
                raise site.exhausted()
            packet = [v.text for v in self.questions.values()]
            self.charge(sum(len(t) for t in packet), site)
            query = dict(question_id=value.key, questions=packet, describe_only=True)
            # No execution, publication, cursor movement or proof submission on inspection.
            status, info = self.reader.send(self.reader.member, 'answers', query, '')
            if status != 200:
                raise site.error(info.get('hint') or info.get('detail') or '请核对关系、列、条件和权限。', info.get('error', 'invalid_question'))
            if origin_of(info) != self.origin:
                raise site.error('公会不符。')
            self.columns[value.key] = {r['name']: r['kind'] for r in info['columns']}
        return self.columns[value.key]

    def charge(self, size, site):
        self.budget[1] -= size
        self.budget[0] -= 1
        if min(self.budget) < 0:
            raise site.exhausted()

    def call(self, name, args, fields):
        item = self.defs[name]
        params = item.parameters
        if not params and name in self.values:
            value = self.values[name]
        else:
            env = dict(zip(params, args))
            if (len(args) > len(params) or env.keys() & fields.keys()
                    or {k: kind(v) for k, v in (env | fields).items()} != params):
                raise item.body.site.error(f'{name} 需要 {params}')
            value = self.eval(item.body, env | fields)
            if item.kind in ('Q', 'C') and kind(value) != item.kind:
                raise item.body.site.error('声明需要 ' + item.kind)
            if not params:
                self.values[name] = value
        if params:
            return value
        if args:
            raise item.body.site.error('请按角色名填写。')
        return self.bind(value, fields) if fields else value

    def eval(self, expr, env):
        word, site = expr.word, expr.site
        self.charge(0, site)
        args, fields = [], {}
        for name, arg in expr.arguments or ():
            value = self.eval(arg, env)
            if name:
                fields[name] = value
            else:
                args.append(value)
        try:
            if word in env:
                if args:
                    raise site.error('请按角色名填写。')
                value = self.bind(env[word], fields) if fields else env[word]
            elif word in self.defs:
                value = self.call(word, args, fields)
            elif word in CONSTRUCTORS or word in c.COMMANDS:
                value = self.construct(word, args, fields, site)
            elif expr.arguments is not None:
                raise InvalidRequest(*c.INVALID)
            elif word == 'guild':
                value = Address(*self.origin, 'G', self.origin[1])
            elif word == 'self':
                value = SELF
            elif word.startswith('['):
                value = original(self.origin, word)
            elif word.startswith('"'):
                value = json.loads(word)
                if '\0' in value:
                    raise InvalidRequest(*c.INVALID)
            else:
                value = int(word)
            if isinstance(value, q.Question):
                self.charge(len(value.text), site)
                if self.questions.setdefault(value.key, value) != value:
                    raise InvalidRequest(*q.INVALID)
                if self.reader:
                    self.describe(value, site)
            elif isinstance(value, COMMAND):
                if len(c.parts(value).forms) > 64:
                    raise site.exhausted()
                self.charge(len(value.text()), site)
                prior, _ = self.commands.setdefault(value.address, (value, site))
                if len(self.commands) > 128:
                    raise site.exhausted()
                if prior != value:
                    raise site.error('命令地址冲突。')
                for part in c.parts(value).forms:
                    if part.wording:
                        self.charge(sum(len(part.fixed.get(name, '')) for _, name in part.wording.parts), site)
            elif isinstance(value, str):
                self.charge(len(value), site)
            if expr.column:
                column = self.describe(value, site)[expr.column]
                return crossings.Point(self.address(value), ':' + expr.column, column)
            return value
        except InvalidRequest as error:
            if error.result['hint'].startswith(site.file + ':'):
                raise
            raise site.error(str(error), error.result['error']) from None
        except (AttributeError, TypeError, ValueError, KeyError, IndexError, OverflowError, RecursionError):
            raise site.error('请核对 ' + word[:48] + ' 的类型、参数和角色。') from None

    def bind(self, value, fields):
        if isinstance(value, q.Question):
            action, data = value.unpack()
            if action != 'ask':
                data = dict(sql=q.application(self.address(value)))
            pairs = data.get('bindings', []).copy()
            for name, arg in fields.items():
                literal = "'" + arg.replace("'", "''") + "'" if isinstance(arg, str) else self.wire(arg)
                pairs.append(dict(name=name, value=literal))
            return relation.constrained('ask', data, pairs, {})
        plan = c.parts(value)
        parts = list(plan.forms)
        for name, arg in fields.items():
            if isinstance(arg, crossings.Point):
                plan = c.suggest(arg, replace(plan, forms=tuple(parts)), [name])
                parts = list(plan.forms)
                continue
            for i, role in plan.slots(name):
                part = parts[i]
                accepted, _ = part.definition.roles[role]
                if role not in part.vacant or (i, role) in plan.links:
                    raise InvalidRequest(*c.INVALID)
                if accepted != 'text' and kind(arg) not in accepted:
                    raise InvalidRequest(*c.INVALID)
                raw = 'self' if arg is SELF and accepted == 'U' else self.wire(arg)
                parts[i] = replace(part, fixed=part.fixed | {role: raw})
        return replace(plan, forms=tuple(parts)).compact()

    def construct(self, op, args, fields, site):
        if op in c.COMMANDS and not (op == 'ask' and args):
            if args:
                raise InvalidRequest(*c.INVALID)
            return self.bind(c.CommandForm(self.origin, op, {}), fields)
        arity, named = CONSTRUCTORS[op]
        if arity is not None and len(args) != arity or not named and fields:
            raise InvalidRequest(*c.INVALID)
        first = args[0] if args else None
        if op == 'parameter':
            default = args[1]
            value = self.parameters.get(first, default)
            if (not first.isidentifier() or type(default) not in (str, int) or type(value) is not type(default)
                    or isinstance(value, str) and '\0' in value):
                raise site.error('请核对参数名和默认值的类型。')
            self.used.add(first)
            return value
        if op == 'use':
            if first in self.modules or len(self.modules) >= 12:
                raise site.error('作品依赖成环或嵌套过深。')
            self.modules[first] = True
            try:
                return Module(library(first), first + '.ydr', self.origin, self.reader,
                              parameters=fields, parent=self).evaluate()
            finally:
                del self.modules[first]
        if op == 'source':
            if isinstance(first, COMMAND):
                return first.text()
            if isinstance(first, q.Question):
                return first.text
            raise site.error('请给出 Q 或 C。')
        if op == 'address':
            a = Address.parse(first)
            if a.kind in 'QC':
                raise site.error('Q、C 请随源码带上定义。')
            return a
        if op == 'text':
            return ''.join(map(self.wire, args))
        if op in ('search', 'people'):
            if fields.keys() - {'keyword'} or not isinstance(fields.get('keyword', ''), str):
                raise InvalidRequest(*q.INVALID)
            return q.describe(op, fields)
        if op == 'mentions':
            if not args or any(isinstance(arg, (str, int)) for arg in args):
                raise InvalidRequest(*q.INVALID)
            return q.describe(op, dict(targets=[self.wire(arg) for arg in args]))
        if op == 'ask':
            value = q.describe('ask', dict(sql=first))
            return self.bind(value, fields) if fields else value
        if op == 'scope':
            action, data = first.unpack()
            if action not in ('ask', 'mentions') or 'scope' in data:
                raise InvalidRequest(*q.INVALID)
            return q.describe('ask', data | dict(scope=q.scope_of(args[1])))
        if op == 'bind':
            return self.bind(first, fields)
        if op in ('union', 'intersect'):
            members = set()
            schemas = {}
            for arg in args:
                if isinstance(arg, crossings.Point):
                    a, suffix = arg.address, arg.suffix
                    schemas.setdefault(a, {})[arg.role] = arg.kind
                else:
                    a, suffix = self.address(arg), ''
                    schemas[a] = self.describe(arg, site)
                members.add((a, suffix))
            action, data = crossings.combine_typed(op, sorted(members), schemas)
            return first if 'original' in data else q.describe(action, data)
        if op in ('then', 'together'):
            plan = c.compose(*args, '' if op == 'then' else None)
            left, right = map(c.parts, args)
            links = dict(plan.links)
            for target, source in fields.items():
                for slot in right.slots(target):
                    dest = c.shift(slot, len(left.forms))
                    if dest in links or not isinstance(source, str) or not source:
                        raise InvalidRequest(*c.INVALID)
                    links[dest] = left.result(source)
            return replace(plan, links=links)
        if op == 'step':
            return c.parts(first).section(args[1] - 1, args[1])
        if op in ('result', 'role'):
            specs = [k + '=' + v for k, v in fields.items()]
            return c.name_roles(first, specs if op == 'role' else [], specs if op == 'result' else [])
        if op == 'reuse':
            return c.reuse_text(first)
        if op == 'write':
            return c.write(first, text_refs.local(args[1]))
        if op == 'define' and isinstance(first, c.CommandForm) and fields and not first.relation:
            return replace(first, relation=tuple(fields.items()))
        raise InvalidRequest(*c.INVALID)

    def save(self):
        for value in self.questions.values():
            self.reader.notes.keep(value, columns=self.columns[value.key])
        for value, _ in self.commands.values():
            c.store(self.reader.notes, value)
