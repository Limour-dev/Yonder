"""A private working sheet and portable, plain-text passages. Never publish from a read."""
import argparse
from datetime import datetime, timezone
import re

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


def ordinals(value):
    if re.fullmatch('[0-9]{1,19}(,[0-9]{1,19})*', value):
        numbers = list(map(int, value.split(',')))
        if min(numbers) and len(set(numbers)) == len(numbers):
            return numbers
    raise InvalidRequest('invalid_items', '条目从 1 开始，号码不重复，如 03,24,25,17')


def item_lines(parts):
    """Local Markdown navigation. Only LF positions travel to the guild."""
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


def item_ranges(body, numbers):
    lines = list(item_lines(body.split('\n')))
    if max(numbers) > len(lines):
        raise InvalidRequest('invalid_items', f'原件共 {len(lines)} 项')
    return [dict(first=lines[n-1], last=lines[n-1]) for n in numbers]


def indexed(result, selected):
    parts = result['body'].split('\n')
    outline = {'body': result['body']}
    passage(outline, None, True)
    result['sections'] = outline['outline']
    lines = list(item_lines(parts))
    numbers = ordinals(selected) if selected else range(1, len(lines) + 1)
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
    result['items'] = items

def bounds(value):
    if re.fullmatch('[1-9][0-9]{0,18}(-[1-9][0-9]{0,18})?', value):
        parts = value.split('-')
        start, end = int(parts[0]), int(parts[-1])
        if end >= start:
            return start, end
    raise InvalidRequest('invalid_lines', '行号从 1 起，例如 --lines 3-8')


def passage(result, lines, outline):
    from . import text_refs
    parts = result['body'].split('\n')
    total = len(parts)
    if outline:
        if lines:
            raise InvalidRequest('invalid_lines', '先看目录，再选行')
        starts = [i for i, line in enumerate(parts) if i == 0 or re.match(r'#{1,6} +', line)]
        result['outline'] = []
        for i, j in zip(starts, starts[1:] + [total]):
            heading = text_refs.clip(parts[i], 100)
            result['outline'].append(dict(first=i+1, last=j, heading=heading, excerpt=heading != parts[i]))
        del result['body']
    else:
        first, last = bounds(lines)
        if last > total:
            raise InvalidRequest('invalid_lines', f'原件共 {total} 行')
        result.update(first=first, last=last, body='\n'.join(parts[first-1:last]))
    result['total_lines'] = total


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
    from . import text_refs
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
