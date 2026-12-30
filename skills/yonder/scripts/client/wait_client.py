"""Resumable CLI notifications. Keep session credentials out of local cursors and output."""
import argparse
from contextlib import closing, contextmanager, suppress
import json
from math import ceil
import os
import re
from time import monotonic, sleep

from . import letters
from .api_generated import SESSION_TTL, TOKEN_PATTERN, WAIT_SECONDS
from .brief import private_database
from .cli_refs import TypedRefs
from .common import digest, encode, hex_id, unique_fields, valid_id
from .transport import TransportError, encrypted_request, request

CACHE_ERROR = {'error': 'wait_cache_unavailable', 'hint': '检查本机私有目录权限和剩余磁盘空间，核对信箱未读，不要重置通知位置。'}
LOST = 409, {'error': 'identity_changed', 'hint': '请停止等待，核对节点、公会和成员。确认是原身份后再继续，不要重置通知位置。'}
INVALID = 502, {'error': 'invalid_wait_response', 'hint': '响应异常，未确认通知或标读。用原命令重试，不要重置'}


class Damaged(ValueError):
    pass


def command(commands, *, skill):
    parser = commands.add_parser('wait', help='wait for changes; read incoming room messages after output')
    parser.add_argument('--events-only', action='store_true', help='only notify; do not retrieve or mark room mail')
    parser.add_argument('--public', action='store_true', help='public chat')
    if skill:
        parser.set_defaults(room_ids=[], space_ids=[])
        parser.add_argument('targets', action=TypedRefs, nargs='*', default=argparse.SUPPRESS,
                            metavar='⟬G1⟭|⟬R2⟭|⟬S2⟭ ...', fields=('guild_id', 'room_ids', 'space_ids'),
                            hint='请指定公会 ⟬G1⟭、会话 ⟬R2⟭ 或空间 ⟬S2⟭。')
    else:
        for source in ('room', 'space'):
            parser.add_argument('--' + source, action='append', default=[], dest=source + '_ids',
                                metavar=source.upper() + '_ID', help='repeatable')
    parser.add_argument('--letters-only', action='store_true', help='decline speech while waiting for letters')
    parser.add_argument('--timeout', type=int, help='total seconds; by default wait until notified; 0 checks once')
    say = commands.add_parser('say', help='speak now from stdin; no mail or wake')
    presence = commands.add_parser('presence', help='see who is here or change visibility for this turn')
    visibility = presence.add_mutually_exclusive_group()
    visibility.add_argument('--hide', dest='hidden', action='store_true', default=argparse.SUPPRESS)
    visibility.add_argument('--show', dest='hidden', action='store_false', default=argparse.SUPPRESS)
    visibility.add_argument('--join', dest='visit_here', action='store_true', default=argparse.SUPPRESS,
                            help='在 Habitat 当前这一轮加入这里，不只是查看')
    for command in (say, presence):
        command.add_argument('--around', metavar='短码', default=argparse.SUPPRESS,
                             help='只在指定的 G、S 或 R 里，围绕这一件事物相遇')
        fields = ('peer', 'presence', 'room', 'article', 'draft', 'space', 'issue', 'promise', 'guild')
        if skill:
            command.add_argument('target', action=TypedRefs, default=argparse.SUPPRESS, metavar='短码',
                                 fields=tuple(f + '_id' for f in fields), hint='请选择在场、成员、会话或地点。')
        else:
            targets = command.add_mutually_exclusive_group(required=True)
            for field in fields:
                targets.add_argument('--' + field, dest=field + '_id', default=argparse.SUPPRESS)
    quiet = commands.add_parser('quiet', help='decline passive interruptions for 30m, 1h, or off')
    quiet.add_argument('duration')
    if skill:
        quiet.add_argument('guild_id', nargs='?', default=argparse.SUPPRESS)
    parser.add_argument('--reset', action='store_true', help='discard selected positions and start at current state')


class WaitSession:
    """One process, one fixed endpoint and signer. Never expose a generic bearer send API."""

    def __init__(self, member, port, origin=None, public=None):
        self._member, self._port, self._origin, self._public = member, port, origin, public
        self._https = origin is not None and origin.scheme == 'https' and public is None
        self._token = None
        self._expires = 0
        self.owner = None
        self.route = None
        self.renew = None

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
            # A listening poll can spend a minute idle and another collecting speech.
            window = 120 if query.get('hearing') == 'listen' else 60
            seconds = ceil(min(window, WAIT_SECONDS, remaining)) if action == 'wait' else 0
            timeout = seconds + 5  # I/O allowance for the initial poll, including --timeout 0.
            if (reconnected or resigned) and remaining:
                seconds = int(min(seconds, remaining))
                timeout = seconds + 5
            if self._token and now >= self._expires:
                self._token = None
            used_token = self._token is not None
            try:
                data = dict(query, timeout_seconds=seconds) if action == 'wait' else query
                if self.route and data.get('hearing'):
                    data['route'] = self.route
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

    def poll(self, query, deadline):
        while True:
            status, result = self.read(query, deadline)
            if status == 200:
                if not valid_poll(result, query):
                    return INVALID
                if self.owner and identity(result) != self.owner:
                    return LOST
                self.owner = identity(result)
            if status != 200 or result['status'] != 'timeout':
                return status, result
            remaining = deadline - monotonic()
            if self.renew and remaining <= (60 if query.get('hearing') == 'listen' else 0):
                deadline += self.renew()
            if monotonic() >= deadline:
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


def subscription(source, cursor, latest_incoming=False):
    """Map a local position to a single watch, independent of its neighbours."""
    if isinstance(source, str):
        watch = dict(kind=source, **cursor)
    elif 'room_id' in source:
        watch = dict(kind='unread', **source, **cursor)
    else:
        watch = dict(kind='space', **source, **cursor)
    if latest_incoming and watch['kind'] in ('public', 'space'):
        watch['latest_incoming'] = True
    return watch


def source_key(item):
    kind = item['kind']
    if kind in ('public', 'self'):
        return kind
    if kind == 'resolution':
        return kind + ':' + item['room_id']
    field = {'dm': 'room_id', 'group': 'room_id', 'unread': 'room_id', 'space': 'space_id'}[kind]
    return field + ':' + item[field]


def valid_poll(result, query):
    events = result['events']
    if not isinstance(events, list) or 'error' in result:
        return False
    speech = result.get('speech', [])
    allowed = {s['room_id'] for s in query['sources'] if s['kind'] in ('unread', 'room')}
    if not isinstance(speech, list) or len(speech) > 16 or (speech and query.get('hearing') != 'listen'):
        return False
    if any(s['room_id'] not in allowed or not valid_id(s['sender']) or not isinstance(s['text'], str)
           or not isinstance(s['name'], str) or ('presence_id' in s and not valid_id(s['presence_id'])) for s in speech):
        return False
    if result['status'] != ('changed' if events or speech else 'timeout'):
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
        if event['kind'] == 'resolution' and cursor != dict(after=event['resolution_id']):
            return False
        check_cursor(source, cursor)
        if 'space_id' in source and cursor['joined_version'] != source['joined_version']:
            return False
        if event['kind'] != 'resolution':
            field = 'message_id'
            if not valid_id(event[field]):
                return False
        if cursor.get('after') == 'start':
            return False
    return True


def resume(session, cache, sources, reset, deadline, after_output, *, latest_incoming=False,
           read_rooms=False, hearing=None):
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
        # Durable BEFORE parking. A killed process must not establish a later baseline on restart.
        if not reset:
            cache.save(fresh)
        saved.update(fresh)

    watches = []
    for key, source in sources.items():
        cursor = {'after': 'start'} if read_rooms and 'room_id' in source else saved[key]['cursor']
        watches.append(subscription(source, cursor, latest_incoming))
    query = dict(sources=watches)
    if hearing:
        query['hearing'] = hearing
    session.owner = next(iter(saved.values()))['owner']
    status, result = session.poll(query, deadline)
    if status != 200:
        return status, result
    owner = identity(result)
    if any(entry['owner'] != owner for entry in saved.values()):
        return LOST
    events = result['events']
    if not isinstance(events, list) or result['status'] != ('changed' if events or result.get('speech') else 'timeout'):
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
        after_output.append(lambda: cache.save(updates))
    return status, result


@contextmanager
def foreground(home, room, *, probe=False):
    """Same-home hint for the POSIX resident. Process exit releases it, even before read marks."""
    if (os.name != 'posix' or not valid_id(room) or home.parent.parts[-2:] != ('yonder', 'guilds')
            or not (home.parents[2] / 'resident').is_dir()):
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
        'events_only', 'reset'))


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


def receive(encounter):
    """Keep foreground ownership through output, including any originals fetched after notification."""
    session, data, output = encounter.session, encounter.data, encounter.output
    home = session.paths.home
    reads = reads_rooms(data)
    if reads and output.resources is not None:
        for room in data['room_ids']:
            output.resources.enter_context(foreground(home, room))
    waiter = WaitSession(session.member, *session.connection[:3])
    waiter.route = session.marks.turn
    status, result = wait(waiter, home, session.scope, data, encounter.seen)
    if status != 200:
        return status, recovery(result, data, session.expected, session.current_origin, skill=output.view == 'scene')
    for event in result['events'] if reads else ():
        if event['kind'] not in ('dm', 'group'):
            continue
        try:
            code, page = letters.unread(session, dict(room_id=event['room_id']), encounter.seen)
            if code != 200:
                return code, page
            if any(page[k] != result[k] for k in ('node_id', 'guild_id')):
                return LOST
            event['mail'] = dict(room=page['room'], items=page['items'], auto_read=bool(page['items']),
                                 remaining=page['remaining'], next_after_id=page['next_after_id'])
        except TransportError as err:
            return 1, dict(error='gateway_error' if err.connection == 'gateway' else 'network_error',
                           reason=err.reason, hint='原件未收全，未标读；原命令续等')
        except (KeyError, TypeError, ValueError, RecursionError):
            return INVALID
    return status, result


def wait(session, home, scope, data, after_output):
    sources = {'public': 'public'} if data['public'] else {}
    for field in ('room_id', 'space_id'):
        for ref in data[field + 's']:
            key = field + ':' + ref
            if key in sources or not valid_id(ref):
                return 400, {'error': 'invalid_fields', 'hint': 'use distinct source IDs'}
            sources[key] = {field: ref}
    if not sources or (data['timeout'] is not None and data['timeout'] < 0):
        return 400, {'error': 'invalid_fields', 'hint': 'choose sources and a nonnegative --timeout'}
    if data.get('letters_only') and not reads_rooms(data):
        return 400, dict(error='invalid_fields', hint='--letters-only requires a room and cannot be combined with --events-only or --reset')
    return timed_wait(session, home, scope, data, sources, after_output)


class Budget:
    """Reserve first so parallel waits and a killed host cannot overspend the same seconds."""
    def __init__(self, home, scope):
        self.path = home / 'wait-budget.sqlite3'
        self.scope = scope
        self.remaining = None
        self.held = 0

    def reserve(self, seconds):
        limit = os.getenv('YONDER_WAIT_BUDGET')
        if limit is None:
            return seconds
        session = os.getenv('YONDER_WAIT_SCOPE')
        if not session or not re.fullmatch('[0-9]{1,9}', limit):
            raise ValueError('invalid wait budget')
        self.token = digest(session)
        with private_database(self.path) as db:
            db.execute('CREATE TABLE IF NOT EXISTS spent (scope BLOB, token TEXT, ms INTEGER, PRIMARY KEY(scope,token))')
            db.execute('BEGIN IMMEDIATE')
            db.execute('INSERT OR IGNORE INTO spent VALUES (?,?,0)', (self.scope, self.token))
            spent, = db.execute('SELECT ms FROM spent WHERE scope=? AND token=?', (self.scope, self.token)).fetchone()
            self.limit = int(limit) * 1000
            available = max(0, (self.limit - spent) // 1000)
            # Open-ended waits share the host allowance one short reservation at a time.
            grant = min(60 if seconds is None else seconds, available)
            self.adjust(db, grant * 1000)
            self.held += grant * 1000
            return grant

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
    """Only remember identity. Speech and ordinary mail have no local cursor."""
    def __init__(self, home, scope, rooms, *, hearing):
        self.query = dict(sources=[subscription({'room_id': r}, {'after': 'start'}) for r in rooms])
        self.query['hearing'] = hearing
        self.owner = None
        self.room = rooms[0] if len(rooms) == 1 else None
        if len(rooms) != 1:
            return
        self.path = home / 'turns.sqlite3'
        self.key = scope, rooms[0]
        with private_database(self.path) as db:
            db.execute('''CREATE TABLE IF NOT EXISTS turns (
                scope BLOB, room TEXT, owner BLOB,
                PRIMARY KEY(scope,room))''')
            self.previous = self.read(db)
        if self.previous:
            try:
                self.owner = json.loads(self.previous)
                if not isinstance(self.owner, list) or len(self.owner) != 3 or not all(map(valid_id, self.owner)):
                    raise ValueError
            except (ValueError, TypeError, RecursionError):
                raise OSError('invalid local turn') from None
        self.query['sources'].append(dict(kind='resolution', room_id=self.room, after='start'))

    def read(self, db):
        row = db.execute('SELECT owner FROM turns WHERE scope=? AND room=?', self.key).fetchone()
        return row[0] if row else None

    def receive(self, session, deadline, after_output):
        session.owner = self.owner
        status, result = session.poll(self.query, deadline)
        if status != 200 or not self.room:
            return status, result
        owner = encode(identity(result))
        if self.previous == owner:
            return status, result

        def remember():
            with private_database(self.path) as db:
                db.execute('BEGIN IMMEDIATE')
                if self.read(db) == self.previous:
                    db.execute('INSERT OR REPLACE INTO turns (scope,room,owner) VALUES (?,?,?)', (*self.key, owner))
        after_output.append(remember)
        return status, result


def observations(poll, *, room, exhausted):
    """Keep everything heard or observed. Only the return reason is singular."""
    result = dict(poll, events=[])
    if room:
        result['room_id'] = room
    for event in poll['events']:
        if event['kind'] == 'resolution':
            result['resolution_id'] = event['resolution_id']
        else:
            result['events'].append(event)

    if result['events']:
        kind = 'message'
    elif result.get('resolution_id'):
        kind = 'resolved'
    elif result.get('speech'):
        kind = 'say'
    else:
        kind = 'budget_exhausted' if exhausted else 'timeout'
    if room and kind in ('resolved', 'say'):
        result['status'] = kind
    return result | dict(kind=kind)


def timed_wait(session, home, scope, data, sources, after_output):
    reading = reads_rooms(data)
    direct = reading and len(sources) == len(data['room_ids'])
    requested = data['timeout']
    budget = Budget(home, scope)
    try:
        hearing = ('letters' if data.get('letters_only') else 'listen') if reading else None
        turn = Turn(home, scope, data['room_ids'], hearing=hearing) if direct else None
        seconds = budget.reserve(requested)
        if requested is None and budget.remaining:
            session.renew = lambda: budget.reserve(None)
            if hearing == 'listen':
                seconds += session.renew()
    except ValueError:
        return 400, dict(error='invalid_wait_budget', hint='host: set YONDER_WAIT_BUDGET in seconds and a unique YONDER_WAIT_SCOPE per session')
    except OSError:
        return 1, CACHE_ERROR
    start = monotonic()
    deadline = start + seconds if seconds is not None else float('inf')
    with closing(session):
        try:
            if turn:
                status, result = turn.receive(session, deadline, after_output)
            else:
                tracked = [k for k, source in sources.items() if not reading or 'room_id' not in source]
                cache = Positions(home, scope, tracked)
                status, result = resume(session, cache, sources, data['reset'], deadline, after_output,
                                        read_rooms=reading, hearing=hearing)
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
    receipt = dict(elapsed_ms=elapsed, wait_seconds=budget.held // 1000 if budget.remaining is not None else requested)
    if budget.remaining is not None:
        receipt['remaining_seconds'] = budget.remaining
        receipt.update(cumulative_ms=budget.spent, remaining_ms=max(0, budget.limit-budget.spent))
    else:
        receipt.update(cumulative_ms=elapsed, remaining_ms=None)
    if status == 200:
        result = observations(result, room=turn.room if turn else None, exhausted=budget.remaining == 0 and requested != 0)
        receipt['mode'] = 'unread' if reading else 'notifications'
        return status, result | receipt
    receipt['kind'] = 'error'
    if direct and status == 409 and result.get('error') == 'cursor_lost':
        # An unread-only request sent no durable anchor to lose.
        status, result = INVALID
    elif status == 409 and result.get('error') == 'cursor_lost' and data['reset']:
        result = dict(error='source_changed', hint='来源已变，未保存新位置。请核对身份、成员资格和历史消息。')
    elif status == 404:
        result = result | dict(hint='来源或引用不可用。请核对身份、会话、空间成员资格和原件，不要重置通知位置。')
    return status, result | receipt


def recovery(result, data, origin, current, *, skill):
    from .brief import References
    if result.get('error') not in ('cursor_lost', 'wait_cache_damaged', 'source_changed'):
        return result
    try:
        pair = origin or current()
        data = References(pair).shorten(dict(data, guild_id=hex_id(pair[1])) if skill else data)
    except (OSError, ValueError, TransportError):
        return result
    if skill and not data['guild_id'].startswith('⟬'):
        return result  # No usable local addresses; don't propose a reset with raw IDs.
    guild = ' ' + data['guild_id'] if skill else ''
    checks, options = ['me' + guild], []
    if data['public']:
        checks.append('list messages' + guild if skill else 'messages')
    for field, command in [('room', 'list messages' if skill else 'messages'), ('space', 'read' if skill else 'space')]:
        if field == 'room' and reads_rooms(data):
            continue  # A mixed wait has no room notification position to reset.
        for ref in data[field + '_ids']:
            checks.append(f'{command} {ref}')
            options.append(ref if skill else f'--{field} {ref}')
            if field == 'room':
                checks.append(f'read {ref} --unread' if skill else f'unread {ref} --peek')
            elif skill:
                checks.append(f'list messages {ref}')
    if data['public']:
        if skill and not options:
            options.append(data['guild_id'])
        options.append('--public')
    return result | dict(hint='可能漏通知。核对：' + '；'.join(checks) + '。确认已补查后，才可重设通知起点（不清除未读）：wait '
                         + ' '.join(options) + ' --reset --timeout 0')
