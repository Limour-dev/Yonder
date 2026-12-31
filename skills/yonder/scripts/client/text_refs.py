"""Translate prose, never destinations. A NUL frame is distinct from ordinary braces."""
import codecs
import re

from .addresses import Address, AddressBook, CODE, LOCATED, SUFFIX, UnknownReference, located, parse_location
from .cli_request import InvalidRequest


CROSS_GUILD = 'UDIVHKAQCZ'
SPECIAL = re.compile('[⟬⟭]')
FRAME = re.compile(r'\x00\{([^{}]{52})(:' + SUFFIX + r')?\}')


def literal(text):
    return text.replace('⟬', '⟬⟬').replace('⟭', '⟭⟭')


def expand_chunks(chunks, *, verbatim=False, private=False, parcels=(), references_only=False):
    decoder = codecs.getincrementaldecoder('utf8')()
    tail = ''
    for chunk in chunks:
        text = tail + decoder.decode(chunk)
        if '\0' in text:
            raise InvalidRequest('invalid_text', 'NUL is not text; nothing sent')
        if verbatim:
            yield text.encode()
            continue
        parts, codes = [], {}
        start = 0
        while mark := SPECIAL.search(text, start):
            pos = mark.start()
            parts.append(text[start:pos])
            if text[pos:pos+2] in ('⟬⟬', '⟭⟭'):
                parts.append(text[pos])
                start = pos + 2
            elif match := CODE.match(text, pos) or LOCATED.match(text, pos):
                code = match[0]
                codes[code] = None
                parts.append(code)
                start = match.end()
            elif pos + 1 == len(text) or (text[pos] == '⟬' and (len(text)-pos < 60 or text.startswith(('⟬Q', '⟬K'), pos)) and '⟭' not in text[pos:]):
                start = pos
                break
            else:
                raise InvalidRequest('invalid_reference', '本机引用的写法如 ⟬D5⟭；原样写出短码请用 ⟬⟬D5⟭⟭。尚未发送。')
        else:
            parts.append(text[start:])
            start = len(text)
        tail = text[start:]
        if codes:
            try:
                refs = [parse_location(code) for code in codes]
            except UnknownReference:
                raise InvalidRequest('invalid_reference', '请核对原件的位置或问题角色。尚未发送。') from None
            for code, (address, suffix) in zip(codes, AddressBook().resolve_many(refs), strict=True):
                if address.kind == 'O':
                    if not references_only and address not in parcels:
                        raise InvalidRequest('invalid_reference', f'谈论 {code} 请写标记；要寄出实物须另加 --object {code}。尚未发送。')
                    # Only the envelope carries custody. The original always says Z.
                    address = address.citation
                if address.kind == 'C' and address.node == address.guild:
                    raise InvalidRequest('invalid_reference', '家里的安排和邀请命令不能随信传递。')
                if not private and address.kind not in CROSS_GUILD + 'M':
                    raise InvalidRequest('invalid_reference', f'{code} 不能作为公开提及。尚未发送。')
                codes[code] = address.frame(suffix)
        yield ''.join(codes.get(p, p) for p in parts).encode()
    decoder.decode(b'', final=True)
    if tail:
        raise InvalidRequest('invalid_reference', '短码括号不完整；要原样写出 ⟬ 或 ⟭，请写成 ⟬⟬ 或 ⟭⟭。尚未发送。')


def expand(text, **options):
    return b''.join(expand_chunks([text.encode()], **options)).decode()


def expand_sql(text):
    # Apostrophes toggle quoting; a doubled apostrophe leaves us in the same
    # state. Never consult the address book for characters inside a literal.
    if '\0' in text:
        raise InvalidRequest('invalid_text', 'NUL is not text; nothing sent')
    expanded = "'".join(part if i % 2 else expand(part, references_only=True) for i, part in enumerate(text.split("'")))
    return sql_names(expanded, local=False)


_SQL_TOKEN = re.compile(r"'(?:[^']|'')*'|\x00\{[^{}]+\}|\w+|\S")
_KEYWORDS = frozenset('select distinct as from inner join on where and in timestamp'.split())


def sql_names(sql, *, local):
    """Translate column spellings only. Each SELECT has its own table aliases.

    No interpretation of the query here: unknown names, types and the grammar
    itself are checked by the guild. The vocabulary never leaves this device.
    """
    tokens = list(_SQL_TOKEN.finditer(sql))
    words = [m[0] for m in tokens]
    scopes, stack = [[]], []
    current = scopes[0]
    for i, word in enumerate(words):
        if word == '(':
            stack.append(current)
            if i + 1 < len(words) and words[i + 1].lower() == 'select':
                current = []
                scopes.append(current)
        elif word == ')' and stack:
            current = stack.pop()
        current.append(i)

    edits = {}
    for scope in scopes:
        tables, declarations = {}, set()
        for i in scope:
            if words[i].lower() not in ('from', 'join') or i + 1 >= len(words):
                continue
            source = words[i + 1]
            declarations.add(i + 1)
            alias = source
            j = i + 2
            if j < len(words) and words[j].lower() == 'as':
                j += 1
            if j < len(words) and words[j].isidentifier() and words[j].lower() not in _KEYWORDS:
                alias = words[j]
                declarations.add(j)
            match = FRAME.fullmatch(source)
            if match:
                names = AddressBook().names(Address.parse(match[1]))
                tables[alias] = names.labels if local else names.roles
            else:
                tables[alias] = {}
        if not any(tables.values()):
            continue
        for i in scope:
            name = words[i]
            if i in declarations or not name.isidentifier() or not i or words[i-1].lower() == 'as':
                continue
            if words[i-1] == '.' and i >= 2:
                mapping = tables.get(words[i-2], {})
            elif name.lower() in _KEYWORDS or i + 1 < len(words) and words[i+1] == '.':
                continue
            elif len(tables) == 1:
                mapping = next(iter(tables.values()))
            else:
                if not local and any(name in mapping for mapping in tables.values()):
                    raise InvalidRequest('invalid_question', '多个来源时请用表别名指明本地角色，如 p.Author。')
                continue
            if name in mapping:
                edits[i] = mapping[name]
    parts, start = [], 0
    for i in sorted(edits):
        parts.extend((sql[start:tokens[i].start()], edits[i]))
        start = tokens[i].end()
    return ''.join(parts) + sql[start:]

def diagnostic(value):
    """An unavailable book must not make a literal look like a usable code."""
    if isinstance(value, dict):
        return {k: diagnostic(v) for k, v in value.items()}
    if isinstance(value, list):
        return [diagnostic(v) for v in value]
    if isinstance(value, str):
        return literal(value).replace('\0', '')
    return value


def references(text, kinds):
    """Only explicit addresses, before shortening. An example in literal brackets is prose."""
    for match in FRAME.finditer(text):
        if match[1][0] in kinds:
            yield Address.parse(match[1]), (match[2] or '')[1:]


CLAIM = re.compile(r'（[^：，（）\s\x00]+：')


def openings(text):
    """A Q role, a bare relation (not the head of a claim), or an enclosed command."""
    for match in FRAME.finditer(text):
        kind, suffix = match[1][0], match[2]
        if (kind == 'Q' and suffix or kind == 'C'
                or kind == 'K' and not suffix and not CLAIM.match(text, match.end())):
            yield Address.parse(match[1]), (suffix or '')[1:]


def with_parcels(text, attachments, origin):
    """Show one live object at its first exact mark, never at a literal or a foreign Z."""
    live = {}
    for obj in attachments:
        if not obj['taken']:
            address = Address(*origin, 'O', int(obj['object_id'], 16))
            live[address.citation.frame()] = address.frame()
    return FRAME.sub(lambda m: live.pop(m[0], m[0]), text) if live else text


def collect(text, frames):
    """Stash explicit frame identities for the same transaction as structured IDs."""
    if '\0' in FRAME.sub('', text):
        raise UnknownReference
    for match in FRAME.finditer(text):
        # Retired addresses can remain in immutable originals. Show them as
        # inert addresses without allocating a code or enabling a new write.
        if match[1][0] == 'P' and re.fullmatch(r'P(?::[0-7][0-9a-f]{15}){3}', match[1]):
            continue
        if match[0] not in frames:
            if match[2]:
                parse_location(match[1] + match[2])
            frames[match[0]] = Address.parse(match[1])


def render(text, frames, codes):
    def local(match):
        if match[1][0] == 'P':
            return match[0][1:]
        address = frames[match[0]]
        suffix = AddressBook().display_suffix(address, match[2] or '')
        return located(codes[address], suffix[1:])
    return FRAME.sub(local, text)


def local(value, *, sql=False):
    frames = {}
    collect(value, frames)
    # Quoted SQL literals already carry their own escaping.
    text = sql_names(value, local=True) if sql else literal(value)
    return render(text, frames, AddressBook().intern(frames.values()))


def contains(body, query):
    """Literal text cannot match inside a frame. A whole address accepts any locator."""
    if '\0' not in query:
        literal = re.compile(re.escape(query), re.ASCII | re.IGNORECASE)
        start = 0
        for frame in FRAME.finditer(body):
            if literal.search(body, start, frame.start()):
                return True
            start = frame.end()
        return literal.search(body, start) is not None
    parts = []
    start = 0
    for frame in FRAME.finditer(query):
        parts.append(re.escape(query[start:frame.start()]))
        # ASCII case folding is for words, never the tag (Z vs z) or a role name.
        parts.append('(?-i:' + re.escape(frame[0][:-1]) + ')')
        if not frame[2]:
            parts.append('(?::' + SUFFIX + ')?')
        parts.append('}')
        start = frame.end()
    parts.append(re.escape(query[start:]))
    # The first NUL in a match must coincide with the start of a frame.
    pattern = re.compile(''.join(parts), re.ASCII | re.IGNORECASE)
    prefix = query.index('\0')
    start = 0
    for frame in FRAME.finditer(body):
        at = frame.start() - prefix
        if at >= start and pattern.match(body, at):
            return True
        start = frame.end()
    return False


def clip(text, limit):
    """Limit a wire excerpt by logical characters, never by part of an address."""
    start = 0
    for match in FRAME.finditer(text):
        if match.start() - start >= limit:
            break
        limit -= match.start() - start + 1
        start = match.end()
    return text[:start + limit]
