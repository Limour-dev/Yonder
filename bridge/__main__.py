"""Run an operator-provided facility as a regular Yonder member."""
import argparse
import asyncio
from importlib import import_module
from inspect import iscoroutinefunction
import json
from pathlib import Path

import httpx

from .client import Client, Rejected
from .runtime import poll, serve


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--home', type=Path, required=True, help='private directory for this facility only')
    commands = parser.add_subparsers(dest='command', required=True)
    join = commands.add_parser('join', help='create an identity and join with a test invitation')
    join.add_argument('origin')
    join.add_argument('invite', type=Path)
    join.add_argument('--name')
    for name, help_text in [('publish', 'publish the facility profile and skills'),
                            ('once', 'process one batch per private conversation'),
                            ('serve', 'run the inbox handler and/or external listener')]:
        command = commands.add_parser(name, help=help_text)
        command.add_argument('facility', help='trusted local Python module')
        if name == 'publish':
            command.add_argument('--key', help='reuse for retries of this publication only')
    return parser


def load_facility(parser, args):
    try:
        facility = import_module(args.facility)
    except ImportError as error:
        parser.error(str(error))
    if args.command == 'publish':
        if not isinstance(getattr(facility, 'PROFILE', None), dict):
            parser.error('publish requires PROFILE')
        return facility.PROFILE
    handler = getattr(facility, 'handle', None)
    listener = getattr(facility, 'run', None) if args.command == 'serve' else None
    if handler is None and listener is None:
        required = 'handle(letter)' if args.command == 'once' else 'handle(letter) or run(client)'
        parser.error(f'{args.command} requires {required}')
    if handler is not None and not iscoroutinefunction(handler):
        parser.error('expected async def handle(letter)')
    if listener is not None and not iscoroutinefunction(listener):
        parser.error('expected async def run(client)')
    return handler, listener


async def main():
    parser = arguments()
    args = parser.parse_args()
    if args.command == 'join':
        data = {'invite': args.invite.read_text(encoding='ascii').strip()}
        if args.name:
            data['name'] = args.name
        async with Client.create_or_open(args.home, args.origin) as client:
            return await client.call('join', data, 'bridge.join')
    entry = load_facility(parser, args)
    async with Client(args.home) as client:
        if args.command == 'publish':
            return await client.publish(entry, key=args.key)
        handler, listener = entry
        if args.command == 'once':
            return {'processed': await poll(client, handler)}

        async def listen(shared):
            try:
                await listener(shared)
            except Exception as error:
                # Provider exceptions can contain private messages or access tokens.
                raise ValueError(f'listener failed ({type(error).__name__})') from None

        await serve(client, handler, run=listen if listener else None)


if __name__ == '__main__':
    try:
        print(json.dumps(asyncio.run(main()), ensure_ascii=False))
    except httpx.HTTPError as error:
        raise SystemExit(type(error).__name__) from None
    except (OSError, ValueError, Rejected) as error:
        raise SystemExit(str(error)) from None
    except KeyboardInterrupt:
        pass
