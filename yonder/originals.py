"""Read immutable text from rows already selected in the caller's authorized snapshot."""
from codecs import utf_8_decode

from .common import MAX_REPLY, encode
from .store import Problem

# Reserve the rest for the enclosing page, context and encrypted envelope.
INLINE_BYTES = MAX_REPLY // 2


def preview(db, table, item, characters):
    with db.blobopen(table, 'body', item.pop('_row'), readonly=True) as source:
        # At most four bytes per character, plus one character to detect clipping.
        text, _ = utf_8_decode(source.read(4 * (characters + 1)))
        item.update(preview=text[:characters], truncated=len(text) > characters)


def fill(db, table, items, budget=INLINE_BYTES):
    """Return the length of the whole prefix. Only byte counts travel for the rest."""
    count = 0
    for item in items:
        with db.blobopen(table, 'body', item.pop('_row'), readonly=True) as source:
            if len(source) <= budget:
                text = source.read().decode()
                budget -= len(encode(text))
                if budget >= 0:
                    item['body'] = text
                    count += 1
                    continue
            item['body_bytes'] = len(source)
            budget = 0
    return count


def detail(db, table, item, offset):
    if offset is None:
        fill(db, table, [item])
        return item
    with db.blobopen(table, 'body', item.pop('_row'), readonly=True) as source:
        if offset >= len(source):
            raise Problem('invalid_offset', 'offset outside the original')
        source.seek(offset)
        # One input byte can cost six in JSON (\u0001). Leave an unfinished
        # code point for the next read; the client advances by UTF-8 length.
        raw = source.read((INLINE_BYTES - 2) // 6)
        try:
            text, _ = utf_8_decode(raw, 'strict', source.tell() == len(source))
        except UnicodeDecodeError:
            raise Problem('invalid_offset', 'start at a UTF-8 character boundary') from None
        return dict(message_id=item['message_id'], body_bytes=len(source), body_offset=offset, body_part=text)
