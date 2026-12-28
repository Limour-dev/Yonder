"""The host provides bin/ and manages resident/ without opening other belongings."""
from contextlib import nullcontext
import json
import os
from pathlib import Path
import shlex
import sys
from tempfile import NamedTemporaryFile
import time

from ..backends import MODES
from . import clock, delivery, harness, ledger, settings, store


def commands(subs):
    listing = subs.add_parser('list', help='list residents, sessions or models').add_subparsers(dest='action', required=True)
    listing.add_parser('residents', help='list local residents without opening their belongings')
    listing.add_parser('models', help='show enabled models for the current wake directory (host only)')
    settle = subs.add_parser('settle', help='make a private home without starting a session or clock')
    settle.add_argument('name')
    deliver = subs.add_parser('deliver', help='deliver a trusted private invitation, without accepting it')
    deliver.add_argument('name')
    deliver.add_argument('file', type=Path)
    sessions = listing.add_parser('sessions', help='list conversation codes and metadata, not messages')
    sessions.add_argument('name', nargs='?', help='omit with --home')
    subs.add_parser('install', help='install bin/habitat for an existing --home')
    sessions.add_argument('--session', metavar='CODE', help='show only this conversation')
    visit = subs.add_parser('visit', help='start a new conversation, or use --session to send a message from stdin; either may incur model charges')
    visit.add_argument('name')
    visit.add_argument('--workspace', help='authorized absolute project directory for this visit only')
    visit.add_argument('--session', metavar='CODE', help='use a code from list sessions and read a message from stdin')
    visit.add_argument('--mode', choices=MODES, default='prompt', help='prompt continues an idle session (default); steer adds a message during a running turn; follow_up queues a message after it')
    visit.add_argument('--model', help='named model from resident.toml for this new session only')


def local_name(name):
    return name.isprintable() and bool(name.strip()) and '/' not in name and name not in ('.', '..')


def check(home):
    settings.private(home, directory=True)
    settings.private(home / 'resident', directory=True)


def install(home):
    if home.resolve(strict=True) != home:
        raise ValueError('use a canonical home path')
    settings.private(home, directory=True)
    folder = home / 'bin'
    folder.mkdir(mode=0o700, exist_ok=True)
    settings.private(folder, directory=True)
    command = shlex.join([sys.executable, '-I', '-B', str(settings.SKILL / 'scripts/run.py'), '--self-entry'])
    with NamedTemporaryFile(mode='w', encoding='utf8', dir=folder) as script:
        script.write(f'#!/bin/sh\nexec {command} "$0" "$@"\n')
        script.flush()
        os.fchmod(script.fileno(), 0o500)
        os.link(script.name, folder / 'habitat')


def self_command(entry, argv):
    path = Path(entry).absolute()
    home = path.parent.parent
    if path != home / 'bin/habitat' or path.resolve(strict=True) != path:
        raise ValueError('use the original bin/habitat, not a link')
    settings.private(path.parent, directory=True)
    if not argv or argv == ['?'] or (argv[0].startswith('⟬') and argv[0].endswith('⟭')):
        if not argv or argv == ['?'] or argv[0].startswith(('⟬C0', '⟬Q0', '⟬W', '⟬T', '⟬N')):
            return ['--home', str(home), 'self', 'open', *argv]
        entry = home / 'bin/yonder'
        if not entry.is_file():
            raise ValueError('此原件需要家里的 Yonder。')
        worker = settings.yonder() / 'scripts/run.py'
        os.execv(sys.executable, [sys.executable, '-I', '-B', worker, '--resident-entry', entry, *argv])
    if argv[:1] != ['self']:
        raise ValueError('use habitat self conditions or habitat self --help')
    return ['--home', str(home), *argv]


def run(args):
    base = settings.homes()
    if args.action != 'residents' and not local_name(args.name):
        raise ValueError('use a local name, not a path')
    if args.action == 'settle':
        base.mkdir(mode=0o700, exist_ok=True)
    try:
        settings.private(base, directory=True)
    except FileNotFoundError:
        if args.action == 'residents':
            return 0
        raise ValueError('no local residents yet') from None
    if args.action == 'residents':
        for home in sorted(base.iterdir()):
            if not local_name(home.name):
                continue
            try:
                check(home)
            except (OSError, ValueError):
                continue
            print(home.name)
        return 0
    home = base / args.name
    if args.action == 'settle':
        try:
            home.mkdir(mode=0o700)
        except FileExistsError:
            raise ValueError('name already taken; do not overwrite or adopt an existing home') from None
        (home / 'resident').mkdir(mode=0o700)
        store.create(home / 'resident')
        install(home)
        print(home)
        return 0
    try:
        check(home)
    except FileNotFoundError:
        raise ValueError('no such home; check habitat list residents') from None
    if args.action == 'deliver':
        result = harness.query(home, 'deliver', file=str(args.file.absolute()))
        print('邀请 ' + result['code'])
        if result['new']:
            with store.open_home(home / 'resident') as db, db:
                db.execute('CREATE TABLE IF NOT EXISTS notices(code TEXT PRIMARY KEY)')
                db.execute('INSERT OR IGNORE INTO notices VALUES (?)', (result['code'],))
        return 0
    if args.action == 'sessions':
        return sessions(home, args.session)
    return visit(settings.Paths(home), args)


def sessions(home, session):
    items = delivery.select(home / 'resident', session).sessions()
    print(json.dumps(items, ensure_ascii=False))
    return 0


def visit(paths, args):
    root = paths.home / 'resident'
    model = None
    if args.model is not None:
        model = settings.config(root)['models'].get(args.model)
        if model is None:
            raise ValueError('choose a model from resident.toml')
    destination = delivery.select(root, args.session, args.mode, model=model)
    if args.session is None:
        message = harness.greeting(paths, '有人来拜访你，想和你聊聊。')
    else:
        message = sys.stdin.buffer.read().decode('utf8')
        if not message.strip():
            raise ValueError('provide a non-empty message on stdin')
    # A wake holds clock.lock for its entire turn. It must still be possible to
    # steer that turn, without opening a second one or changing the clock.
    with (clock.lock(root) if args.mode == 'prompt' else nullcontext(True)) as acquired:
        if not acquired:
            raise ValueError('busy')
        with store.open_home(root, readonly=True) as db:
            if max(store.get(db, 'plan', {}).get('quiet_until', 0), ledger.outlook(db).quiet) > time.time():
                print('quiet')
                return 1
        work = args.workspace if args.workspace is not None else destination.directory
        cwd = paths.home if work in (None, str(paths.home)) else settings.workspace(paths, work)
        state, code = destination.visit(cwd, message)
    print(f'{state} {code}' if code else state)
    return int(state != 'accepted')
