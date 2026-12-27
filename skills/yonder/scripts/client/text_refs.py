"""Translate prose, never destinations. A NUL frame is distinct from ordinary braces."""
import codecs
import re

from .addresses import Address, AddressBook, CODE, UnknownReference
from .cli_request import InvalidRequest


CROSS_GUILD = 'UDIVHCP'
SPECIAL = re.compile('[⟬⟭]')
FRAME = re.compile(r'\x00\{([^{}]{52})\}')


def literal(text):
    return text.replace('⟬', '⟬⟬').replace('⟭', '⟭⟭')


def expand_chunks(chunks, *, verbatim=False, private=False):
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
            elif match := CODE.match(text, pos):
                code = match[0]
                codes[code] = None
                parts.append(code)
                start = match.end()
            elif pos + 1 == len(text) or (text[pos] == '⟬' and '⟭' not in text[pos:pos+22] and len(text)-pos < 22):
                start = pos
                break
            else:
                raise InvalidRequest('invalid_reference', '本机引用的写法如 ⟬D5⟭；原样写出短码请用 ⟬⟬D5⟭⟭。尚未发送。')
        else:
            parts.append(text[start:])
            start = len(text)
        tail = text[start:]
        if codes:
            resolved = AddressBook().lookup(codes)
            for code, address in resolved.items():
                if not private and address.kind not in CROSS_GUILD + 'M':
                    raise InvalidRequest('invalid_reference', f'{code} 不能作为公开提及。尚未发送。')
                codes[code] = '\0{' + address.stable + '}'
        yield ''.join(codes.get(p, p) for p in parts).encode()
    decoder.decode(b'', final=True)
    if tail:
        raise InvalidRequest('invalid_reference', '短码括号不完整；要原样写出 ⟬ 或 ⟭，请写成 ⟬⟬ 或 ⟭⟭。尚未发送。')


def expand(text, **options):
    return b''.join(expand_chunks([text.encode()], **options)).decode()


def diagnostic(value):
    """An unavailable book must not make a literal look like a usable code."""
    if isinstance(value, dict):
        return {k: diagnostic(v) for k, v in value.items()}
    if isinstance(value, list):
        return [diagnostic(v) for v in value]
    if isinstance(value, str):
        return literal(value).replace('\0', '')
    return value


def collect(text, frames):
    """Stash explicit frame identities for the same transaction as structured IDs."""
    if '\0' in FRAME.sub('', text):
        raise UnknownReference
    for match in FRAME.finditer(text):
        if match[0] not in frames:
            frames[match[0]] = Address.parse(match[1])


def render(text, frames, codes):
    return FRAME.sub(lambda m: codes[frames[m[0]]], text)


def contains(body, query):
    """An expanded query contains only whole frames. Never start inside one."""
    at = body.find(query)
    if at < 0 or '\0' not in body:
        return at >= 0
    for frame in FRAME.finditer(body):
        if at <= frame.start():
            return True
        if at < frame.end():
            at = body.find(query, frame.end())
            if at < 0:
                return False
    return True


def clip(text, limit):
    """Limit a wire excerpt by logical characters, never by part of an address."""
    start = 0
    for match in FRAME.finditer(text):
        if match.start() - start >= limit:
            break
        limit -= match.start() - start + 1
        start = match.end()
    return text[:start + limit]
