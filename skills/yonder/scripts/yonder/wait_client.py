"""Resumable CLI notifications. Keep session credentials out of local cursors and output."""
from contextlib import closing, suppress
import json
from math import ceil
import re
from time import monotonic, sleep

from . import client_rpc
from .brief import private_database
from .common import encode, valid_id
from .transport import TransportError, encrypted_request, request

CACHE_ERROR = {'error': 'wait_cache_unavailable', 'hint': 'check private wait.sqlite3; recheck originals before --reset'}
LOST = 409, {'error': 'cursor_lost', 'hint': 'recheck originals and identity before wait --reset'}


def command(commands):
    parser = commands.add_parser('wait', help='wait for changes; read incoming room messages after output')
    parser.add_argument('--events-only', action='store_true', help='only notify; do not retrieve or mark room mail')
    parser.add_argument('--public', action='store_true', help='public chat')
    parser.add_argument('--presence', action='store_true', help='also watch temporary DM availability and invitations')
    parser.add_argument('--reply-to', dest='reply_to_id', help='wait for replies to my message in one room')
    for source in ('room', 'space', 'task'):
        parser.add_argument('--' + source, action='append', default=[], dest=source + '_ids',
                            metavar=source.upper() + '_ID', help='repeatable')
    parser.add_argument('--timeout', type=int, default=30, help='total seconds (0..3600; 0 checks once; default 30)')
    parser.add_argument('--reset', action='store_true', help='discard selected positions and start at current state')


def observed_key(home, scope, room, key=None):
    """Only a version from a displayed context, never an implicit refresh before end."""
    with private_database(home / 'wait.sqlite3') as db:
        db.execute('''CREATE TABLE IF NOT EXISTS observed (
                      scope BLOB, room TEXT, version TEXT, PRIMARY KEY(scope,room))''')
        if key is not None:
            db.execute('INSERT OR REPLACE INTO observed VALUES (?,?,?)', (scope, room, key))
        else:
            row = db.execute('SELECT version FROM observed WHERE scope=? AND room=?', (scope, room)).fetchone()
            if row and isinstance(row[0], str) and re.fullmatch('[0-9a-f]{32}', row[0]):
                return row[0]


class WaitSession:
    """One process, one fixed endpoint and signer. Never expose a generic bearer send API."""

    def __init__(self, member, port, origin=None, public=None):
        self._member, self._port, self._origin, self._public = member, port, origin, public
        self._https = origin is not None and origin.scheme == 'https' and public is None
        self._token = None
        self._expires = 0

    def close(self):
        token, self._token = self._token, None
        if token:
            with suppress(ValueError, OSError, RecursionError):
                request(self._port, self._member, 'end-session', {}, '', self._origin, bearer=token, timeout=2)

    def _exchange(self, data, timeout):
        if self._public is not None:
            return encrypted_request(self._origin, self._public, self._member, 'wait', data, '', timeout=timeout)
        if self._https and not self._token:
            data = dict(data, read_session=True)
        return request(self._port, self._member, 'wait', data, '', self._origin, bearer=self._token, timeout=timeout)

    def read(self, query, deadline):
        """Retry one disconnect and one rejected bearer, never a revoked credential."""
        reconnected = resigned = False
        while True:
            now = monotonic()
            remaining = max(0, deadline - now)
            seconds = 0 if 'baseline' in query else min(10, ceil(remaining))
            timeout = seconds + 5  # I/O allowance for the initial poll, including --timeout 0.
            if (reconnected or resigned) and remaining:
                seconds = min(seconds, int(remaining))
                timeout = min(timeout, remaining)
            if self._token and now >= self._expires:
                self._token = None
            used_token = self._token is not None
            try:
                status, result = self._exchange(dict(query, timeout_seconds=seconds), timeout)
            except TransportError as err:
                if reconnected or resigned or not err.transient or monotonic() + 0.25 >= deadline:
                    raise
                reconnected = True
                sleep(0.25)
                if monotonic() >= deadline:
                    raise
                continue
            if not isinstance(result, dict):
                raise ValueError('invalid wait response')
            token, ttl = result.pop('access_token', None), result.pop('expires_in', None)
            if status == 401 and result.get('error') == 'invalid_token' and used_token and not resigned:
                self._token = None
                if remaining and monotonic() >= deadline:
                    return status, result
                resigned = True
                continue
            if (self._https and not used_token and status == 200 and type(ttl) is int and ttl > 0
                    and isinstance(token, str) and re.fullmatch('[A-Za-z0-9_-]{43}', token)):
                self._token, self._expires = token, monotonic() + min(900, ttl)
            return client_rpc.complete((self._port, self._origin, self._public, self._member), 'wait', status, result)

    def poll(self, query, deadline):
        while True:
            status, result = self.read(query, deadline)
            if status != 200 or result.get('status') != 'timeout' or monotonic() >= deadline:
                return status, result


class Positions:
    """Short local transactions only. Never overwrite a concurrent advance or reset."""

    def __init__(self, home, scope, sources):
        self.path, self.scope = home / 'wait.sqlite3', scope
        self.previous = {}
        with private_database(self.path) as db:
            db.execute('''CREATE TABLE IF NOT EXISTS cursors (
                          scope BLOB, source TEXT, position BLOB, PRIMARY KEY(scope, source))''')
            for source in sources:
                row = db.execute('SELECT position FROM cursors WHERE scope=? AND source=?', (scope, source)).fetchone()
                self.previous[source] = row[0] if row else None

    def save(self, updates):
        with private_database(self.path) as db:
            db.execute('BEGIN IMMEDIATE')
            for source, value in updates.items():
                key = self.scope, source
                row = db.execute('SELECT position FROM cursors WHERE scope=? AND source=?', key).fetchone()
                if (row[0] if row else None) != self.previous[source]:
                    raise OSError('concurrent wait')
                self.previous[source] = encode(value)
                db.execute('INSERT OR REPLACE INTO cursors VALUES (?,?,?)', (*key, self.previous[source]))


def identity(result):
    ids = [result[k] for k in ('node_id', 'guild_id', 'member_id')]
    if not all(map(valid_id, ids)):
        raise ValueError('invalid wait identity')
    return ids


def position(source, item):
    if source == 'discussion':
        return dict(after=item['post_id'] if item['post_id'] is not None else 'start')
    if 'task_id' in source:
        return dict(version=item['version'], state=item['state'])
    value = dict(after=item['message_id'] if item['message_id'] is not None else 'start')
    if 'space_id' in source:
        value['joined_version'] = item['joined_version']
    return value


def live_events(events, previous):
    """Compare visible observations only. No inference about unobserved activity."""
    labels = []
    for event in events:
        if event['kind'] == 'dm':
            labels.append('incoming')
            continue
        before = len(labels)
        old = previous.get('meeting', {})
        meeting = event.get('meeting', {})
        if meeting and (meeting.get('invitation'), meeting['state']) != (old.get('invitation'), old.get('state')):
            state = meeting['state']
            if state == 'pending':
                state = 'invited' if meeting['incoming'] else 'inviting'
            labels.append(state)
        elif meeting.get('state') == 'accepted' and meeting['expires_at'] > old.get('expires_at', meeting['expires_at']):
            labels.append('renewed')
        if offer := meeting.get('renewal'):
            labels.append('renewal_requested' if offer['incoming'] else 'renewal_pending')
        if not meeting and old.get('state') in ('pending', 'accepted'):
            if old['expires_at'] <= event['as_of']:
                labels.append('invitation_expired' if old['state'] == 'pending' else 'session_expired')
            else:
                labels.append('meeting_unavailable')
        if previous.get('peer_visible_until') and not event.get('peer_visible_until'):
            labels.append('peer_stopped_showing')
        if event.get('expiring'):
            labels.append('expiring')
        if len(labels) == before:
            labels.append('presence_changed')
    return labels or ['timeout']


def resume(session, cache, sources, reset, deadline, after_output, *, latest_incoming=False,
           presence=False, reply_to=None, context=False, read_rooms=False, delivery=None):
    saved = {} if reset else {k: json.loads(v) for k, v in cache.previous.items() if v is not None}
    missing = {k: v for k, v in sources.items() if k not in saved}
    if missing:
        status, result = session.read({'baseline': list(missing.values())}, deadline)
        if status != 200:
            return status, result
        owner = identity(result)
        if any(entry['owner'] != owner for entry in saved.values()):
            return LOST
        fresh = {k: dict(owner=owner, cursor=position(source, item), fresh=True)
                 for (k, source), item in zip(missing.items(), result['positions'], strict=True)}
        if not reset and (presence or reply_to):
            for k, source in missing.items():
                if 'room_id' in source:
                    fresh[k]['cursor']['after'] = 'start'
        # Durable BEFORE parking. A killed process must not establish a later baseline on restart.
        cache.save(fresh)
        saved.update(fresh)

    query = {'latest_incoming': True} if latest_incoming else {}
    if delivery is not None:
        query.update(delivery, delivery=True)
    if context:
        query['context'] = True
    for k, source in sources.items():
        cursor = saved[k]['cursor']
        if source in ('public', 'discussion'):
            query[source + '_after'] = cursor['after']
        else:
            watch = source | cursor
            if 'room_id' in source:  # Host listeners also skip messages already marked read.
                watch['incoming'] = True
                if read_rooms:
                    # The server read mark, not the latest notification, is the
                    # cursor. A burst can exceed a page and output can fail.
                    watch['after'] = 'start'
                if presence:
                    watch['signal'] = saved[k].get('signal', 'none')
                if reply_to:
                    watch['reply_to_id'] = reply_to
            query.setdefault('sources', []).append(watch)
    status, result = session.poll(query, deadline)
    if status != 200:
        return status, result
    owner = identity(result)
    if any(entry['owner'] != owner for entry in saved.values()):
        return LOST
    events = result['events']
    if not isinstance(events, list) or result['status'] != ('changed' if events else 'timeout'):
        raise ValueError('invalid notification')
    if context:
        entry, = saved.values()
        result['live_events'] = live_events(events, entry.get('visible', {}))
    initialized = [k for k in sources if saved[k].get('fresh')]
    if initialized:
        result['initialized'] = [sources[k] for k in initialized]
        if not read_rooms or any('room_id' not in sources[k] for k in initialized):
            result['hint'] = 'new baseline; recheck earlier changes outside the unread queue'
    updates = {k: dict(owner=owner, cursor=saved[k]['cursor']) for k in initialized}
    for event in events:
        kind = event['kind']
        if read_rooms and kind in ('dm', 'group'):
            continue
        if kind in ('public', 'discussion'):
            key = kind
        else:
            field = {'presence': 'room_id', 'dm': 'room_id', 'group': 'room_id', 'space': 'space_id', 'task': 'task_id'}[kind]
            key = field + ':' + event[field]
        entry = updates.setdefault(key, dict(saved[key]))
        entry.pop('fresh', None)
        if kind == 'presence':
            entry['signal'] = event['signal']
            visible = entry['visible'] = {}
            if meeting := event.get('meeting'):
                visible['meeting'] = {k: meeting[k] for k in ('invitation', 'state', 'expires_at') if k in meeting}
            if event.get('peer_visible_until'):
                visible['peer_visible_until'] = True
        else:
            entry['cursor'] = position(sources[key], saved[key]['cursor'] | event)
    if updates:
        if after_output is None:
            cache.save(updates)
        else:
            after_output.append(lambda: cache.save(updates))
    return status, result


def reads_rooms(data):
    return bool(data.get('room_ids')) and not any(data.get(k) for k in (
        'events_only', 'presence', 'reply_to_id', 'context', 'reset'))


def wait(session, home, scope, data, after_output=None):
    presence, reply_to = data.get('presence'), data.get('reply_to_id')
    if (presence and not data['room_ids']) or (reply_to is not None and (
            len(data['room_ids']) != 1 or not valid_id(reply_to))):
        return 400, {'error': 'invalid_fields', 'hint': 'choose a DM; --reply-to requires one room'}
    if reply_to:
        scope += b':reply:' + reply_to.encode()
    sources = {'public': 'public'} if data['public'] else {}
    for field in ('room_id', 'space_id', 'task_id'):
        for ref in data[field + 's']:
            key = field + ':' + ref
            if key in sources or not valid_id(ref):
                return 400, {'error': 'invalid_fields', 'hint': 'use distinct source IDs'}
            sources[key] = {field: ref}
    if not sources or not 0 <= data['timeout'] <= 3600:
        return 400, {'error': 'invalid_fields', 'hint': 'choose sources and --timeout 0..3600'}
    deadline = monotonic() + data['timeout']
    with closing(session):
        try:
            cache = Positions(home, scope, sources)
            return resume(session, cache, sources, data['reset'], deadline, after_output,
                          presence=presence, reply_to=reply_to, context=data.get('context'), read_rooms=reads_rooms(data))
        except TransportError:
            raise
        except OSError:
            return 1, CACHE_ERROR
        except (KeyError, TypeError, IndexError, RecursionError, json.JSONDecodeError):
            return LOST
