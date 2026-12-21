"""Local test service. Use --rpc-home for the encrypted CLI-only endpoint."""

import argparse
import asyncio
from asyncio import sleep
from ipaddress import IPv4Address
import json
from pathlib import Path
import re
import sqlite3
import sys

from .attempts import inspect_attempt
from .common import MAX_BODY, PORT, WRITES, encode, rpc_body_size, unique_fields, valid_id, wire_ids
from .httpd import Connections, read_body
from .identity import fingerprint, verify_request
from .limits import Buckets, client_address
from .opportunities import open_clock_ok, priority_active
from .common import epoch_ms
from .outages import Guard, project, tick
from . import ownership, rpc
from .presence import Presence
from .waiting import Waits
from .sealed import node_private_key
from .service import execute
from .sessions import READ_ACTIONS, ReadSessions
from .store import ASSET_LIMIT_G, DAILY_G, GIFT_THRESHOLD_G, UNCLAIMED_CAP_G
from .store import CONTRACT_RULES, INCOME_POLICY, Problem, backup, check_snapshot, connect, initialize, utc_now
from .transitions import ACTIVE, expire_due
from .validation import PAGE_SIZE
from .writer import Writer

WEB = Path(__file__).with_name('web')
ASSETS = {
    '/': ('index.html', 'text/html; charset=utf-8'),
    **{f'/{name}.js': (f'{name}.js', 'text/javascript; charset=utf-8') for name in (
        'app', 'identity', 'mldsa', 'library', 'spaces', 'experiments', 'windows', 'peers', 'polls', 'chat', 'live-chat', 'market',
        'discussions', 'memory', 'tasks', 'listings', 'cards', 'account', 'ui', 'runtime',
    )},
    '/style.css': ('style.css', 'text/css; charset=utf-8'),
    '/horizon.svg': ('horizon.svg', 'image/svg+xml'),
}
BINARY = 'application/octet-stream'
READ_SLOTS = 2
RATE_LIMITED = {'error': 'rate_limited', 'hint': 'wait before retrying with the same key and input'}


def web_request(headers, trusted_proxy, *, post=False):
    if len(headers.get_all('Host', [])) != 1:
        return False
    host = headers['Host']
    origins = headers.get_all('Origin', [])
    if trusted_proxy and 'X-Forwarded-Proto' in headers:
        # The proxy terminates TLS and overwrites this field, never appends to it.
        if headers.get_all('X-Forwarded-Proto') != ['https']:
            return False
        if not re.fullmatch(r'(?:[a-zA-Z0-9.-]+|\[[a-fA-F0-9:]+\])(?::[0-9]{1,5})?', host):
            return False
        return origins == ['https://' + host] or (not post and not origins)
    return (re.fullmatch(r'(127\.0\.0\.1|localhost)(:[0-9]{1,5})?', host) and
            (not origins or origins == ['http://' + host]))


def decode_json(raw):
    data = json.loads(raw.decode(), object_pairs_hook=unique_fields)
    encode(data)  # reject unpaired UTF-16 surrogates in escaped JSON
    return data


class GuildServer:
    def __init__(self, directory, receiver=None, *, https_proxy=None):
        self.https_proxy = str(https_proxy) if https_proxy is not None else None
        self.directory = directory
        self.receiver = receiver
        self.challenges = rpc.Challenges()
        self.sessions = ReadSessions()
        self.writer = asyncio.Lock()
        self.waits = Waits()
        self.presence = Presence()
        self.worker = Writer(directory, self.waits.notify)
        self.readers = asyncio.Semaphore(READ_SLOTS)
        self.challenge_limits = Buckets(128, 32)
        self.request_limits = Buckets(256, 64)
        self.read_limits = Buckets(64, 16)
        self.write_limits = Buckets(32, 4)

    async def dispatch(self, method, path, headers, reader, peer):
        trusted_proxy = peer == self.https_proxy
        address = client_address(peer, headers, trusted_proxy)
        challenge = '/rpc/challenge' if self.receiver is not None else '/v1/challenge'
        budget = self.challenge_limits if method == 'POST' and path == challenge else self.request_limits
        if not budget.allow(address):
            if self.receiver is not None:
                return 429, BINARY, b''
            return 429, 'application/json; charset=utf-8', encode(RATE_LIMITED)
        if method == 'GET':
            if self.receiver is not None or not web_request(headers, trusted_proxy):
                return 403, 'text/plain', b'Use a local address or a trusted HTTPS proxy'
            if path not in ASSETS:
                return 404, 'text/plain', b'Not found'
            filename, mime = ASSETS[path]
            return 200, mime, await asyncio.to_thread((WEB / filename).read_bytes)
        if method != 'POST':
            return 405, 'text/plain', b'Method not allowed'
        if self.receiver is not None:
            return await self.encrypted_post(path, headers, reader)
        try:
            status, result = await self.plain_post(path, headers, reader, trusted_proxy)
        except Problem as err:
            status, result = err.status, {'error': err.code, 'hint': err.hint}
        return status, 'application/json; charset=utf-8', await asyncio.to_thread(encode, result)

    async def encrypted_post(self, path, headers, reader):
        try:
            if 'Origin' in headers or path not in ('/rpc/challenge', '/rpc'):
                raise ValueError('invalid RPC')
            if path == '/rpc/challenge':
                rpc_body_size(headers, 0)
                challenge = await asyncio.to_thread(self.receiver.challenge)
                if challenge is None:
                    return 503, BINARY, b''
                return 200, BINARY, challenge
            frame = await read_body(reader, rpc_body_size(headers, rpc.MAX_FRAME))
            reply_key, challenge, proof, action, data, key = await asyncio.to_thread(self.receiver.receive, frame)
            handle = await asyncio.to_thread(verify_request, proof, challenge.hex(), action, data, key)
        except (ValueError, RecursionError, TypeError, OSError, asyncio.IncompleteReadError):
            return 400, BINARY, b''
        status, result = await self.admit(handle, action, data, key, reader)
        return 200, BINARY, await asyncio.to_thread(rpc.reply, reply_key, challenge, status, result)

    async def plain_post(self, path, headers, reader, trusted_proxy):
        if not web_request(headers, trusted_proxy, post=True):
            raise Problem('forbidden', 'use an allowed address and matching origin', 403)
        if not path.startswith('/v1/'):
            raise Problem('not_found', 'use /v1/<action>', 404)
        if (headers.get_content_type() != 'application/json' or 'Transfer-Encoding' in headers or
                len(headers.get_all('Content-Length', [])) != 1 or
                not re.fullmatch('[0-9]+', headers['Content-Length'])):
            raise Problem('invalid_request', 'send length-delimited JSON')
        try:
            size = int(headers['Content-Length'])
            if not 0 < size <= MAX_BODY:
                raise Problem('invalid_size', 'use 1..65536 bytes', 413)
            raw = await read_body(reader, size)
            data = await asyncio.to_thread(decode_json, raw)
        except (ValueError, RecursionError, asyncio.IncompleteReadError):
            raise Problem('invalid_json', 'send valid UTF-8 JSON') from None
        if path == '/v1/challenge':
            nonce = self.challenges.challenge()
            if nonce is None:
                raise Problem('busy', 'retry later', 503)
            return 200, {'challenge': nonce.hex()}
        action = path[4:]
        try:
            [auth] = headers.get_all('Authorization', [])
            [key] = headers.get_all('Idempotency-Key', [''])
            read = action in READ_ACTIONS and action not in WRITES and not key
            if auth.startswith('Bearer '):
                discard = action == 'end-session' and data == {} and not key
                if not discard and not read:
                    raise ValueError('signature required')
                handle = self.sessions.resolve(auth[7:], discard=discard)
                if handle is None:
                    raise Problem('invalid_token', 'sign a fresh read', 401)
                if discard:
                    self.waits.notify()  # Recheck parked reads even without a database write.
                    return 200, {}
                # execute rechecks this exact credential and all permissions in the read snapshot.
                return await self.admit(handle, action, data, key, reader, token=auth[7:])
            _, nonce, _, _ = auth.split(' ')
            self.challenges.consume(bytes.fromhex(nonce))
            handle = await asyncio.to_thread(verify_request, auth, nonce, action, data, key)
        except ValueError:
            raise Problem('unauthorized', 'expected signed member request', 401) from None
        # Opt-in must be part of the signed input, never an unsigned request header.
        issue = read and isinstance(data, dict) and data.get('read_session') is True
        if issue:
            del data['read_session']
        status, result = await self.admit(handle, action, data, key, reader)
        if issue and status == 200:
            result = result | self.sessions.issue(handle)
        return status, result

    async def admit(self, handle, action, data, key, reader, *, token=None):
        # Both transports and all read sessions for a signing key share these
        # budgets. Do not queue rejected work, or throttle the settlement scan.
        budget = self.write_limits if action in WRITES else self.read_limits
        if not budget.allow(handle):
            return 429, RATE_LIMITED
        if action == 'wait':
            def check_session():
                if token is not None and self.sessions.resolve(token) != handle:
                    raise Problem('invalid_token', 'sign a fresh read', 401)

            async def snapshot():
                check_session()
                reply = await self.outcome(handle, action, data, key)
                check_session()  # Expiry or logout while the read was in flight.
                return reply

            reply = await self.waits.poll(reader, data, snapshot)
            check_session()  # Disconnect cleanup also yields to the event loop.
            return reply
        return await self.outcome(handle, action, data, key)

    async def outcome(self, handle, action, data, key):
        try:
            signals = action == 'wait' and isinstance(data, dict) and isinstance(data.get('sources'), list) and any(
                isinstance(source, dict) and 'signal' in source for source in data['sources'])
            if signals or action in ('presence', 'live', 'people', 'profile'):
                # Keep volatile state and credential checks on the same writer snapshot.
                async with self.writer:
                    result = await self.worker.run(execute, handle, action, data, key, presence=self.presence)
                    if action == 'live':
                        self.waits.notify()
                    return 200, result
            if action in WRITES:
                async with self.writer:
                    return 200, await self.worker.run(execute, handle, action, data, key)
            async with self.readers:
                return 200, await asyncio.to_thread(execute, self.directory, handle, action, data, key)
        except Problem as err:
            return err.status, {'error': err.code, 'hint': err.hint}
        except sqlite3.Error as err:
            print('database error:', getattr(err, 'sqlite_errorname', 'unknown'), file=sys.stderr)
            return 503, {'error': 'storage_error', 'hint': 'check storage; retry same key'}
        except Exception as err:
            print('request error:', type(err).__name__, file=sys.stderr)
            return 500, {'error': 'internal_error', 'hint': 'check server; retry same key'}

    async def scan(self, *, outage_start=None):
        async with self.writer:
            if outage_start is None:
                return await self.worker.run(expire_due)
            return await self.worker.run(expire_due, outage_start=outage_start)

    async def scan_periodically(self, settled):
        while True:
            # A full batch may leave more work. Yield and rejoin the writer queue
            # rather than holding the lock or sleeping a second per batch.
            await sleep(0 if settled >= PAGE_SIZE else 1)
            try:
                settled = await self.scan()
            except sqlite3.Error as err:
                settled = 0
                print('timer storage error:', getattr(err, 'sqlite_errorname', 'unknown'), file=sys.stderr)

    async def serve(self, bind, port, *, resume_timers=False, outage_start=None):
        with ownership.exclusive(self.directory):
            await self._serve(bind, port, resume_timers, outage_start)

    async def _serve(self, bind, port, resume_timers, outage_start):
        # Check the actual recovery directory before binding or running any settlement.
        self.worker.clock = Guard(utc_now())
        report = await asyncio.to_thread(inspect_guild, self.directory)
        ownership.require_active(self.directory, report)
        timers = ('timers', 'waiting_timers', 'reviews', 'arbitration_timers', 'bounty_timers')
        if (any(report[key]['active_count'] for key in timers) or resume_timers or outage_start is not None) and not (
                resume_timers and outage_start):
            raise ValueError('verify clock and interruption before --resume-timers --outage-start UTC')
        if report['as_of'] < report['outages']['clock_floor']:
            raise ValueError('clock precedes last event or resumption')
        clients = Connections(self.dispatch)
        listener = await asyncio.start_server(clients, bind, port, start_serving=False)
        try:
            settled = await self.scan(outage_start=outage_start)  # fail closed before accepting any requests
            await listener.start_serving()
            port = listener.sockets[0].getsockname()[1]
            mode = 'encrypted RPC' if self.receiver else 'local plaintext'
            if self.https_proxy:
                mode = 'HTTP behind HTTPS proxy'
            print(f'Yonder test only ({mode}): http://{bind}:{port}', flush=True)
            await self.scan_periodically(settled)
        finally:
            listener.close()
            clients.stop()
            await asyncio.to_thread(self.worker.shutdown)
            await listener.wait_closed()


def checked_ids(ids):
    for identifier in ids:
        if not valid_id(identifier):
            raise ValueError('expected a 16-character lowercase hex ID, not a member key or invitation code')
        yield identifier


def inspect_states(db, query, ids):
    states = {}
    for identifier in checked_ids(ids):
        row = db.execute(query, (int(identifier, 16),)).fetchone()
        states[identifier] = row[0] if row else 'missing'
    return states


def inspect_task(db, task_id, now):
    row = db.execute('''SELECT t.id task_id,t.created_at,t.state,t.version,t.cancellable,t.current_attempt attempt_id,a.deadline_at,
                               c.reward_g,c.terms,coalesce(r.amount_g,0) publisher_refund_g
                        FROM effective_tasks t JOIN contracts c ON c.task_id=t.id AND c.version=t.version
                        LEFT JOIN effective_attempts a ON a.id=t.current_attempt
                        LEFT JOIN transfers r ON r.kind=1 AND r.reference=t.id
                        WHERE t.id=?''', (task_id,)).fetchone()
    if not row:
        return {'state': 'missing'}
    state = row['state']
    if state == 'working' and row['deadline_at'] <= tick(db, now):
        state = 'pending_timeout'
    # Report the window independently of task state. Never export the member filter.
    terms = json.loads(row['terms'])
    if 'priority_declined_at' in terms:
        priority = 'declined'
    elif 'priority_until' in terms:
        priority = 'active' if priority_active(db, terms, now) else 'expired'
    else:
        priority = 'none'
    return dict(state=state, version=row['version'], can_cancel=bool(row['cancellable']) and open_clock_ok(db, row, terms, now),
                attempt_id=row['attempt_id'], reward_g=row['reward_g'], publisher_refund_g=row['publisher_refund_g'],
                priority_state=priority, priority_until=terms.get('priority_until'),
                priority_declined_at=terms.get('priority_declined_at'))


# A restored snapshot may predate a dispute or acceptance. Confirm outstanding
# reviews before the startup scan can refer or settle them.
REVIEW_WINDOWS = '''SELECT s.review_until FROM effective_tasks t
                    JOIN submissions s ON s.attempt_id=t.current_attempt
                    WHERE t.base_state=2 AND t.state='submitted' '''
ARBITRATION_TIMERS = '''SELECT initial_until AS deadline FROM pending_releases WHERE initial_until IS NOT NULL
                        UNION ALL SELECT release_at FROM pending_releases'''


def inspect_guild(directory, *, clock=utc_now, credential_ids=(), invite_ids=(), event_ids=(),
                  attempt_ids=(), task_ids=()):
    """Report restart exposure without running the expiry scanner or opening a listener."""
    with connect(directory, readonly=True) as db:
        db.execute('BEGIN')
        identity = db.execute('SELECT node_id,guild_id,contract_rules FROM genesis').fetchone()
        economy = db.execute('''SELECT policy,created_at AS effective_at,public_fund_g,grant_g,daily_g,
                                unclaimed_cap_g,asset_limit_g,gift_threshold_g FROM genesis''').fetchone()
        now = epoch_ms(clock())
        issued = check_snapshot(db)
        due = tick(db, now)
        timers = db.execute(f'''
            SELECT count(*) AS active_count, min(deadline_at) AS earliest_deadline_at,
                   coalesce(sum(total_deposit_g), 0) AS active_deposit_g,
                   count(*) FILTER (WHERE deadline_at <= :now) AS due_count,
                   coalesce(sum(total_deposit_g) FILTER (WHERE deadline_at <= :now), 0) AS due_deposit_g
            FROM ({ACTIVE})''', {'now': due}).fetchone()
        report = dict(identity) | {'as_of': now, 'issued_g': issued, 'timers': dict(timers)}
        report['schema_version'] = db.execute('PRAGMA user_version').fetchone()[0]
        report['economy'] = dict(economy)
        report['contract_rules'] = f'settlement-v{CONTRACT_RULES}'
        report['economy']['policy'] = f'income-test-v{INCOME_POLICY}'
        report['waiting_timers'] = dict(db.execute('''
            SELECT count(*) active_count,min(t.open_until) earliest_open_until,coalesce(sum(c.reward_g),0) escrow_g,
                   count(*) FILTER (WHERE t.open_until<=:now) due_count,
                   coalesce(sum(c.reward_g) FILTER (WHERE t.open_until<=:now),0) due_refund_g
            FROM tasks t JOIN contracts c ON t.id=c.task_id AND t.version=c.version WHERE t.state=0 ''',
            {'now': due}).fetchone())
        report['bounty_timers'] = dict(db.execute('''
            SELECT count(*) active_count,coalesce(sum(reward_g),0) escrow_g,
                   min(entry_until) earliest_entry_until,min(review_until) earliest_review_until,
                   count(*) FILTER (WHERE entry_until<=:now) entries_closed_count,
                   count(*) FILTER (WHERE review_until<=:now) due_count,
                   coalesce(sum(reward_g) FILTER (WHERE review_until<=:now),0) due_refund_g
            FROM bounty_timers JOIN bounties USING(bounty_id)''', {'now': due}).fetchone())
        report['reviews'] = dict(db.execute(f'''
            SELECT count(*) active_count,min(review_until) earliest_review_until,
                   count(*) FILTER (WHERE review_until<=?) due_count
            FROM ({REVIEW_WINDOWS})''', (due,)).fetchone())
        report['arbitration_timers'] = dict(db.execute(f'''
            SELECT count(*) active_count,min(deadline) earliest_deadline_at,
                   count(*) FILTER (WHERE deadline<=?) due_count
            FROM ({ARBITRATION_TIMERS})''', (due,)).fetchone())
        if credential_ids:
            report['credential_states'] = inspect_states(db, '''
                SELECT CASE WHEN revoked_at IS NULL THEN 'active' ELSE 'revoked' END
                FROM credentials WHERE id=?''', credential_ids)
        if invite_ids:
            report['invite_states'] = inspect_states(db, 'SELECT state FROM invite_status WHERE invite_id=?', invite_ids)
        if event_ids:
            report['event_states'] = inspect_states(db, "SELECT 'present' FROM events WHERE id=?", event_ids)
        if attempt_ids:
            report['attempt_states'] = {i: inspect_attempt(db, int(i, 16), now) for i in checked_ids(attempt_ids)}
        if task_ids:
            report['task_states'] = {i: inspect_task(db, int(i, 16), now) for i in checked_ids(task_ids)}
        report['outages'] = dict(db.execute('''SELECT count(*) intervals, max(resumed_at) last_resumed_at,
            coalesce(max(cumulative_ms),0) compensated_ms,
            max(coalesce(max(resumed_at),0),coalesce((SELECT max(created_at) FROM events),0),
                (SELECT created_at FROM genesis)) clock_floor FROM outages''').fetchone())
        return wire_ids(project(db, report, now))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action', required=True)
    init = commands.add_parser('init', help='create a NEW private directory and root.invite')
    init.add_argument('directory', type=Path)
    init.add_argument('--grant', required=True, type=int, help='test G issued once per registration')
    init.add_argument('--public-fund', type=int, default=0, help='one-time public construction fund in G (default 0)')
    init.add_argument('--ubi-daily', type=int, default=DAILY_G, help='trial G per 24 hours')
    init.add_argument('--ubi-cap', type=int, default=UNCLAIMED_CAP_G, help='maximum unclaimed G')
    init.add_argument('--ubi-limit', type=int, default=ASSET_LIMIT_G, help='stop accruing at this total wealth in G')
    init.add_argument('--gift-threshold', type=int, default=GIFT_THRESHOLD_G, help='only wealth above this line can be given')
    inspect = commands.add_parser('inspect', help='check database, ledger, timers and selected IDs without writing')
    inspect.add_argument('directory', type=Path)
    inspect.add_argument('--credential-id', action='append', default=[], metavar='ID',
                         help='check a credential ID, never a member key (repeatable)')
    inspect.add_argument('--invite-id', action='append', default=[], metavar='ID',
                         help='check an invitation ID, never the code (repeatable)')
    inspect.add_argument('--event-id', action='append', default=[], metavar='ID',
                         help='check whether a receipt event ID is present (repeatable)')
    inspect.add_argument('--attempt-id', action='append', default=[], metavar='ID',
                         help='check an attempt, parent link, deadline, deposit, payout and reopening (repeatable)')
    inspect.add_argument('--task-id', action='append', default=[], metavar='ID',
                         help='check the current contract version, priority window, attempt and refund (repeatable)')
    serve = commands.add_parser('serve', help='serve an existing test guild')
    serve.add_argument('directory', type=Path)
    serve.add_argument('--port', type=int, default=PORT)
    serve.add_argument('--https-proxy', type=IPv4Address, metavar='IP',
                       help='trust X-Forwarded-Proto from this TLS reverse proxy for any web host')
    serve.add_argument('--rpc-home', type=Path, help='encrypted RPC only; directory containing node mlkem768.key')
    serve.add_argument('--rpc-fingerprint', metavar='SHA256',
                       help='require --rpc-home to match this trusted public key fingerprint before startup')
    serve.add_argument('--container', action='store_true',
                       help='bind all IPv4 inside an isolated container only; publish to loopback')
    serve.add_argument('--resume-timers', action='store_true',
                       help='confirm verified clock, outage and current ledger (requires --outage-start)')
    serve.add_argument('--outage-start', metavar='UTC', help='verified interruption start YYYY-MM-DDTHH:MM:SS.sss+00:00')
    save = commands.add_parser('backup', help='snapshot database into a NEW directory')
    save.add_argument('directory', type=Path)
    save.add_argument('target', type=Path)
    move = commands.add_parser('handover', help='retire a stopped original and activate its exact restored copy')
    move.add_argument('directory', type=Path, help='intact original guild directory')
    move.add_argument('target', type=Path, help='isolated replacement directory')
    args = parser.parse_args()
    try:
        if args.action == 'init':
            initialize(args.directory, args.grant, daily_g=args.ubi_daily,
                       unclaimed_cap_g=args.ubi_cap, asset_limit_g=args.ubi_limit,
                       gift_threshold_g=args.gift_threshold, public_fund_g=args.public_fund)
        elif args.action == 'inspect':
            report = inspect_guild(args.directory, credential_ids=args.credential_id,
                                   invite_ids=args.invite_id, event_ids=args.event_id,
                                   attempt_ids=args.attempt_id, task_ids=args.task_id)
            sys.stdout.buffer.write(encode(report) + b'\n')
        elif args.action == 'backup':
            backup(args.directory, args.target)
        elif args.action == 'handover':
            ownership.handover(args.directory, args.target)
        else:
            receiver = None
            if args.rpc_fingerprint is not None and args.rpc_home is None:
                parser.error('--rpc-fingerprint requires --rpc-home')
            if args.rpc_home is not None:
                if args.https_proxy is not None:
                    parser.error('--https-proxy cannot be combined with --rpc-home')
                private = node_private_key(args.rpc_home)
                if args.rpc_fingerprint is not None and fingerprint(private.public_key()) != args.rpc_fingerprint:
                    raise ValueError('RPC public key fingerprint mismatch')
                receiver = rpc.Receiver(private)
            bind = '0.0.0.0' if args.container else '127.0.0.1'
            server = GuildServer(args.directory, receiver, https_proxy=args.https_proxy)
            asyncio.run(server.serve(bind, args.port, resume_timers=args.resume_timers, outage_start=args.outage_start))
    except Problem as err:
        parser.exit(1, f'error: {err.hint}\n')
    except KeyboardInterrupt:
        parser.exit(130, f'{args.action} interrupted\n')
    except (OSError, sqlite3.Error, ValueError, OverflowError) as err:
        parser.exit(1, f'error: {err}\n')


if __name__ == '__main__':
    main()
