"""Run an operator-provided facility as a regular Yonder member."""
import argparse
import asyncio
from contextlib import AsyncExitStack
from importlib import import_module
from inspect import iscoroutinefunction
import json
import os
from pathlib import Path
import sys

import httpx

from .client import Client, Rejected
from .runtime import poll, serve


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--home', type=Path, action='append', required=not os.getenv('BRIDGE_HOME'),
                        help='private identity directory; repeat for multiple guilds (default: BRIDGE_HOME)')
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
            command.add_argument('--key', help='write directly with this retry key instead of comparing profiles')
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
    homes = args.home or [Path(os.environ['BRIDGE_HOME'])]
    if args.command == 'join':
        if len(homes) != 1:
            parser.error('join requires exactly one --home')
        data = {'invite': args.invite.read_text(encoding='ascii').strip()}
        if args.name:
            data['name'] = args.name
        async with Client.create_or_open(homes[0], args.origin) as client:
            return await client.call('join', data, 'bridge.join')

    entry = load_facility(parser, args)
    async with AsyncExitStack() as stack:
        clients = [await stack.enter_async_context(Client(home)) for home in homes]
        if len(clients) == 1:
            return await run_facility(clients[0], args, entry)
        origins = [client.origin for client in clients]
        if len(set(origins)) != len(origins):
            parser.error('select each guild origin only once')

        async def run_guild(client):
            try:
                return await run_facility(client, args, entry)
            except Exception as error:
                # Report a stopped guild immediately, even if another serves indefinitely.
                print(f'{client.origin}: {type(error).__name__}', file=sys.stderr)
                raise

        results = await asyncio.gather(*(run_guild(c) for c in clients), return_exceptions=True)
        for result in results:
            if isinstance(result, BaseException):
                raise result
        return dict(zip(origins, results))


async def run_facility(client, args, entry):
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
