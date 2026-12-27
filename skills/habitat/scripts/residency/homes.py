"""The host provides bin/ and manages resident/ without opening other belongings."""
from contextlib import closing, nullcontext
import json
import os
from pathlib import Path
import shlex
import sqlite3
import sys
from tempfile import NamedTemporaryFile
import time

from ..backends import MODES
from . import clock, delivery, harness, life, settings


def commands(subs):
    subs.add_parser('residents', help='list local residents without opening their belongings')
    settle = subs.add_parser('settle', help='make a private home without starting a session or clock')
    settle.add_argument('name')
    sessions = subs.add_parser('sessions', help='show backend session metadata, not messages')
    sessions.add_argument('name', nargs='?', help='omit with --home or --member')
    subs.add_parser('install', help='install bin/habitat for an existing --home')
    sessions.add_argument('--session', help='show only this session')
    visit = subs.add_parser('visit', help='start a conversation or send stdin to a selected session')
    visit.add_argument('name')
    visit.add_argument('--workspace', help='authorized absolute project directory for this visit only')
    visit.add_argument('--session', help='existing session ID; read a message from stdin instead of opening a session')
    visit.add_argument('--mode', choices=MODES, default='prompt', help='delivery to an existing session')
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
        install(home)
        print(home)
        return 0
    try:
        check(home)
    except FileNotFoundError:
        raise ValueError('no such home; check habitat residents') from None
    if args.action == 'sessions':
        return sessions(home, args.session)
    return visit(settings.Paths(home, guild=False), args)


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
        message = harness.greeting(paths, '有人来拜访你，想和你开始一次新的交谈。')
    else:
        message = sys.stdin.buffer.read().decode('utf8')
        if not message.strip():
            raise ValueError('provide a non-empty message on stdin')
    # A wake holds clock.lock for its entire turn. It must still be possible to
    # steer that turn, without opening a second one or changing the clock.
    with (clock.lock(root) if args.mode == 'prompt' else nullcontext(True)) as acquired:
        if not acquired:
            raise ValueError('busy')
        database = root / 'clock.db'
        if database.exists():
            settings.private(database)
            with closing(sqlite3.connect(database.as_uri() + '?mode=ro', uri=True)) as db:
                if life.get(db, 'plan', {}).get('quiet_until', 0) > time.time():
                    print('quiet')
                    return 1
        work = args.workspace
        if args.session is not None and work is None:
            item, = destination.sessions()
            work = item['cwd']
        cwd = paths.home if work in (None, str(paths.home)) else settings.workspace(paths, work)
        state = destination.visit(cwd, message)
    print(state)
    return int(state != 'accepted')
