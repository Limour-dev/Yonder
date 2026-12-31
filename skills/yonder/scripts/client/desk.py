"""A private working sheet and portable, plain-text passages. Never publish from a read."""
import argparse
from datetime import datetime, timezone
from functools import partial
import re

from . import text_refs
from .brief import private_database
from .cli_request import InvalidRequest
from .common import valid_id
from .secret_files import read_input


def commands(parsers):
    sheet = parsers.add_parser('sheet', help='private local working sheet for one room; host-readable')
    sheet.add_argument('room_id')
    mode = sheet.add_mutually_exclusive_group()
    mode.add_argument('--save', action='store_true', help='replace from stdin')
    mode.add_argument('--clear', action='store_true', help='discard this working sheet')
    mode.add_argument('--text', action='store_true', help='export exact bytes privately for review')
    message = parsers.choices['message']
    view = message.add_mutually_exclusive_group()
    view.add_argument('--items', default=argparse.SUPPRESS, help='Markdown item ordinals, e.g. 03,24,25,17')
    view.add_argument('--outline', action='store_true', help='locate Markdown sections without marking read')
    view.add_argument('--text', action='store_true', help='export privately; no read mark or permission to redistribute')
    message.add_argument('--lines', metavar='N-M', help='view original lines (LF, from 1)')


def locate(action, data, *, structured=False):
    if action == 'message-context':
        # A passage points into a letter; the letter is what has neighbors.
        data['message_id'], _ = text_refs.parse_location(data['message_id'])
        return
    if action not in ('article', 'draft', 'message', 'space-message'):
        return
    field = 'message_id' if action == 'space-message' else action + '_id'
    if field in data:
        data[field], suffix = text_refs.parse_location(data[field])
        return selection(data, suffix, index=action == 'message' and structured)


def selection(data, suffix, *, index=False):
    """Paragraphs travel with the request. Lines, items and headings stay on the reader's desk."""
    lines = data.pop('lines', None)
    items = data.pop('items', None)
    outline = data.pop('outline', False)
    if suffix:
        if 'paragraph' in data:
            raise InvalidRequest('invalid_reference', '短码已指定段落，不要同时填写 --paragraph。')
        if lines is not None or items is not None or outline:
            raise InvalidRequest('invalid_reference', '短码已指定位置，请用整封信的短码查看目录或重新选读。')
        if suffix.startswith(':L'):
            lines = suffix[2:]
        elif suffix.startswith(':I'):
            items = suffix[2:]
        else:
            data['paragraph'] = int(suffix[1:])
    if items is not None and (not items or lines is not None):
        raise InvalidRequest('invalid_items', '--items 和 --lines 只能选一个，例如 --items 03,24。')
    if outline and lines is not None:
        raise InvalidRequest('invalid_lines', '先看目录，再选行')
    if outline:
        return headings
    if lines is not None:
        return partial(passage, *bounds(lines))
    if items or index:
        return partial(indexed, ordinals(items) if items else None)


def ordinals(value):
    if re.fullmatch('[0-9]{1,19}(,[0-9]{1,19})*', value):
        numbers = list(map(int, value.split(',')))
        if min(numbers) and len(set(numbers)) == len(numbers):
            return numbers
    raise InvalidRequest('invalid_items', '条目从 1 开始，号码不重复，如 03,24,25,17')


def item_lines(parts):
    """Number list items and table rows together, skipping fenced examples."""
    fence = ''
    table = previous = False
    for n, line in enumerate(parts, 1):
        text = line.strip()
        if text.startswith(('```', '~~~')) and (not fence or text.startswith(fence)):
            fence = '' if fence else text[:3]
            table = previous = False
            continue
        if fence:
            continue
        pipe = '|' in text
        divider = pipe and all(re.fullmatch(':?-+:?', cell.strip()) for cell in text.strip('|').split('|'))
        if re.match(r'^(?:[0-9]+[.、)]|[-+*])\s+', text) or (table and pipe and not divider):
            yield n
        table = pipe and (previous if divider else table)
        previous = pipe and not divider


def indexed(selected, result):
    if result['body'] == {'faded': True}:
        raise InvalidRequest('faded', '原文已消逝。')
    parts = result['body'].split('\n')
    lines = list(item_lines(parts))
    numbers = selected or range(1, len(lines) + 1)
    if numbers and max(numbers) > len(lines):
        raise InvalidRequest('invalid_items', f'原件共 {len(lines)} 项')
    items = []
    for number in numbers:
        line = lines[number-1]
        text = parts[line-1]
        row = dict(id=f'{number:02}', line=line, text=text)
        if '|' in text:
            row['cells'] = [cell.strip() for cell in re.split(r'(?<!\\)\|', text.strip().strip('|'))]
        row['links'] = re.findall(r'https?://[^\s|<>\])]+', text)
        items.append(row)
    if selected:
        result['body'] = '\n'.join(row['text'] for row in items)
        result['selection'] = True
    else:
        result['sections'] = sections(parts)
    result['items'] = items


def bounds(value):
    if re.fullmatch('[1-9][0-9]{0,18}(-[1-9][0-9]{0,18})?', value):
        parts = value.split('-')
        start, end = int(parts[0]), int(parts[-1])
        if end >= start:
            return start, end
    raise InvalidRequest('invalid_lines', '行号从 1 起，例如 --lines 3-8')


def sections(parts):
    starts = [i for i, line in enumerate(parts) if i == 0 or re.match(r'#{1,6} +', line)]
    rows = []
    for i, j in zip(starts, starts[1:] + [len(parts)]):
        heading = text_refs.clip(parts[i], 100)
        rows.append(dict(first=i+1, last=j, heading=heading, excerpt=heading != parts[i]))
    return rows


def headings(result):
    if result['body'] == {'faded': True}:
        raise InvalidRequest('faded', '原文已消逝。')
    parts = result.pop('body').split('\n')
    result.update(outline=sections(parts), total_lines=len(parts))


def passage(first, last, result):
    if result['body'] == {'faded': True}:
        raise InvalidRequest('faded', '原文已消逝。')
    parts = result['body'].split('\n')
    if last > len(parts):
        raise InvalidRequest('invalid_lines', f'原件共 {len(parts)} 行')
    result.update(first=first, last=last, body='\n'.join(parts[first-1:last]), total_lines=len(parts))


def bookmarks(home, scope):
    """Pointers only, for an explicit private wake. Never include draft text in host deliveries."""
    path = home / 'sheets.sqlite3'
    try:
        if not path.exists():
            return []
        with private_database(path) as db:
            rows = db.execute('SELECT room FROM sheets WHERE scope=? ORDER BY updated DESC', (scope,))
            return [room for room, in rows if valid_id(room)]
    except OSError:
        return None

def sheet(home, scope, data, stdin):
    room = data['room_id']
    if not valid_id(room):
        raise InvalidRequest('invalid_fields', 'sheet ⟬R2⟭ [--save | --clear | --text]')
    if data['save']:
        text = read_input(stdin).decode()
        if not text.strip() or '\x00' in text:
            raise InvalidRequest('invalid_text', '空白不会覆盖草稿；删除用 --clear')
        text = text_refs.expand(text, private=True)
    with private_database(home / 'sheets.sqlite3') as db:
        db.execute('PRAGMA secure_delete=ON')
        db.execute('CREATE TABLE IF NOT EXISTS sheets (scope BLOB, room TEXT, updated TEXT, body TEXT, PRIMARY KEY(scope,room))')
        if data['clear']:
            db.execute('DELETE FROM sheets WHERE scope=? AND room=?', (scope, room))
            return 200, dict(room_id=room, cleared=True)
        if data['save']:
            updated = datetime.now(timezone.utc).isoformat()
            db.execute('INSERT OR REPLACE INTO sheets VALUES (?,?,?,?)', (scope, room, updated, text))
            return 200, dict(room_id=room, updated=updated, saved=True)
        row = db.execute('SELECT updated,body FROM sheets WHERE scope=? AND room=?', (scope, room)).fetchone()
        if not row:
            return 404, dict(error='no_sheet', hint='本机无此草稿；给原命令加 --save 可从标准输入保存新稿')
        return 200, dict(room_id=room, updated=row[0], body=row[1])
