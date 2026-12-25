"""Run an operator-provided facility as a regular Yonder member."""
import argparse
from hashlib import sha256
from http.client import HTTPException
from importlib import import_module
import json
from pathlib import Path

from .client import Client, Rejected, encode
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
        command.add_argument('facility', help='trusted local Python module providing PROFILE, MANIFEST and invoke')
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
    if not (isinstance(getattr(facility, 'PROFILE', None), dict) and
            isinstance(getattr(facility, 'MANIFEST', None), dict) and callable(getattr(facility, 'invoke', None))):
        parser.error('facility must provide PROFILE, MANIFEST and invoke(operation, arguments)')
    client = Client(args.home)
    if args.command == 'publish':
        key = 'profile:' + sha256(encode(facility.PROFILE)).hexdigest()
        return client.call('publish-profile', facility.PROFILE, key)
    if args.command == 'once':
        return {'processed': poll(client, facility)}
    serve(client, facility)


if __name__ == '__main__':
    try:
        print(json.dumps(main(), ensure_ascii=False))
    except (OSError, ValueError, HTTPException, Rejected) as error:
        raise SystemExit(str(error)) from None
    except KeyboardInterrupt:
        pass
