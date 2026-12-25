"""Local test service. Use --rpc-home for the encrypted CLI-only endpoint."""

import argparse
import asyncio
from asyncio import sleep
from ipaddress import IPv4Address
from pathlib import Path
import socket
import sqlite3
import sys

import uvicorn

from . import outages, ownership, rpc
from .endpoints import Endpoints
from .common import PORT, encode
from .domains import OPERATIONS, Access
from .limits import connection_budget, memory_budget
from .guest_library import guest_query
from .identity import fingerprint
from .inspection import inspect_guild
from .relay import Relays
from .waiting import Waits
from .sealed import node_private_key
from .service import execute
from .store import ASSET_LIMIT_G, DAILY_G, GIFT_THRESHOLD_G, UNCLAIMED_CAP_G
from .store import Problem, utc_now
from .genesis import initialize
from .transitions import expire_due
from .writer import Writer

__all__ = ['GuildServer', 'READ_SLOTS', 'inspect_guild', 'main']
READ_SLOTS = 2


class GuildServer:
    def __init__(self, directory, receiver=None, *, https_proxy=None):
        self.connections = connection_budget(memory_budget())
        waits = Waits(self.connections)
        self.worker = Writer(directory, waits.notify)
        self.endpoints = Endpoints(waits, receiver, https_proxy=https_proxy, outcome=self.outcome,
                                   reader=self.worker.reader, directory=directory, guest_read=self.guest_read)
        from .api import create_app
        self.app = create_app(self.endpoints, encrypted=receiver is not None)
        self.directory = directory
        self.writer = asyncio.Lock()
        self.relays = Relays()
        self.readers = asyncio.Semaphore(READ_SLOTS)
        self.scanner = None
        self.last_scan = None
        self.app.state.settlement_status = self.settlement_status

    def scanner_failure(self):
        # Never forward exception text from a failed settlement to logs or clients.
        error = None if self.scanner.cancelled() else self.scanner.exception()
        if self.worker.clock.frozen or (isinstance(error, Problem) and error.code == 'clock_error'):
            return Problem(*outages.CLOCK_ERROR)
        if isinstance(error, sqlite3.Error):
            return Problem('storage_error', 'settlement failed; check storage before restart', 503)
        return Problem('scanner_stopped', 'settlement scanner stopped; inspect before restart', 503)

    def settlement_status(self):
        # Observation must not sample/reset the guard, or polls could hide a stalled writer.
        if self.scanner is None:
            return 'starting'
        if self.scanner.done():
            return self.scanner_failure().code
        if self.worker.clock.frozen:
            return 'clock_error'
        if self.last_scan is None:
            return 'storage_error'
        if outages.monotonic() - self.last_scan > outages.MAX_GAP:
            return 'scanner_stale'
        return 'ok'

    async def guest_read(self, action, data):
        try:
            async with self.readers:
                return await asyncio.to_thread(guest_query, self.directory, action, data)
        except (sqlite3.Error, OSError) as err:
            raise Problem('storage_error', 'library unavailable', 503) from err

    async def outcome(self, handle, action, data, key, *, source=None):
        try:
            if OPERATIONS[action].access in (Access.WRITE, Access.RELAY):
                async with self.writer:
                    if self.scanner is not None and self.scanner.done():
                        raise self.scanner_failure()
                    return await self.worker.run(execute, handle, action, data, key, relays=self.relays)
            async with self.readers:
                return await asyncio.to_thread(execute, self.directory, handle, action, data, key, source=source,
                                               connection=self.worker.reader() if OPERATIONS[action].reads_mail else None,
                                               notes=self.endpoints.waits.notes if not source else None)
        except Problem:
            raise
        except (sqlite3.Error, OSError, MemoryError):
            raise Problem('storage_error', 'check storage; retry same key', 503) from None
        except Exception as err:
            print('request error:', type(err).__name__, file=sys.stderr)
            raise Problem('internal_error', 'check server; retry same key', 500) from None

    async def scan(self, *, outage_start=None):
        async with self.writer:
            self.endpoints.streams.expire_channels()
            self.endpoints.waits.notes.sweep()
            if self.relays.entries:
                await self.worker.dispatch(self.relays.sweep)
            started = outages.monotonic()
            if outage_start is None:
                batch = await self.worker.run(expire_due)
            else:
                batch = await self.worker.run(expire_due, outage_start=outage_start)
            self.last_scan = started
            return batch

    async def scan_periodically(self, more):
        while True:
            # Release the lock between batches and rejoin the writer queue.
            await sleep(0 if more else 1)
            try:
                more = (await self.scan()).more
            except sqlite3.Error as err:
                self.last_scan = None
                code = getattr(err, 'sqlite_errorcode', 0) & 0xff  # primary SQLite result code
                if code not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                    raise
                more = False
                print('timer storage busy; retrying', file=sys.stderr)

    async def supervise(self, http, listener, more):
        def stop_http(task):
            # Even an unexpected normal return or cancellation must end service.
            http.should_exit = True

        self.scanner = asyncio.create_task(self.scan_periodically(more))
        self.scanner.add_done_callback(stop_http)
        try:
            await http.serve(sockets=[listener])
        finally:
            stopping = self.scanner.cancel()
            await asyncio.gather(self.scanner, return_exceptions=True)
            if not (stopping and self.scanner.cancelled()):
                raise self.scanner_failure()

    async def serve(self, bind, port, *, resume_timers=False, outage_start=None):
        with ownership.exclusive(self.directory):
            await self._serve(bind, port, resume_timers, outage_start)

    async def _serve(self, bind, port, resume_timers, outage_start):
        # Check the actual recovery directory before binding or running any settlement.
        clock = outages.Guard(utc_now(), preparing=True)
        report = await asyncio.to_thread(inspect_guild, self.directory, clock=clock)
        clock()
        ownership.require_active(self.directory, report)
        timers = ('timers', 'waiting_timers', 'reviews', 'arbitration_timers', 'bounty_timers')
        if (any(report[key]['active_count'] for key in timers) or resume_timers or outage_start is not None) and not (
                resume_timers and outage_start):
            raise ValueError('verify clock and interruption before --resume-timers --outage-start UTC')
        if report['as_of'] < report['outages']['clock_floor']:
            raise ValueError('clock precedes last event or resumption')
        await asyncio.to_thread(self.app.openapi)
        config = uvicorn.Config(self.app, proxy_headers=False, access_log=False, ws='none',
                                limit_concurrency=self.connections, timeout_keep_alive=5, timeout_graceful_shutdown=30)
        with socket.socket() as listener:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind((bind, port))  # Fail before advancing timers if another process owns this address.
            clock.start()
            self.worker.clock = clock
            try:
                batch = await self.scan(outage_start=outage_start)
                listener.listen(config.backlog)
                mode = 'encrypted RPC' if self.endpoints.receiver else 'HTTP'
                print(f'Yonder ({mode}): http://{bind}:{listener.getsockname()[1]}', flush=True)
                await self.supervise(uvicorn.Server(config), listener, batch.more)
            finally:
                await asyncio.to_thread(self.worker.shutdown)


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
