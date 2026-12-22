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
from .common import ID, ID_CURSORS, ID_ROLES, encode, hex_id, iso_time, valid_id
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
    'E': 'event', 'K': 'memory', 'F': 'draft', 'X': '',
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


def saved_notes(home, scope):
    """Return the resident's own notebook, including finished entries, without creating one."""
    path = home / 'progress.sqlite3'
    notes = []
    if path.exists():
        with private_database(path) as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='goals'").fetchone():
                rows = db.execute('''SELECT room,message,note,done,updated FROM goals
                                     WHERE scope=? ORDER BY updated,room,message''', (scope,))
                notes = [dict(room_id=r, message_id=m, updated_at=iso_time(t * 1000), done=bool(done),
                              **json.loads(body)) for r, m, body, done, t in rows]
    return dict(local_only=True, notes=notes)
