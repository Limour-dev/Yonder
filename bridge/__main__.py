"""Run an operator-provided facility as a regular Yonder member."""
import argparse
import asyncio
from importlib import import_module
from inspect import iscoroutinefunction
import json
import os
from pathlib import Path
import sys

from .client import Client, Rejected, TransportError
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
    retention = commands.add_parser('set-dm-retention', help='set your own DM storage preference')
    retention.add_argument('mode', choices=('persistent', 'temporary'))
    retention.add_argument('--key')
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
        return facility
    handler = getattr(facility, 'handle', None)
    listener = getattr(facility, 'run', None) if args.command == 'serve' else None
    if handler is None and listener is None:
        required = 'handle(letter)' if args.command == 'once' else 'handle(letter) or run(client)'
        parser.error(f'{args.command} requires {required}')
    if handler is not None and not iscoroutinefunction(handler):
        parser.error('expected async def handle(letter)')
    if listener is not None and not iscoroutinefunction(listener):
        parser.error('expected async def run(client)')
    return facility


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

    facility = None if args.command == 'set-dm-retention' else load_facility(parser, args)
    if len(homes) == 1:
        async with Client(homes[0]) as client:
            return await run_facility(client, args, facility)

    # Check all destinations before starting any writes. Pools belong to individual jobs.
    clients = {}
    failures = []

    def failed(label, error):
        failures.append(label)
        print(f'{label}: {type(error).__name__}', file=sys.stderr)

    for home in homes:
        try:
            client = Client(home)
        except (OSError, ValueError) as error:
            failed(home, error)
            continue
        if client.origin in clients:
            parser.error('select each guild origin only once')
        clients[client.origin] = client

    async def run_guild(client):
        try:
            async with client:
                return await run_facility(client, args, facility)
        except Exception as error:
            # A sibling may serve indefinitely. Report now, without retaining the traceback.
            failed(client.origin, error)

    results = await asyncio.gather(*(run_guild(c) for c in clients.values()))
    if failures:
        raise ValueError(f'failed guilds: {len(failures)}')
    return dict(zip(clients, results))


async def run_facility(client, args, facility):
    if args.command == 'set-dm-retention':
        return await client.set_dm_retention(args.mode, key=args.key)
    if args.command == 'publish':
        return await client.publish(facility.PROFILE, key=args.key)
    handler = getattr(facility, 'handle', None)
    if args.command == 'once':
        return {'processed': await poll(client, handler)}

    listener = getattr(facility, 'run', None)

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
    except (OSError, ValueError, Rejected, TransportError) as error:
        raise SystemExit(str(error)) from None
    except KeyboardInterrupt:
        pass
