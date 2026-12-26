"""Resumable CLI notifications. Keep session credentials out of local cursors and output."""
from contextlib import closing, contextmanager, suppress
import json
from math import ceil
import os
import re
from time import monotonic, sleep, time

from .api_generated import SESSION_TTL, TOKEN_PATTERN, WAIT_SECONDS
from .brief import private_database
from .common import digest, encode, unique_fields, valid_id
from .transport import TransportError, encrypted_request, request

CACHE_ERROR = {'error': 'wait_cache_unavailable', 'hint': '检查本地私有目录权限和空间；用 inbox 核对未读，不要重置'}
LOST = 409, {'error': 'identity_changed', 'hint': '停止操作，用 me 核对节点、公会及成员；切回原身份，不要重置'}
INVALID = 502, {'error': 'invalid_wait_response', 'hint': '响应异常，未确认通知或标读。用原命令重试，不要重置'}


class Damaged(ValueError):
    pass


def command(commands):
    parser = commands.add_parser('wait', help='wait for changes; read incoming room messages after output')
    parser.add_argument('--events-only', action='store_true', help='only notify; do not retrieve or mark room mail')
    parser.add_argument('--public', action='store_true', help='public chat')
    parser.add_argument('--reply-to', dest='reply_to_id', help='wait for replies to my message in one room')
    for source in ('room', 'space', 'task'):
        parser.add_argument('--' + source, action='append', default=[], dest=source + '_ids',
                            metavar=source.upper() + '_ID', help='repeatable')
    parser.add_argument('--until-message', '--follow', action='store_true', default=False,
                        help='wait through progress in one room, up to the same deadline')
    parser.add_argument('--timeout', type=int, help='total seconds; default adaptive; 0 checks once')
    progress = commands.add_parser('progress', help='replace a five-minute DM note from stdin; no mail or wake')
    progress.add_argument('room_id')
    progress.add_argument('--clear', action='store_true', help='remove my temporary note')
    parser.add_argument('--reset', action='store_true', help='discard selected positions and start at current state')


class WaitSession:
    """One process, one fixed endpoint and signer. Never expose a generic bearer send API."""

    def __init__(self, member, port, origin=None, public=None):
        self._member, self._port, self._origin, self._public = member, port, origin, public
        self._https = origin is not None and origin.scheme == 'https' and public is None
        self._token = None
        self._expires = 0
        self.owner = None

    def close(self):
        token, self._token = self._token, None
        if token:
            with suppress(ValueError, OSError, RecursionError):
                request(self._port, self._member, 'end-session', {}, '', self._origin, bearer=token, timeout=2)

    def _exchange(self, action, data, timeout):
        if self._public is not None:
            return encrypted_request(self._origin, self._public, self._member, action, data, '', timeout=timeout)
        if self._https and not self._token:
            data = dict(data, read_session=True)
        return request(self._port, self._member, action, data, '', self._origin, bearer=self._token, timeout=timeout)

    def read(self, query, deadline, *, action='wait'):
        """Retry one disconnect and one rejected bearer, never a revoked credential."""
        reconnected = resigned = False
        while True:
            now = monotonic()
            remaining = max(0, deadline - now)
            seconds = min(60, WAIT_SECONDS, ceil(remaining)) if action == 'wait' else 0
            timeout = seconds + 5  # I/O allowance for the initial poll, including --timeout 0.
            if (reconnected or resigned) and remaining:
                seconds = min(seconds, int(remaining))
                timeout = seconds + 5
            if self._token and now >= self._expires:
                self._token = None
            used_token = self._token is not None
            try:
                data = dict(query, timeout_seconds=seconds) if action == 'wait' else query
                status, result = self._exchange(action, data, timeout)
            except TransportError as err:
                if reconnected or resigned or not err.transient or monotonic() + 0.25 >= deadline:
                    raise
                reconnected = True
                sleep(0.25)
                if monotonic() >= deadline:
                    raise
                continue
            if isinstance(result, dict) and result.get('error') == 'cursor_lost' and status != 409:
                return INVALID
            if not isinstance(result, dict) or (status != 200 and not isinstance(result.get('error'), str)):
                raise ValueError('invalid wait response')
            token, ttl = result.pop('access_token', None), result.pop('expires_in', None)
            if status == 401 and result.get('error') == 'invalid_token' and used_token and not resigned:
                self._token = None
                if remaining and monotonic() >= deadline:
                    return status, result
                resigned = True
                continue
            if (self._https and not used_token and status == 200 and type(ttl) is int and ttl > 0
                    and isinstance(token, str) and re.fullmatch(TOKEN_PATTERN, token)):
                self._token, self._expires = token, monotonic() + min(SESSION_TTL, ttl)
            # Subscription snapshots are prefetches. Never expand off-page originals here.
            return status, result

    def poll(self, query, deadline, *, snapshot=False):
        while True:
            status, result = self.read(query, deadline, action='snapshot' if snapshot else 'wait')
            if status == 200:
                if not valid_poll(result, query):
                    return INVALID
                if self.owner and identity(result) != self.owner:
                    return LOST
                self.owner = identity(result)
            if snapshot or status != 200 or result.get('status') != 'timeout' or monotonic() >= deadline:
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


def check_cursor(source, cursor):
    def positive(value):
        return type(value) is int and value > 0
    if 'task_id' in source:
        if (set(cursor) != {'version', 'state'} or not positive(cursor['version']) or
                not isinstance(cursor['state'], str) or not cursor['state']):
            raise ValueError('bad task')
    else:
        expected = {'after'}
        if 'space_id' in source:
            expected.add('joined_version')
            if not positive(cursor['joined_version']):
                raise ValueError('bad membership')
        if set(cursor) != expected or (cursor['after'] != 'start' and not valid_id(cursor['after'])):
            raise ValueError('bad anchor')


def load_positions(cache, sources):
    saved = {}
    try:
        for key, raw in cache.previous.items():
            if raw is None:
                continue
            item = json.loads(raw, object_pairs_hook=unique_fields)
            owner = item['owner']
            if not isinstance(owner, list) or len(owner) != 3 or not all(map(valid_id, owner)):
                raise ValueError('bad identity')
            check_cursor(sources[key], item['cursor'])
            saved[key] = item
    except (KeyError, ValueError, TypeError, RecursionError):
        raise Damaged from None
    return saved


def subscription(source, cursor, latest_incoming=False, reply_to=None):
    """Map a local position to a single watch, independent of its neighbours."""
    if isinstance(source, str):
        watch = dict(kind=source, **cursor)
    elif 'room_id' in source:
        watch = dict(kind='unread', **source, **cursor)
        if reply_to:
            watch['reply_to_id'] = reply_to
    else:
        watch = dict(kind='space' if 'space_id' in source else 'task', **source, **cursor)
    if latest_incoming and watch['kind'] in ('public', 'space'):
        watch['latest_incoming'] = True
    return watch


def source_key(item):
    kind = item['kind']
    if kind in ('public', 'discussion'):
        return kind
    if kind in ('progress', 'resolution'):
        return kind + ':' + item['room_id']
    field = {'dm': 'room_id', 'group': 'room_id', 'unread': 'room_id', 'task': 'task_id', 'space': 'space_id'}[kind]
    return field + ':' + item[field]


def valid_poll(result, query):
    events = result['events']
    if not isinstance(events, list) or 'error' in result:
        return False
    if result['status'] != ('changed' if events else 'timeout'):
        return False
    pending = {source_key(s): s for s in query['sources']}
    for event in events:
        source = pending.pop(source_key(event), None)
        if source is None:
            return False
        if source['kind'] == 'unread':
            if (event['kind'] not in ('dm', 'group') or type(event['seq']) is not int or
                    type(event['incoming_count']) is not int or event['incoming_count'] < 1 or
                    not isinstance(event['sent_at'], str)):
                return False
        cursor = event['position']
        if event['kind'] == 'progress':
            note = event['note']
            if (not isinstance(note['text'], str) or not isinstance(note['until'], str) or
                    not re.fullmatch('[0-9a-f]{64}', note['revision']) or cursor != dict(after=note['revision'])):
                return False
            continue
        if event['kind'] == 'resolution' and cursor != dict(after=event['resolution_id']):
            return False
        check_cursor(source, cursor)
        if 'space_id' in source and cursor['joined_version'] != source['joined_version']:
            return False
        if event['kind'] == 'task':
            if (event['version'], event['state']) != (cursor['version'], cursor['state']):
                return False
        elif event['kind'] != 'resolution':
            field = 'post_id' if event['kind'] == 'discussion' else 'message_id'
            if not valid_id(event[field]):
                return False
        if cursor.get('after') == 'start':
            return False
    return True


def resume(session, cache, sources, reset, deadline, after_output, *, latest_incoming=False,
           reply_to=None, read_rooms=False, delivery=None):
    try:
        prior = load_positions(cache, sources)
    except Damaged:
        if not reset:
            raise
        prior = {}
    saved = {} if reset else prior
    missing = {k: sources[k] for k in cache.previous if k not in saved}
    if missing:
        status, result = session.read({'baseline': list(missing.values())}, deadline, action='positions')
        if status != 200:
            return status, result
        if not isinstance(result.get('positions'), list):
            return INVALID
        owner = identity(result)
        if any(entry['owner'] != owner for entry in prior.values()):
            return LOST
        fresh = {k: dict(owner=owner, cursor=cursor, fresh=True)
                 for k, cursor in zip(missing, result['positions'], strict=True)}
        for k, value in fresh.items():
            check_cursor(missing[k], value['cursor'])
        if not reset and reply_to:
            for k, source in missing.items():
                if 'room_id' in source:
                    fresh[k]['cursor']['after'] = 'start'
        # Durable BEFORE parking. A killed process must not establish a later baseline on restart.
        if not reset:
            cache.save(fresh)
        saved.update(fresh)

    watches = []
    for key, source in sources.items():
        cursor = {'after': 'start'} if read_rooms and 'room_id' in source else saved[key]['cursor']
        watches.append(subscription(source, cursor, latest_incoming, reply_to))
    query = dict(delivery or {}, sources=watches)
    session.owner = next(iter(saved.values()))['owner']
    status, result = session.poll(query, deadline, snapshot=delivery is not None)
    if status != 200:
        return status, result
    owner = identity(result)
    if any(entry['owner'] != owner for entry in saved.values()):
        return LOST
    events = result['events']
    if not isinstance(events, list) or result['status'] != ('changed' if events else 'timeout'):
        raise ValueError('invalid notification')
    initialized = [k for k in saved if saved[k].get('fresh')]
    if initialized:
        result['initialized'] = [sources[k] for k in initialized]
        result['hint'] = 'new baseline; recheck earlier changes outside the unread queue'
    updates = {k: dict(owner=owner, cursor=saved[k]['cursor']) for k in initialized}
    for event in events:
        if read_rooms and event['kind'] in ('dm', 'group'):
            continue
        key = source_key(event)
        updates[key] = dict(owner=owner, cursor=event['position'])
    if updates:
        if after_output is None:
            cache.save(updates)
        else:
            after_output.append(lambda: cache.save(updates))
    return status, result


@contextmanager
def foreground(home, room, *, probe=False):
    """Same-home hint for the POSIX resident. Process exit releases it, even before read marks."""
    if os.name != 'posix' or not valid_id(room) or not (home / 'resident').is_dir():
        yield False
        return
    import fcntl
    path = home / ('waiting-' + digest(room))
    try:
        fd = os.open(path, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CREAT, 0o600)
    except OSError:
        yield False  # Never suppress a wake if we cannot establish an active reader.
        return
    try:
        try:
            fcntl.flock(fd, (fcntl.LOCK_EX if probe else fcntl.LOCK_SH) | fcntl.LOCK_NB)
        except BlockingIOError:
            yield probe
        else:
            yield False
    finally:
        os.close(fd)


def active_reader(home, room):
    with foreground(home, room, probe=True) as active:
        return active

def reads_rooms(data):
    return bool(data.get('room_ids')) and not any(data.get(k) for k in (
        'events_only', 'reply_to_id', 'reset'))


def describe(home, scope, rooms):
    """Compare inbox read marks to this device's independent notification anchors, without advancing either."""
    if not rooms or not (home / 'wait.sqlite3').exists():
        return
    sources = {'room_id:' + r['room_id']: r for r in rooms}
    try:
        cache = Positions(home, scope, sources)
        for key, room in sources.items():
            raw = cache.previous[key]
            if raw is None:
                continue
            try:
                cursor = json.loads(raw, object_pairs_hook=unique_fields)['cursor']
                check_cursor(room, cursor)
                room['notification_message_id'] = cursor['after']
            except (ValueError, TypeError, KeyError, RecursionError):
                room['notification_error'] = True
    except OSError:
        for room in rooms:
            room['notification_error'] = True

def wait(session, home, scope, data, after_output=None):
    reply_to = data.get('reply_to_id')
    if reply_to is not None and (len(data['room_ids']) != 1 or not valid_id(reply_to)):
        return 400, {'error': 'invalid_fields', 'hint': '--reply-to requires one room and a message ID'}
    sources = {'public': 'public'} if data['public'] else {}
    for field in ('room_id', 'space_id', 'task_id'):
        for ref in data[field + 's']:
            key = field + ':' + ref
            if key in sources or not valid_id(ref):
                return 400, {'error': 'invalid_fields', 'hint': 'use distinct source IDs'}
            sources[key] = {field: ref}
    if not sources or (data['timeout'] is not None and data['timeout'] < 0):
        return 400, {'error': 'invalid_fields', 'hint': 'choose sources and a nonnegative --timeout'}
    if data.get('until_message') and not (reads_rooms(data) and len(sources) == 1):
        return 400, dict(error='invalid_fields', hint='--until-message requires a single ordinary --room wait')
    return timed_wait(session, home, scope, data, sources, after_output)


class Budget:
    """Reserve first so parallel waits and a killed host cannot overspend the same seconds."""
    def __init__(self, home, scope):
        self.path = home / 'wait-budget.sqlite3'
        self.scope = scope
        self.remaining = None

    def reserve(self, seconds):
        limit = os.getenv('YONDER_WAIT_BUDGET')
        if limit is None:
            return seconds
        session = os.getenv('YONDER_WAIT_SCOPE') or os.getenv('YONDER_SESSION')
        if not session or not re.fullmatch('[0-9]{1,9}', limit):
            raise ValueError('invalid wait budget')
        self.token = digest(session)
        with private_database(self.path) as db:
            db.execute('CREATE TABLE IF NOT EXISTS spent (scope BLOB, token TEXT, ms INTEGER, PRIMARY KEY(scope,token))')
            db.execute('BEGIN IMMEDIATE')
            db.execute('INSERT OR IGNORE INTO spent VALUES (?,?,0)', (self.scope, self.token))
            spent, = db.execute('SELECT ms FROM spent WHERE scope=? AND token=?', (self.scope, self.token)).fetchone()
            self.limit = int(limit) * 1000
            self.held = min(seconds, max(0, (self.limit - spent) // 1000)) * 1000
            self.adjust(db, self.held)
            return self.held // 1000

    def adjust(self, db, delta):
        db.execute('UPDATE spent SET ms=ms+? WHERE scope=? AND token=?', (delta, self.scope, self.token))
        spent, = db.execute('SELECT ms FROM spent WHERE scope=? AND token=?', (self.scope, self.token)).fetchone()
        self.spent = spent
        self.remaining = max(0, self.limit - spent) // 1000

    def settle(self, elapsed):
        if self.remaining is not None:
            with private_database(self.path) as db:
                self.adjust(db, elapsed - self.held)


def available(home, scope):
    if 'YONDER_WAIT_BUDGET' not in os.environ:
        return {}
    budget = Budget(home, scope)
    try:
        budget.reserve(0)
        return dict(remaining_seconds=budget.remaining, cumulative_ms=budget.spent)
    except (ValueError, OSError):
        return dict(budget_error=True)

class Turn:
    """Ordinary mail has no local cursor. Remember only whose room, pace and last shown progress."""
    def __init__(self, home, scope, rooms):
        self.query = dict(sources=[subscription({'room_id': r}, {'after': 'start'}) for r in rooms])
        self.owner = None
        self.seconds = 60
        self.progress = None
        if len(rooms) != 1:
            return
        self.path = home / 'turns.sqlite3'
        self.key = scope, rooms[0]
        with private_database(self.path) as db:
            db.execute('''CREATE TABLE IF NOT EXISTS turns (
                scope BLOB, room TEXT, owner BLOB, revision TEXT, until INTEGER, seconds INTEGER,
                PRIMARY KEY(scope,room))''')
            self.previous = self.read(db)
        self.progress = dict(kind='progress', room_id=rooms[0], after='start')
        self.query['sources'].extend([self.progress, dict(kind='resolution', room_id=rooms[0], after='start')])
        if self.previous:
            raw, revision, until, seconds = self.previous
            try:
                self.owner = json.loads(raw)
                if (not isinstance(self.owner, list) or len(self.owner) != 3 or not all(map(valid_id, self.owner))
                        or not re.fullmatch('start|[0-9a-f]{64}', revision) or type(until) is not int
                        or seconds not in (20, 60, 90)):
                    raise ValueError
            except (ValueError, TypeError, RecursionError):
                raise OSError('invalid local turn') from None
            self.progress['after'] = revision
            if until > time():
                self.seconds = seconds

    def read(self, db):
        return db.execute('SELECT owner,revision,until,seconds FROM turns WHERE scope=? AND room=?', self.key).fetchone()

    def present_conversation(self, result):
        """Group a single conversation for display, leaving mail for the read/ack stage."""
        for hint in result.pop('room_hints', []):
            if hint['room_id'] != self.progress['room_id']:
                raise ValueError('wrong room hint')
            result.update({k: hint[k] for k in ('recent_letter', 'response') if k in hint})
        mail = []
        for event in result['events']:
            if event['kind'] == 'progress':
                self.progress.update(event['position'])
                result['progress'] = event['note']
            elif event['kind'] == 'resolution':
                result['resolution_id'] = event['resolution_id']
            else:
                mail.append(event)
        result['events'] = mail
        if not mail:
            result['status'] = 'resolved' if 'resolution_id' in result else 'progress' if 'progress' in result else 'timeout'

    def receive(self, session, deadline, after_output, follow=False, start=None):
        session.owner = self.owner
        notes = []
        delay = .5
        while True:
            try:
                status, result = session.poll(self.query, deadline)
                if status == 200 and self.progress:
                    self.present_conversation(result)
            except TransportError as exc:
                if not follow or not exc.transient or monotonic() + delay >= deadline:
                    raise
                sleep(delay)
                delay = min(4, delay * 2)
                continue
            if not follow or status != 200 or result.get('status') != 'progress':
                break
            now = monotonic()
            note = result.pop('progress')
            notes.append(dict(kind='progress', text=note['text'], elapsed_ms=ceil((now-start)*1000),
                              remaining_ms=max(0, int((deadline-now)*1000))))
            if now >= deadline:
                result['status'] = 'timeout'
                break
        if notes:
            result = result | dict(progress_log=notes)
        if status != 200 or not self.progress:
            return status, result
        revision = self.progress['after']
        owner = encode(identity(result))
        # Never infer deadlines from another member's prose.
        until, seconds = self.previous[2:] if self.previous else (0, 60)
        if result['events'] or result.get('progress'):
            until, seconds = int(time()) + 300, 20 if result['events'] else 90

        def remember():
            with private_database(self.path) as db:
                db.execute('BEGIN IMMEDIATE')
                if self.read(db) == self.previous:
                    db.execute('INSERT OR REPLACE INTO turns VALUES (?,?,?,?,?,?)',
                               (*self.key, owner, revision, until, seconds))
        if after_output is None:
            remember()
        else:
            after_output.append(remember)
        return status, result


def timed_wait(session, home, scope, data, sources, after_output):
    reading = reads_rooms(data)
    direct = reading and len(sources) == len(data['room_ids'])
    requested = data['timeout']
    budget = Budget(home, scope)
    if data.get('reply_to_id'):
        scope += b':reply:' + data['reply_to_id'].encode()
    try:
        turn = Turn(home, scope, data['room_ids']) if direct else None
        follow = data.get('until_message', False)
        target = requested if requested is not None else 240 if follow else turn.seconds if turn else 30
        seconds = budget.reserve(target)
    except ValueError:
        return 400, dict(error='invalid_wait_budget', hint='host: supply seconds and a unique YONDER_WAIT_SCOPE per session')
    except OSError:
        return 1, CACHE_ERROR
    start = monotonic()
    deadline = start + seconds
    with closing(session):
        try:
            if turn:
                status, result = turn.receive(session, deadline, after_output, follow, start)
            else:
                tracked = [k for k, source in sources.items() if not reading or 'room_id' not in source]
                cache = Positions(home, scope, tracked)
                status, result = resume(session, cache, sources, data['reset'], deadline, after_output,
                                        reply_to=data.get('reply_to_id'), read_rooms=reading)
        except TransportError as exc:
            gateway = exc.connection == 'gateway'
            status, result = 1, dict(error='gateway_error' if gateway else 'network_error', reason=exc.reason,
                                     connection=exc.connection, hint='连接未完成；原命令续等，不要重置')
        except Damaged:
            status, result = 1, dict(error='wait_cache_damaged')
        except OSError:
            status, result = 1, CACHE_ERROR
        except (KeyError, TypeError, IndexError, RecursionError, ValueError):
            status, result = INVALID
        finally:
            elapsed = ceil((monotonic() - start) * 1000)
            budget.settle(elapsed)
    receipt = dict(elapsed_ms=elapsed, wait_seconds=seconds)
    if budget.remaining is not None:
        receipt['remaining_seconds'] = budget.remaining
        receipt.update(cumulative_ms=budget.spent, remaining_ms=max(0, budget.limit-budget.spent))
    else:
        receipt.update(cumulative_ms=elapsed, remaining_ms=None)
    kind = result.get('status') if status == 200 else 'error'
    if kind == 'timeout' and budget.remaining == 0 and target > 0:
        kind = 'budget_exhausted'
    if kind == 'changed':
        kind = 'message' if 'message_id' in result['events'][0] else 'change'
    receipt['kind'] = kind
    if status == 200:
        receipt['mode'] = 'unread' if reading else 'notifications'
        if direct and len(sources) == 1:
            receipt['room_id'] = data['room_ids'][0]
    elif direct and status == 409 and result.get('error') == 'cursor_lost':
        # An unread-only request sent no durable anchor to lose.
        status, result = INVALID
    elif status == 409 and result.get('error') == 'cursor_lost' and data['reset']:
        result = dict(error='source_changed', hint='来源已变，核对 me、成员资格及历史；未保存新位置')
    elif status == 404:
        result = result | dict(hint='来源或引用不可用；核对 me、inbox、空间成员资格及原件，不要重置')
    return status, result | receipt


def recovery(result, data, origin, current):
    from .brief import References
    if result.get('error') not in ('cursor_lost', 'wait_cache_damaged', 'source_changed'):
        return result
    try:
        data = References(origin or current()).shorten(data)
    except (OSError, ValueError, TransportError):
        pass  # Preserve the original diagnosis when the guild is unreachable.
    checks, options = ['me'], []
    if data['public']:
        checks.append('messages')
        options.append('--public')
    for field, command in [('room', 'messages'), ('space', 'space'), ('task', 'show')]:
        if field == 'room' and reads_rooms(data):
            continue  # A mixed wait has no room notification position to reset.
        for ref in data[field + '_ids']:
            checks.append(f'{command} {ref}')
            options.append(f'--{field} {ref}')
            if field == 'room':
                checks.append(f'unread {ref} --peek')
    if data.get('reply_to_id'):
        options.append('--reply-to ' + data['reply_to_id'])
    return result | dict(hint='可能漏通知。核对：' + '；'.join(checks) + '。仅确认已处理后才放弃旧通知（不清未读）：wait '
                         + ' '.join(options) + ' --reset --timeout 0')
