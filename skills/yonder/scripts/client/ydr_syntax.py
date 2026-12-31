"""A .ydr module is a finite set of named expressions and a single export."""
from dataclasses import dataclass
import json
import re

from .cli_request import InvalidRequest
from .common import encode


LIMIT = 512 * 1024
TOKEN = re.compile(r'\s+|#[^\n]*|[\w]+(?:-[\w]+)*|[(),.;:=]|"(?:[^"\\]|\\.)*"|\[')


@dataclass(frozen=True)
class Site:
    file: str
    line: int
    column: int
    definition: str

    def error(self, hint, code='invalid_ydr'):
        return InvalidRequest(code, f'{self.file}:{self.line}:{self.column} [{self.definition}] {hint}')

    def exhausted(self):
        return self.error('源文件、展开或组合超过预算。', 'resource_unavailable')


@dataclass(frozen=True)
class Expr:
    site: Site
    word: str
    arguments: tuple | None = None
    column: str = ''

    def render(self):
        text = self.word
        if self.arguments is not None:
            args = [(name + '=' if name else '') + arg.render() for name, arg in self.arguments]
            text += '(' + ', '.join(args) + ')'
        return text + ('.' + self.column if self.column else '')

    def walk(self):
        yield self
        for _, arg in self.arguments or ():
            yield from arg.walk()

@dataclass(frozen=True)
class Definition:
    kind: str
    parameters: dict
    body: Expr

    def render(self, name):
        if self.kind == 'return':
            return 'return ' + self.body.render() + ';'
        params = ', '.join(f'{k}: {v}' for k, v in self.parameters.items())
        return f'{self.kind} {name}' + (f'({params})' if params else '') + ' = ' + self.body.render() + ';'


class Parser:
    def __init__(self, text, file):
        self.text, self.file = text, file
        self.offset = 0
        self.line = self.column = 1
        self.name = 'module'
        self.comments = []
        self.left = 16384
        if len(text.encode()) > LIMIT:
            raise self.site.exhausted()
        self.advance()

    @property
    def site(self):
        return Site(self.file, self.line, self.column, self.name)

    def advance(self):
        while self.offset < len(self.text):
            match = TOKEN.match(self.text, self.offset)
            if not match:
                raise self.site.error('无法识别的字符或未闭合的字符串。')
            token = match[0]
            self.start = self.site
            end = match.end()
            if token.startswith(('"', '[')):
                # The only aggregate literal is a verbatim Q/C original from the wire.
                try:
                    obj, end = json.JSONDecoder().raw_decode(self.text, self.offset)
                    token = encode(obj).decode()
                except (ValueError, OverflowError, RecursionError):
                    raise self.site.error('无效的字符串或原件。') from None
            raw = self.text[self.offset:end]
            self.offset = end
            lines = raw.count('\n')
            self.line += lines
            self.column = len(raw.rsplit('\n', 1)[1]) + 1 if lines else self.column + len(raw)
            self.left -= 1
            if self.left < 0:
                raise self.start.exhausted()
            if token.startswith('#'):
                self.comments.append(token)
            elif not token.isspace():
                self.token = token
                return
        self.start, self.token = self.site, ''

    def take(self, token):
        if self.token != token:
            raise self.start.error('这里需要 ' + token)
        self.advance()

    def identifier(self):
        name = self.token
        if not name.isidentifier() or name in ('self', 'guild', 'return'):
            raise self.start.error('需要不与保留字重名的标识符。')
        self.advance()
        return name

    def expr(self, depth=0, head=None):
        if depth > 48:
            raise self.start.exhausted()
        if head:
            site, word = head
        else:
            site, word = self.start, self.token
            if not word.startswith(('"', '[')) and not re.fullmatch(r'[\w-]+', word):
                raise site.error('需要值、名称或构造式。')
            self.advance()
        args = None
        if self.token == '(':
            self.advance()
            args, named = [], set()
            while self.token != ')':
                first = self.start, self.token
                if not first[1].startswith(('"', '[')) and not re.fullmatch(r'[\w-]+', first[1]):
                    raise self.start.error('需要参数。')
                self.advance()
                name = ''
                if self.token == '=':
                    name = first[1]
                    if not name.isidentifier() or name in named:
                        raise first[0].error('角色名无效或重复。')
                    named.add(name)
                    self.advance()
                    first = None
                elif named:
                    raise first[0].error('位置参数须在命名参数之前。')
                args.append((name, self.expr(depth + 1, first)))
                if self.token != ',':
                    break
                self.advance()
            self.take(')')
            args = tuple(args)
        column = ''
        if self.token == '.':
            self.advance()
            column = self.identifier()
        return Expr(site, word, args, column)

    def module(self):
        definitions, lines = {}, []
        while self.token:
            kind = self.token
            if kind not in ('Q', 'C', 'let', 'return') or 'return' in definitions:
                raise self.start.error('请用 Q、C、let 声明，最后用 return 导出。')
            self.name = kind
            self.advance()
            params = {}
            if kind != 'return':
                self.name = self.identifier()
                if self.name in definitions:
                    raise self.start.error('重复定义 ' + self.name)
                if self.token == '(':
                    self.advance()
                    while self.token != ')':
                        key = self.identifier()
                        if key in params:
                            raise self.start.error('重复参数 ' + key)
                        self.take(':')
                        params[key] = self.identifier()
                        if self.token != ',':
                            break
                        self.advance()
                    self.take(')')
                self.take('=')
            item = Definition(kind, params, self.expr())
            definitions[self.name] = item
            lines.extend(self.comments)
            self.comments.clear()
            lines.append(item.render(self.name))
            self.take(';')
        if 'return' not in definitions:
            raise self.site.error('缺少 return。')
        return definitions, '\n'.join(lines + self.comments) + '\n'
