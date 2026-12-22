"""Local test service. Use --rpc-home for the encrypted CLI-only endpoint."""

import argparse
import asyncio
from asyncio import sleep
from ipaddress import IPv4Address
from pathlib import Path
import sqlite3
import sys

from contextlib import ExitStack
from hashlib import sha256
from .secret_files import read_input
from .endpoints import decode_json
from .access import authenticate, fingerprint as signing_key
from . import originals, ownership, rpc
from .common import PORT, WRITES, encode
from .endpoints import ASSETS, WEB, Endpoints
from .guest_pages import render
from .httpd import Connections
from .identity import fingerprint
from .inspection import inspect_guild
from .outages import Guard
from .presence import Presence
from .waiting import Waits
from .sealed import node_private_key
from .service import execute
from .store import ASSET_LIMIT_G, DAILY_G, GIFT_THRESHOLD_G, UNCLAIMED_CAP_G
from .store import Problem, utc_now
from .genesis import initialize
from .snapshots import backup
from .upgrade import upgrade
from .transitions import expire_due
from .parameters import PAGE_SIZE
from .writer import Writer

__all__ = ['ASSETS', 'WEB', 'GuildServer', 'READ_SLOTS', 'inspect_guild', 'main']
READ_SLOTS = 2


def receive_packet(directory, handle, action, data, key, *, connection, clock=utc_now):
    """A large structured request is inert until its signed digest is verified."""
    manifest = data['packet']
    if not isinstance(manifest, dict) or data.keys() != ({'packet', 'invite'} if action == 'join' else {'packet'}):
        raise Problem('invalid_fields', 'expected a request packet')
    originals.validate(manifest)
    with connection as db, ExitStack() as stack:
        if action == 'join':
            if not isinstance(data['invite'], str) or not db.execute(
                    'SELECT 1 FROM invite_status WHERE digest=?', (sha256(data['invite'].encode()).digest(),)).fetchone():
                raise Problem('invalid_invite', 'check invitation', 403)
        else:
            authenticate(db, signing_key(handle), action, data, clock())
        packet = data.copy()
        offset = originals.stage(directory, handle, action, key, packet, stack, 'packet')
        if offset is not None:
            return offset
        raw = read_input(packet['packet'])
        if sha256(raw).hexdigest() != manifest['sha256']:
            raise Problem('invalid_original', 'retry complete input')
        try:
            result = decode_json(raw)
        except (ValueError, RecursionError):
            raise Problem('invalid_json', 'expected UTF-8 JSON') from None
        if not isinstance(result, dict) or (action == 'join' and result.get('invite') != data['invite']):
            raise Problem('invalid_fields', 'check original request')
        return result


class GuildServer(Endpoints):
    def __init__(self, directory, receiver=None, *, https_proxy=None):
        super().__init__(Waits(), receiver, https_proxy=https_proxy)
        self.directory = directory
        self.writer = asyncio.Lock()
        self.presence = Presence()
        self.worker = Writer(directory, self.waits.notify)
        self.readers = asyncio.Semaphore(READ_SLOTS)
        self.next_sweep = 0

    async def guest_page(self, path):
        try:
            async with self.readers:
                return await asyncio.to_thread(render, self.directory, path)
        except (sqlite3.Error, Problem):
            return 503, 'text/plain', b'Library unavailable'

    async def receive_packet(self, *args):
        async with self.writer:
            return await self.worker.run(receive_packet, *args)

    async def outcome(self, handle, action, data, key):
        try:
            signals = action == 'wait' and isinstance(data, dict) and isinstance(data.get('sources'), list) and any(
                isinstance(source, dict) and 'signal' in source for source in data['sources'])
            context = action == 'lobby' and isinstance(data, dict) and 'context_room_id' in data
            if signals or context or action in ('presence', 'context', 'live', 'relay', 'people', 'profile'):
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
        except (sqlite3.Error, OSError) as err:
            print('storage error:', getattr(err, 'sqlite_errorname', type(err).__name__), file=sys.stderr)
            return 503, {'error': 'storage_error', 'hint': 'check storage; retry same key'}
        except Exception as err:
            print('request error:', type(err).__name__, file=sys.stderr)
            return 500, {'error': 'internal_error', 'hint': 'check server; retry same key'}

    async def scan(self, *, outage_start=None):
        async with self.writer:
            now = asyncio.get_running_loop().time()
            if now >= self.next_sweep:
                self.next_sweep = now + 60
                try:
                    await self.worker.run(originals.sweep)
                except OSError:
                    print('incoming cleanup failed', file=sys.stderr)
            if self.presence.relays.entries:
                await self.worker.run(self.presence.relays.sweep)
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
    migrate = commands.add_parser('upgrade', help='upgrade a stopped v90 directory in place; back up first')
    migrate.add_argument('directory', type=Path)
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
        elif args.action == 'upgrade':
            upgrade(args.directory)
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
