"""Loopback only. Use an authenticated SSH tunnel for a remote M1 client."""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sqlite3
import sys

from .common import MAX_BODY, PORT, encode
from .service import execute
from .store import Problem, backup, connect, initialize


def unique_fields(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError('duplicate JSON field')
    return obj


class Handler(BaseHTTPRequestHandler):
    timeout = 10

    def log_message(self, *args):
        pass  # never log request lines, headers, bodies or tokens

    def dispatch(self):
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
        try:
            status, result = 200, self.dispatch()
        except Problem as err:
            status, result = err.status, {'error': err.code, 'hint': err.hint}
        except sqlite3.Error as err:
            print('database error:', getattr(err, 'sqlite_errorname', 'unknown'), file=sys.stderr)
            status, result = 503, {'error': 'storage_error', 'hint': 'check storage; retry same key'}
        except Exception as err:
            print('request error:', type(err).__name__, file=sys.stderr)
            status, result = 500, {'error': 'internal_error', 'hint': 'check server; retry same key'}
        body = encode(result)
        try:
            self.send_response(status)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(body)
        except (ConnectionError, TimeoutError):
            pass  # client can replay the receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action', required=True)
    init = commands.add_parser('init', help='create a NEW private directory and root.invite')
    init.add_argument('directory', type=Path)
    init.add_argument('--grant', required=True, type=int, help='test G issued once per registration')
    serve = commands.add_parser('serve', help='serve an existing test guild')
    serve.add_argument('directory', type=Path)
    serve.add_argument('--port', type=int, default=PORT)
    save = commands.add_parser('backup', help='snapshot database into a NEW directory')
    save.add_argument('directory', type=Path)
    save.add_argument('target', type=Path)
    args = parser.parse_args()
    try:
        if args.action == 'init':
            initialize(args.directory, args.grant)
        elif args.action == 'backup':
            backup(args.directory, args.target)
        else:
            with connect(args.directory):
                pass  # fail closed before listening if uninitialized or incompatible
            with ThreadingHTTPServer(('127.0.0.1', args.port), Handler) as server:
                server.directory = args.directory
                print(f'M1 test only: http://127.0.0.1:{server.server_port}', flush=True)
                server.serve_forever()
    except KeyboardInterrupt:
        pass
    except (OSError, sqlite3.Error, ValueError, OverflowError) as err:
        parser.exit(1, f'error: {err}\n')


if __name__ == '__main__':
    main()
