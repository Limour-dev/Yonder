"""Local test service. Use --rpc-home for the encrypted CLI-only endpoint."""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import sqlite3
import sys
import time

from .common import MAX_BODY, PORT, encode, read_rpc_body, unique_fields
from .service import ACTIVE, execute, expire_due
from .store import Problem, backup, check_database, connect, initialize, utc_now

WEB = Path(__file__).with_name('web')
ASSETS = {
    '/': ('index.html', 'text/html; charset=utf-8'),
    '/app.js': ('app.js', 'text/javascript; charset=utf-8'),
    '/style.css': ('style.css', 'text/css; charset=utf-8'),
    '/horizon.svg': ('horizon.svg', 'image/svg+xml'),
}


class Handler(BaseHTTPRequestHandler):
    timeout = 10

    def log_message(self, *args):
        pass  # never log request lines, headers, bodies or tokens

    def local_request(self):
        # Plain HTTP is for local clients only.
        host = self.headers.get('Host', '')
        origins = self.headers.get_all('Origin', [])
        return (len(self.headers.get_all('Host', [])) == 1 and
                re.fullmatch(r'(127\.0\.0\.1|localhost)(:[0-9]{1,5})?', host) and
                (not origins or origins == ['http://' + host]))

    def do_GET(self):
        if self.server.receiver is not None or not self.local_request():
            self.respond(403, 'text/plain', b'Use a local address')
        elif self.path not in ASSETS:
            self.respond(404, 'text/plain', b'Not found')
        else:
            filename, mime = ASSETS[self.path]
            self.respond(200, mime, (WEB / filename).read_bytes())

    def encrypted_post(self):
        from . import rpc
        receiver = self.server.receiver
        try:
            if 'Origin' in self.headers or self.path not in ('/rpc/challenge', '/rpc'):
                raise ValueError('invalid RPC')
            if self.path == '/rpc/challenge':
                read_rpc_body(self.headers, self.rfile, 0)
                challenge = receiver.challenge()
                if challenge is None:
                    return self.respond(503, 'application/octet-stream', b'')
                return self.respond(200, 'application/octet-stream', challenge)
            frame = read_rpc_body(self.headers, self.rfile, rpc.MAX_FRAME)
            reply_key, challenge, token, action, data, key = receiver.receive(frame)
        except (ValueError, RecursionError, TypeError, OSError):
            return self.respond(400, 'application/octet-stream', b'')
        status, result = self.outcome(execute, self.server.directory, token, action, data, key)
        self.respond(200, 'application/octet-stream', rpc.reply(reply_key, challenge, status, result))

    def dispatch(self):
        if not self.local_request():
            raise Problem('forbidden', 'use a local address and same origin', 403)
        if not self.path.startswith('/v1/'):
            raise Problem('not_found', 'use /v1/<action>', 404)
        if (self.headers.get_content_type() != 'application/json' or
                'Transfer-Encoding' in self.headers or
                len(self.headers.get_all('Content-Length', [])) != 1):
            raise Problem('invalid_request', 'send length-delimited JSON')
        try:
            size = int(self.headers['Content-Length'])
            if not 0 < size <= MAX_BODY:
                raise Problem('invalid_size', 'use 1..65536 bytes', 413)
            raw = self.rfile.read(size)
            if len(raw) != size:
                raise ValueError('short read')
            data = json.loads(raw.decode(), object_pairs_hook=unique_fields)
            encode(data)  # reject unpaired UTF-16 surrogates in escaped JSON
        except (ValueError, RecursionError):
            raise Problem('invalid_json', 'send valid UTF-8 JSON') from None
        auth = self.headers.get('Authorization', '')
        token = auth[7:] if auth.startswith('Bearer ') else ''
        return execute(self.server.directory, token, self.path[4:], data,
                       self.headers.get('Idempotency-Key', ''))

    def do_POST(self):
        if self.server.receiver is not None:
            return self.encrypted_post()
        status, result = self.outcome(self.dispatch)
        self.respond(status, 'application/json; charset=utf-8', encode(result))

    @staticmethod
    def outcome(operation, *args):
        try:
            return 200, operation(*args)
        except Problem as err:
            status, result = err.status, {'error': err.code, 'hint': err.hint}
        except sqlite3.Error as err:
            print('database error:', getattr(err, 'sqlite_errorname', 'unknown'), file=sys.stderr)
            status, result = 503, {'error': 'storage_error', 'hint': 'check storage; retry same key'}
        except Exception as err:
            print('request error:', type(err).__name__, file=sys.stderr)
            status, result = 500, {'error': 'internal_error', 'hint': 'check server; retry same key'}
        return status, result

    def respond(self, status, mime, body):
        try:
            self.send_response(status)
            self.send_header('Content-Type', mime)
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Referrer-Policy', 'same-origin')
            self.send_header('Content-Security-Policy', "default-src 'self'; object-src 'none'; "
                             "base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(body)
        except (ConnectionError, TimeoutError):
            pass  # client can replay the receipt


class GuildServer(ThreadingHTTPServer):
    receiver = None
    next_scan = 0

    def service_actions(self):
        if time.monotonic() >= self.next_scan:
            try:
                expire_due(self.directory)
            except sqlite3.Error as err:
                print('timer storage error:', getattr(err, 'sqlite_errorname', 'unknown'), file=sys.stderr)
            self.next_scan = time.monotonic() + 1


def inspect_guild(directory, *, clock=utc_now):
    """Report restart exposure without running the expiry scanner or opening a listener."""
    with connect(directory, readonly=True) as db:
        db.execute('BEGIN')
        identity = db.execute('SELECT node_id, guild_id FROM genesis').fetchone()
        now = clock()
        check_database(db)
        timers = db.execute(f'''
            SELECT count(*) AS active_count, min(deadline_at) AS earliest_deadline_at,
                   coalesce(sum(total_deposit_g), 0) AS active_deposit_g,
                   count(*) FILTER (WHERE deadline_at <= :now) AS due_count,
                   coalesce(sum(total_deposit_g) FILTER (WHERE deadline_at <= :now), 0) AS due_deposit_g
            FROM ({ACTIVE})''', {'now': now}).fetchone()
        auctions = db.execute('''SELECT count(*) active_count,min(closes_at) earliest_close_at,
                                        coalesce(sum(amount_g),0) escrow_g,
                                        count(*) FILTER (WHERE closes_at<=?) due_count
                                 FROM name_bids''', (now,)).fetchone()
        return dict(identity) | {'as_of': now, 'timers': dict(timers), 'auctions': dict(auctions)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action', required=True)
    init = commands.add_parser('init', help='create a NEW private directory and root.invite')
    init.add_argument('directory', type=Path)
    init.add_argument('--grant', required=True, type=int, help='test G issued once per registration')
    init.add_argument('--rare-name', action='append', default=[], help='reserve nickname for auction (repeatable)')
    inspect = commands.add_parser('inspect', help='check database and report timer exposure without settling')
    inspect.add_argument('directory', type=Path)
    serve = commands.add_parser('serve', help='serve an existing test guild')
    serve.add_argument('directory', type=Path)
    serve.add_argument('--port', type=int, default=PORT)
    serve.add_argument('--rpc-home', type=Path, help='encrypted RPC only; directory containing node mlkem768.key')
    serve.add_argument('--container', action='store_true',
                       help='bind all IPv4 inside an isolated container only; publish to loopback')
    serve.add_argument('--resume-timers', action='store_true',
                       help='confirm downtime counts for outstanding timed attempts and nickname auctions')
    save = commands.add_parser('backup', help='snapshot database into a NEW directory')
    save.add_argument('directory', type=Path)
    save.add_argument('target', type=Path)
    args = parser.parse_args()
    try:
        if args.action == 'init':
            initialize(args.directory, args.grant, rare_names=args.rare_name)
        elif args.action == 'inspect':
            sys.stdout.buffer.write(encode(inspect_guild(args.directory)) + b'\n')
        elif args.action == 'backup':
            backup(args.directory, args.target)
        else:
            with connect(args.directory) as db:
                if not args.resume_timers and (db.execute(ACTIVE + ' LIMIT 1').fetchone() or
                                               db.execute('SELECT 1 FROM name_bids LIMIT 1').fetchone()):
                    raise ValueError('timed attempts or auctions pending; run inspect and check clock and outage '
                                     'before --resume-timers (downtime counts, funds at risk)')
            bind = '0.0.0.0' if args.container else '127.0.0.1'
            with GuildServer((bind, args.port), Handler) as server:
                server.directory = args.directory
                if args.rpc_home is not None:
                    try:
                        from .rpc import Receiver
                        from .sealed import recipient
                    except ImportError:
                        parser.exit(1, 'install requirements-e2ee.txt for encrypted RPC\n')
                    server.receiver = Receiver(recipient(args.rpc_home))
                expire_due(args.directory)
                mode = 'encrypted RPC' if server.receiver else 'local plaintext'
                print(f'Yonder test only ({mode}): http://{bind}:{server.server_port}', flush=True)
                server.serve_forever()
    except KeyboardInterrupt:
        pass
    except (OSError, sqlite3.Error, ValueError, OverflowError) as err:
        parser.exit(1, f'error: {err}\n')


if __name__ == '__main__':
    main()
