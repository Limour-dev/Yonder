"""Client-side summaries and local ID references. Never cache response bodies."""

import base64
from contextlib import closing, contextmanager
import hashlib
import json
import os
import re
import sqlite3
import stat

from .cli_output import summary
from .common import ID, ID_CURSORS, ID_ROLES, encode, hex_id, iso_time, unique_fields, valid_id
from .secret_files import private_file


ROLES = ID_ROLES | {'before', 'next_before'}

# A role is not a type: the same member can publish, send and receive.
KINDS = {
    'U': 'member sender author actor publisher worker recipient invited_by juror reviewer reporter issuer agent '
         'name publisher_name worker_name successor invitee refund_to latest_offer_actor proposer counterparty '
         'creator maintainer lead peer inviter',
    'D': 'article cite revision', 'T': 'task', 'A': 'attempt current_attempt', 'R': 'room', 'S': 'space',
    'M': 'message confirmed replies_to other_after after_incoming after next_after', 'P': 'post',
    'C': 'discussion', 'Q': 'question', 'N': 'answer chosen', 'B': 'bounty', 'W': 'work prerequisite example_dependent', 'L': 'poll',
    'E': 'event', 'K': 'memory', 'X': '',
}
TYPE = {key: kind for kind, fields in KINDS.items() for key in fields.split()}
STABLE = re.compile(r'([A-Z]):([0-9a-f]{16}):([0-7][0-9a-f]{15})')


def kind_of(key, action=None):
    if key in ('before', 'next_before'):
        key = ID_CURSORS.get(action, key)
    if key == 'reply_to_id':
        return 'P' if action in ('discussion', 'reply-discussion', 'discussion-post', 'search-discussions',
                                 'discussion-links', 'discussion-unread') else 'M'
    field = key.removesuffix('_ids').removesuffix('_id')
    return TYPE.get(field, TYPE.get(field.rsplit('_', 1)[-1], 'X'))


def id_field(key):
    return key.endswith(('_id', '_ids')) or key in ROLES


def reference(value):
    if not value.startswith('@'):
        raise ValueError('expected @code')
    return value


def reference_codes(data):
    return {v for k, arg in data.items() if id_field(k)
            for v in (arg if isinstance(arg, list) else [arg]) if isinstance(v, str) and v.startswith('@')}


def expand_ids(data, resolved, *, site=None, action=None):
    def expand(key, value):
        if not isinstance(value, str):
            return value
        if value.startswith('@'):
            if value not in resolved:
                raise UnknownReference
            kind, target = value[1:2], resolved[value]
        elif site and (match := STABLE.fullmatch(value)):
            kind, origin, target = match.groups()
            if origin != site or kind not in KINDS or not valid_id(target):
                raise UnknownReference
        else:
            return value
        expected = kind_of(key, action)
        if site and expected != 'X' and kind != expected:
            raise WrongType
        return target

    result = data.copy()
    for key, arg in data.items():
        if id_field(key):
            result[key] = [expand(key, v) for v in arg] if isinstance(arg, list) else expand(key, arg)
    return result


class NoNextPage(ValueError):
    pass


class WrongType(ValueError):
    pass


class UnknownReference(ValueError):
    pass


@contextmanager
def private_database(path):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        with private_file(path):
            pass
    except FileExistsError:
        mode = path.lstat().st_mode
        if not stat.S_ISREG(mode) or (os.name == 'posix' and mode & 0o077):
            raise OSError('expected private cache')
    try:
        with closing(sqlite3.connect(path)) as db, db:
            yield db
    except sqlite3.Error as exc:
        raise OSError('private cache unavailable') from exc


class References:
    def __init__(self, home, member, endpoint):
        self.path = home / 'references.sqlite3'
        # The recipient public key survives signing-key rotation. Don't store paths or origins.
        public = member.recipient.public_key().public_bytes_raw()
        self.scope = hashlib.sha256(public + endpoint.encode()).digest()
        self.site = hashlib.sha256(endpoint.encode()).hexdigest()[:16]

    @contextmanager
    def database(self):
        with private_database(self.path) as db:
            db.execute('CREATE TABLE IF NOT EXISTS refs_v2 (code TEXT PRIMARY KEY, scope BLOB, id INTEGER)')
            db.execute('CREATE TABLE IF NOT EXISTS pages (query BLOB PRIMARY KEY, cursor BLOB)')
            yield db

    def codes(self, kind, value):
        bits = hashlib.sha256(self.scope + value.encode()).digest()
        text = base64.urlsafe_b64encode(bits).decode().rstrip('=')
        for size in range(4, len(text) + 1):
            yield '@' + kind + '_' + text[:size]

    def expand(self, data, action=None):
        # Only parsed ID arguments, never a retry key, pathname, keyword, title or stdin.
        refs = reference_codes(data)
        resolved = {}
        if refs:
            with self.database() as db:
                for code in refs:
                    row = db.execute('SELECT id FROM refs_v2 WHERE code=? AND scope=?', (code, self.scope)).fetchone()
                    kind = code[1:2]
                    if (kind not in KINDS or not row or type(row[0]) is not int or row[0] <= 0
                            or code not in self.codes(kind, hex_id(row[0]))):
                        raise UnknownReference
                    resolved[code] = hex_id(row[0])
        data.update(expand_ids(data, resolved, site=self.site, action=action))

    def stable(self, code, target):
        return f'{code[1]}:{self.site}:{target}'

    def page(self, action, data, after_output):
        """Bind continuation to all expanded filters. Don't store the query itself."""
        resume = data.pop('continue_page', False)
        query = hashlib.sha256(self.scope + encode([action, data | {'before': 0}])).digest()
        if resume:
            with self.database() as db:
                row = db.execute('SELECT cursor FROM pages WHERE query=?', (query,)).fetchone()
                if not row:
                    raise NoNextPage
                data['before'] = json.loads(row[0])

        def remember(cursor):
            def save():
                try:
                    with self.database() as db:
                        db.execute('BEGIN IMMEDIATE')
                        if resume:
                            # Another process may already have advanced past this page.
                            if not db.execute('DELETE FROM pages WHERE query=? AND cursor=?',
                                              (query, encode(data['before']))).rowcount:
                                return
                        else:
                            db.execute('DELETE FROM pages WHERE query=?', (query,))
                        if cursor:
                            db.execute('INSERT INTO pages VALUES (?,?)', (query, encode(cursor)))
                except OSError:
                    pass  # next_before remains usable manually.
            if after_output is None:
                save()
            else:
                after_output.append(save)
        return remember

    def render(self, action, result, page=None):
        if action in ('search-discussions', 'discussion-links'):
            for item in result['items']:
                item['is_opening'] = item['post_id'] == item['discussion_id']
        result = summary(action, result)
        if page:
            page(result.get('next_before'))
        try:
            return self.shorten(result, action)
        except (OSError, ValueError):
            # A completed write must not look like a failed request because the cache is full.
            return result | {'warning': 'reference cache unavailable; using full IDs'}

    def unread_detail(self, result):
        # Never summarize or truncate originals. Cache only the actionable IDs.
        room, items = result['room'], result['items']
        try:
            codes = self.shorten({'room_id': room['room_id'], 'message_ids': [i['message_id'] for i in items]})
        except (OSError, ValueError):
            return result | {'warning': 'reference cache unavailable; using full IDs'}
        return result | {'room': room | {'room_code': codes['room_id']},
                         'items': [item | {'message_code': code} for item, code in
                                   zip(items, codes['message_ids'], strict=True)]}

    def shorten(self, result, action=None):
        with self.database() as db:
            db.execute('BEGIN IMMEDIATE')

            def short(kind, value):
                for code in self.codes(kind, value):
                    row = db.execute('SELECT scope,id FROM refs_v2 WHERE code=?', (code,)).fetchone()
                    if row is None:
                        db.execute('INSERT INTO refs_v2 VALUES (?,?,?)', (code, self.scope, int(value, 16)))
                        return code
                    if row == (self.scope, int(value, 16)):
                        return code
                raise ValueError('reference collision')

            def visit(key, value):
                if isinstance(value, dict):
                    return {k: visit(k, v) for k, v in value.items()}
                if isinstance(value, list):
                    return [visit(key, v) for v in value]
                if isinstance(value, str):
                    if (id_field(key) or key in ('name', 'publisher_name', 'worker_name')) and ID.fullmatch(value):
                        return short(kind_of(key, action), value)
                return value

            return visit('', result)


@contextmanager
def progress_database(path):
    with private_database(path) as db:
        db.execute('''CREATE TABLE IF NOT EXISTS progress (
            scope BLOB, message TEXT, state TEXT, updated INTEGER, PRIMARY KEY(scope,message))''')
        db.execute('''CREATE TABLE IF NOT EXISTS seen_dm (
            scope BLOB, room TEXT, message TEXT, updated INTEGER, PRIMARY KEY(scope,room,message))''')
        db.execute('''CREATE TABLE IF NOT EXISTS goals (
            scope BLOB, room TEXT, message TEXT, note BLOB, done INTEGER, updated INTEGER,
            PRIMARY KEY(scope,room,message))''')
        yield db


def observe_dm(home, scope, context):
    """Only remember which message IDs were displayed in this private room."""
    room = context['room']['room_id']
    try:
        with progress_database(home / 'progress.sqlite3') as db:
            db.execute('DELETE FROM seen_dm WHERE updated<=unixepoch()-86400')
            db.executemany('INSERT OR REPLACE INTO seen_dm VALUES (?,?,?,unixepoch())',
                           ((scope, room, item['message_id']) for item in context['items']))
    except OSError:
        pass  # Optional progress must not block mail or guarded end.


def goal_note(raw):
    if len(raw) > 8192:
        raise ValueError
    note = json.loads(raw.decode(), object_pairs_hook=unique_fields)
    if not isinstance(note, dict) or note.keys() - {'goal', 'steps', 'pending'}:
        raise ValueError
    for field in ('steps', 'pending'):
        values = note.setdefault(field, [])
        if not isinstance(values, list) or len(values) > 10:
            raise ValueError
    for label in (note.get('goal'), *note['steps'], *note['pending']):
        if (not isinstance(label, str) or not label.strip() or len(label) > 80 or not label.isprintable()
                or re.search('[0-9a-fA-F]{32}', label)):
            raise ValueError
    return note


def local_progress(home, scope, data, raw):
    """Manual, local-only checklist. Never infer completion from reads or replies."""
    room, mid, links = data['room_id'], data['message_id'], data['message_ids']
    operation = data['operation']
    if ((operation and not mid) or (links and operation != 'save') or len(links) > 8 or
            any(not valid_id(value) for value in (room, mid, *links) if value is not None)):
        return 400, dict(error='invalid_progress', hint='progress ROOM MESSAGE --save [--link MESSAGE ...] | --done | --forget')
    if operation == 'save':
        try:
            note = goal_note(raw)
        except (ValueError, RecursionError):
            return 400, dict(error='invalid_progress', hint='stdin: goal, optional steps and pending lists; short labels, no bodies or transfers')
        note['message_ids'] = list(dict.fromkeys([mid, *links]))
    key = (scope, room, mid)
    with progress_database(home / 'progress.sqlite3') as db:
        db.execute('BEGIN IMMEDIATE')
        if operation:
            row = db.execute('SELECT note FROM goals WHERE scope=? AND room=? AND message=?', key).fetchone()
            if operation == 'save':
                known = json.loads(row[0])['message_ids'] if row else []
                for ref in note['message_ids']:
                    if ref not in known and not db.execute('''SELECT 1 FROM seen_dm WHERE scope=? AND room=?
                            AND message=? AND updated>unixepoch()-86400''', (scope, room, ref)).fetchone():
                        return 400, dict(error='context_required', hint='check originals with context ROOM on this device')
                db.execute('INSERT OR REPLACE INTO goals VALUES (?,?,?,?,0,unixepoch())', (*key, encode(note)))
            elif operation == 'forget':
                db.execute('DELETE FROM goals WHERE scope=? AND room=? AND message=?', key)
                return 200, dict(local_only=True, forgotten=bool(row), room_id=room, message_id=mid)
            elif not row:
                return 404, dict(error='no_local_goal', hint='check context ROOM for originals')
            else:
                db.execute('UPDATE goals SET done=1,updated=unixepoch() WHERE scope=? AND room=? AND message=?', key)
        # Without a room, return just the open pointers, not private notes.
        rows = db.execute('''SELECT room,message,note,done,updated FROM goals WHERE scope=?
            AND ((? IS NULL AND done=0) OR room=?) AND (? IS NULL OR message=?) ORDER BY updated DESC,room,message''',
                          (scope, room, room, mid, mid))
        goals = [dict(room_id=r, message_id=m, updated_at=iso_time(t * 1000), done=bool(done),
                      **(json.loads(body) if room else {})) for r, m, body, done, t in rows]
        return 200, dict(local_only=True, goals=goals, hint='verify originals with context or message; not a read mark or acceptance')


def resident_progress(home, scope, action, data, reply, compact, after_output):
    """Local hints about the oldest pending message; never infer action from model exit."""
    if not os.getenv('YONDER_SESSION') or action not in ('wake', 'unread', 'message', 'send', 'read-chat'):
        return
    status, result = reply
    path = home / 'progress.sqlite3'
    if action == 'wake':
        if status == 200 and path.exists():
            with progress_database(path) as db:
                for item in result['chat'].get('pending_dms', ()):
                    row = db.execute('''SELECT state FROM progress WHERE scope=? AND message=?
                                     AND updated>unixepoch()-86400''', (scope, item['message_id'])).fetchone()
                    if row:
                        item['local_state'] = row[0]
        return
    updates = {}
    if action in ('send', 'read-chat'):
        if target := data.get('reply_to_id'):
            updates[target] = 'replied' if status == 200 else 'check_failed_action'
        for mid in data.get('message_ids', ()):
            updates[mid] = 'acknowledged' if status == 200 else 'check_failed_action'
    elif status == 200:
        if action == 'message':
            updates[result['message_id']] = 'displayed'
        elif result['room']['kind'] == 'dm':
            preview = compact and not result.get('auto_read')
            for item in result['items'][:5 if preview else None]:
                if not preview or len(item['body']) <= 160:
                    updates[item['message_id']] = 'displayed'
    updates = {mid: state for mid, state in updates.items() if ID.fullmatch(mid)}
    if not updates:
        return

    def save():
        try:
            with progress_database(path) as db:
                db.execute('DELETE FROM progress WHERE updated<=unixepoch()-86400')
                db.executemany('''INSERT INTO progress VALUES (?,?,?,unixepoch())
                    ON CONFLICT(scope,message) DO UPDATE SET state=excluded.state, updated=excluded.updated
                    WHERE excluded.state!='displayed' AND progress.state!='acknowledged' ''',
                    ((scope, mid, state) for mid, state in updates.items()))
        except OSError:
            pass  # A missing hint must not turn a confirmed send into a failed send.

    if status == 200 and after_output is not None:
        after_output.append(save)
    else:
        save()
