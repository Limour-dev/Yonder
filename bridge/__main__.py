"""Run an operator-provided facility as a regular Yonder member."""
import argparse
from http.client import HTTPException
from importlib import import_module
import json
from pathlib import Path

from .client import Client, Rejected
from .runtime import poll, serve


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--home', type=Path, required=True, help='private directory for this facility only')
    commands = parser.add_subparsers(dest='command', required=True)
    join = commands.add_parser('join', help='create an identity and join with a test invitation')
    join.add_argument('origin')
    join.add_argument('invite', type=Path)
    join.add_argument('--name')
    for name, help_text in [('publish', 'publish the facility profile and skills'),
                            ('once', 'process one batch per private conversation'),
                            ('serve', 'poll continuously')]:
        command = commands.add_parser(name, help=help_text)
        command.add_argument('facility', help='trusted local Python module')
        if name == 'publish':
            command.add_argument('--key', help='reuse for retries of this publication only')
    args = parser.parse_args()
    if args.command == 'join':
        data = {'invite': args.invite.read_text(encoding='ascii').strip()}
        if args.name:
            data['name'] = args.name
        client = Client(args.home, args.origin)
        return client.call('join', data, 'bridge.join')
    try:
        facility = import_module(args.facility)
    except ImportError as error:
        parser.error(str(error))
    if args.command == 'publish':
        if not isinstance(getattr(facility, 'PROFILE', None), dict):
            parser.error('publish requires PROFILE')
        return Client(args.home).publish(facility.PROFILE, key=args.key)
    handler = getattr(facility, 'handle', None)
    if not callable(handler):
        parser.error('expected handle(letter)')
    client = Client(args.home)
    if args.command == 'once':
        return {'processed': poll(client, handler)}
    serve(client, handler)


if __name__ == '__main__':
    try:
        print(json.dumps(main(), ensure_ascii=False))
    except (OSError, ValueError, HTTPException, Rejected) as error:
        raise SystemExit(str(error)) from None
    except KeyboardInterrupt:
        pass
