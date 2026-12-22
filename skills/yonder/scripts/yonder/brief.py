"""Client-side summaries and local ID references. Never cache response bodies."""

import base64
from contextlib import closing, contextmanager
import hashlib
import os
import sqlite3
import stat

from .cli_output import summary
from .common import ID, ID_ROLES, hex_id
from .secret_files import private_file


ROLES = ID_ROLES | {'before', 'next_before'}


def id_field(key):
    return key.endswith(('_id', '_ids')) or key in ROLES


def reference(value):
    if not value.startswith('@'):
        raise ValueError('expected @code')
    return value


def reference_codes(data):
    return {v for k, arg in data.items() if id_field(k)
            for v in (arg if isinstance(arg, list) else [arg]) if isinstance(v, str) and v.startswith('@')}


def expand_ids(data, resolved):
    def expand(value):
        if isinstance(value, str) and value.startswith('@'):
            if value not in resolved:
                raise UnknownReference
            return resolved[value]
        return value

    result = data.copy()
    for key, arg in data.items():
        if id_field(key):
            result[key] = [expand(v) for v in arg] if isinstance(arg, list) else expand(arg)
    return result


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

    @contextmanager
    def database(self):
        with private_database(self.path) as db:
            db.execute('CREATE TABLE IF NOT EXISTS refs_v2 (code TEXT PRIMARY KEY, scope BLOB, id INTEGER)')
            yield db

    def codes(self, value):
        # Try the shortest shell-safe hash prefix first. Never lengthen an issued code.
        bits = hashlib.sha256(self.scope + value.encode()).digest()
        text = base64.urlsafe_b64encode(bits).decode().rstrip('=')
        for size in range(1, len(text) + 1):
            yield '@' + text[:size]

    def expand(self, data):
        # Only parsed ID arguments, never a retry key, pathname, keyword, title or stdin.
        refs = reference_codes(data)
        if not refs:
            return
        with self.database() as db:
            resolved = {}
            for code in refs:
                row = db.execute('SELECT id FROM refs_v2 WHERE code=? AND scope=?', (code, self.scope)).fetchone()
                if not row or type(row[0]) is not int or row[0] <= 0 or code not in self.codes(hex_id(row[0])):
                    raise UnknownReference
                resolved[code] = hex_id(row[0])
        data.update(expand_ids(data, resolved))

    def render(self, action, result):
        result = summary(action, result)
        try:
            return self.shorten(result)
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

    def shorten(self, result):
        with self.database() as db:
            db.execute('BEGIN IMMEDIATE')

            def short(value):
                for code in self.codes(value):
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
                        return short(value)
                return value

            return visit('', result)


def resident_progress(home, scope, action, data, reply, compact, after_output):
    """Local hints about the oldest pending message; never infer action from model exit."""
    if not os.getenv('YONDER_SESSION') or action not in ('wake', 'unread', 'message', 'send', 'read-chat'):
        return
    status, result = reply
    path = home / 'progress.sqlite3'
    if action == 'wake':
        if status == 200 and path.exists():
            with private_database(path) as db:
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
            for item in result['items'][:5 if compact else None]:
                if not compact or len(item['body']) <= 160:
                    updates[item['message_id']] = 'displayed'
    updates = {mid: state for mid, state in updates.items() if ID.fullmatch(mid)}
    if not updates:
        return

    def save():
        try:
            with private_database(path) as db:
                db.execute('''CREATE TABLE IF NOT EXISTS progress (
                    scope BLOB, message TEXT, state TEXT, updated INTEGER, PRIMARY KEY(scope,message))''')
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
