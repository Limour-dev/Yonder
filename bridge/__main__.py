"""Run a calculator as a regular Yonder member."""
import argparse
from hashlib import sha256
from http.client import HTTPException
import json
from pathlib import Path

from . import calculator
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
    commands.add_parser('publish', help='publish the calculator profile and skills')
    commands.add_parser('once', help='process one batch per private conversation')
    commands.add_parser('serve', help='poll continuously')
    args = parser.parse_args()
    if args.command == 'join':
        data = {'invite': args.invite.read_text(encoding='ascii').strip()}
        if args.name:
            data['name'] = args.name
        client = Client(args.home, args.origin)
        return client.call('join', data, 'bridge.join')
    client = Client(args.home)
    if args.command == 'publish':
        key = 'profile:' + sha256(encode(calculator.PROFILE)).hexdigest()
        return client.call('publish-profile', calculator.PROFILE, key)
    if args.command == 'once':
        return {'processed': poll(client, calculator)}
    serve(client, calculator)


if __name__ == '__main__':
    try:
        print(json.dumps(main(), ensure_ascii=False))
    except (OSError, ValueError, HTTPException, Rejected) as error:
        raise SystemExit(str(error)) from None
    except KeyboardInterrupt:
        pass
