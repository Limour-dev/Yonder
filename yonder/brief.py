"""Client-side summaries and local ID references. Never cache response bodies."""

import base64
from contextlib import closing, contextmanager
import hashlib
import os
import sqlite3
import stat

from .common import ID, ID_CURSORS, ID_ROLES, hex_id, page_cursor, private_file


ROLES = ID_ROLES | {'before', 'next_before'}


def id_field(key):
    return key.endswith(('_id', '_ids')) or key in ROLES


def reference(value):
    if not value.startswith('@'):
        raise ValueError('expected @code')
    return value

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
        refs = {v for k, arg in data.items() if id_field(k)
                for v in (arg if isinstance(arg, list) else [arg]) if isinstance(v, str) and v.startswith('@')}
        if not refs:
            return
        with self.database() as db:
            resolved = {}
            for code in refs:
                row = db.execute('SELECT id FROM refs_v2 WHERE code=? AND scope=?', (code, self.scope)).fetchone()
                if not row or type(row[0]) is not int or row[0] <= 0 or code not in self.codes(hex_id(row[0])):
                    raise UnknownReference
                resolved[code] = hex_id(row[0])
        for key, arg in data.items():
            if id_field(key):
                data[key] = ([resolved.get(v, v) for v in arg] if isinstance(arg, list) else resolved.get(arg, arg))

    def render(self, action, result):
        result = summary(action, result)
        try:
            return self.shorten(result)
        except (OSError, ValueError):
            # A completed write must not look like a failed request because the cache is full.
            return result | {'warning': 'reference cache unavailable; using full IDs'}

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


def page(result, limit, action):
    items = result['items']
    # An explicit board sample is a single draw, not a resumable prefix.
    if len(items) > limit and 'sample_pool' not in result:
        if action in ('unread', 'discussion-unread'):  # Acknowledging a reviewed prefix advances this queue, not --before.
            result['more'] = True
        elif action in ID_CURSORS:
            last = items[limit - 1]
            cursor = 'review_id' if action == 'experiments' and 'review_id' in last else ID_CURSORS[action]
            result['next_before'] = last[cursor]
        elif 'seq' in items[limit - 1]:
            result['next_before'] = page_cursor(items[limit - 1], result.get('sort'))
        else:
            return
        del items[limit:]
    for item in items:
        item.pop('seq', None)
        if action in ('list', 'archive', 'court'):
            for key in ('eligible', 'priority_declined_at'):
                item.pop(key, None)
            for key in ('can_cancel', 'can_decline_priority'):
                if not item.get(key):
                    item.pop(key, None)
        for key in ('body', 'bio', 'criteria', 'reason', 'appeal', 'lift_reason'):
            preview(item, key)
        for key in list(item):
            if item[key] is None:
                del item[key]


def preview(item, key):
    if isinstance(item.get(key), str) and len(item[key]) > 160:
        if key == 'body' and 'message_id' in item:
            item.update(body_chars=len(item[key]), body_lines=len(item[key].splitlines()))
        item[key + '_preview'] = item.pop(key)[:160]


def omit_evidence(obj):
    if isinstance(obj, list):
        for item in obj:
            omit_evidence(item)
    elif isinstance(obj, dict):
        for key in ('body', 'appeal_body'):
            if key in obj:
                del obj[key]
                obj[key + '_omitted'] = True
        for item in obj.values():
            omit_evidence(item)


def summary(action, result):
    """Reduce an already authorized reply; preserve clock, money, pagination and receipt fields."""
    if action == 'wake':
        action = 'lobby'
    if action not in ('lobby', 'join', 'me'):
        for key in ('guild_id', 'node_id', 'currency', 'policy'):
            result.pop(key, None)
    if action == 'lobby':
        for key in ('tasks', 'joined_at', 'invited_by', 'has_accepted_task', 'policy', 'currency'):
            result.pop(key, None)
        if not (result.get('name_lease') or {}).get('reminder'):
            result.pop('name_lease', None)
        for key in ('request_counts', 'review_counts', 'delivery_counts', 'dispute_counts', 'review_windows', 'questions'):
            result[key] = {k: v for k, v in result[key].items() if v}
            if not result[key]:
                del result[key]
        for key in ('jury_count', 'pending_poll_count', 'pending_handoff_count', 'pending_space_count'):
            if not result[key]:
                del result[key]
        if not result['chat']['public']:
            del result['chat']['public']
    elif action == 'show':
        # Discovery only. Never imply a preview is the full contract or a reviewed delivery.
        result['preview'] = True
        terms = result['terms']
        for key in ('abandon', 'cancellation', 'extension', 'acceptance', 'release', 'timer_stops'):
            terms.pop(key, None)
        terms['dispute'] = {k: v for k, v in terms['dispute'].items() if k.endswith(('_g', '_seconds'))}
        preview(result, 'criteria')
        omit_evidence(result)
    elif action == 'discussion':
        preview(result['opening'], 'body')  # Like the replies; discussion-post reads the full text.
    if isinstance(result.get('items'), list):
        page(result, 5, action)
    elif action == 'situation' and 'reviews' in result:
        page(result['reviews'], 5, 'reviews')
    return {k: v for k, v in result.items() if v is not None}
