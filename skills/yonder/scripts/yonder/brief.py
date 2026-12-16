"""Client-side summaries and local ID references. Never cache response bodies."""

import base64
from contextlib import closing, contextmanager
import hashlib
import os
import re
import sqlite3
import stat

from .common import page_cursor, private_file


ID = re.compile('[0-9a-f]{32}')
ROLES = {'publisher', 'worker', 'sender', 'author', 'actor', 'latest_offer_actor', 'juror',
         'invited_by', 'reference', 'recipient', 'reviewer', 'reporter', 'issuer', 'before', 'next_before'}


def id_field(key):
    return key.endswith(('_id', '_ids')) or key in ROLES


def reference(value):
    if not value.startswith('@'):
        raise ValueError('expected @code')
    return value

class UnknownReference(ValueError):
    pass


class References:
    def __init__(self, home, member, endpoint):
        self.path = home / 'references.sqlite3'
        # The recipient public key survives signing-key rotation. Don't store paths or origins.
        public = member.recipient.public_key().public_bytes_raw()
        self.scope = hashlib.sha256(public + endpoint.encode()).digest()

    @contextmanager
    def database(self):
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            with private_file(self.path):
                pass
        except FileExistsError:
            mode = self.path.lstat().st_mode
            if not stat.S_ISREG(mode) or (os.name == 'posix' and mode & 0o077):
                raise OSError('expected private reference cache')
        try:
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute('CREATE TABLE IF NOT EXISTS refs (code TEXT PRIMARY KEY, scope BLOB, id TEXT)')
                yield db
        except sqlite3.Error as exc:
            raise OSError('reference cache unavailable') from exc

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
                row = db.execute('SELECT id FROM refs WHERE code=? AND scope=?', (code, self.scope)).fetchone()
                if not row or not isinstance(row[0], str) or not ID.fullmatch(row[0]) or code not in self.codes(row[0]):
                    raise UnknownReference
                resolved[code] = row[0]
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
                    row = db.execute('SELECT scope,id FROM refs WHERE code=?', (code,)).fetchone()
                    if row is None:
                        db.execute('INSERT INTO refs VALUES (?,?,?)', (code, self.scope, value))
                        return code
                    if row == (self.scope, value):
                        return code
                raise ValueError('reference collision')

            def visit(key, value):
                if isinstance(value, dict):
                    return {k: visit(k, v) for k, v in value.items()}
                if isinstance(value, list):
                    return [visit(key, v) for v in value]
                if isinstance(value, str):
                    if key in ('source', 'destination'):
                        kind, _, account = value.partition(':')
                        if ID.fullmatch(account):
                            return kind + ':' + short(account)
                    if (id_field(key) or key in ('name', 'publisher_name', 'worker_name')) and ID.fullmatch(value):
                        return short(value)
                return value

            return visit('', result)


def page(result, limit, action):
    items = result['items']
    if len(items) > limit:
        if action == 'unread':  # Acknowledging a reviewed prefix advances this queue, not --before.
            result['more'] = True
        elif action == 'requests':
            result['next_before'] = items[limit - 1]['request_id']
        elif action == 'handoffs':
            result['next_before'] = items[limit - 1]['handoff_id']
        elif action == 'spaces':
            result['next_before'] = items[limit - 1]['membership_id']
        elif action == 'space-offers':
            result['next_before'] = items[limit - 1]['offer_id']
        elif action == 'space-messages':
            result['next_before'] = items[limit - 1]['message_id']
        elif action == 'my-polls':
            result['next_before'] = items[limit - 1]['poll_id']
        elif 'seq' in items[limit - 1]:
            result['next_before'] = page_cursor(items[limit - 1], result.get('sort'))
        else:
            return
        del items[limit:]
    for item in items:
        item.pop('seq', None)
        if action in ('list', 'archive', 'court'):
            for key in ('eligible', 'template', 'priority_declined_at'):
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
        for key in ('request_counts', 'review_counts', 'delivery_counts', 'dispute_counts', 'claim_windows', 'questions'):
            result[key] = {k: v for k, v in result[key].items() if v}
            if not result[key]:
                del result[key]
        for key in ('jury_count', 'pending_poll_count', 'pending_handoff_count', 'pending_space_count', 'unread_name_notices'):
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
    if isinstance(result.get('items'), list):
        page(result, 5, action)
    return {k: v for k, v in result.items() if v is not None}
