"""A home belongs to one resident. Only resident/ belongs to the host."""
from contextlib import closing
import sqlite3
import subprocess
import time

from . import clock, harness, life, settings


def commands(subs):
    subs.add_parser('residents', help='list local residents without opening their belongings')
    settle = subs.add_parser('settle', help='make a private home without starting a session or clock')
    settle.add_argument('name')
    visit = subs.add_parser('visit', help='invite a resident to a fresh local pi-web conversation')
    visit.add_argument('name')
    visit.add_argument('--workspace', help='authorized absolute project directory for this visit only')


def local_name(name):
    return name.isprintable() and bool(name.strip()) and '/' not in name and name not in ('.', '..')


def check(home):
    settings.private(home, directory=True)
    settings.private(home / 'resident', directory=True)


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
        print(home)
        return 0
    try:
        check(home)
    except FileNotFoundError:
        raise ValueError('no such home; check habitat residents') from None
    return visit(settings.Paths(home, guild=False), args.workspace)


def visit(paths, workspace):
    root = paths.home / 'resident'
    work = paths.home if workspace is None else settings.workspace(paths, workspace)
    with clock.lock(root) as acquired:
        if not acquired:
            raise ValueError('busy')
        database = root / 'clock.db'
        if database.exists():
            settings.private(database)
            with closing(sqlite3.connect(database.as_uri() + '?mode=ro', uri=True)) as db:
                if life.get(db, 'plan', {}).get('quiet_until', 0) > time.time():
                    print('quiet')
                    return 1
        port = harness.pi_web_port(root)
        message = harness.greeting(paths, '有人来拜访你，想和你开始一次新的交谈。')
        options = harness.web_args(paths, '--visit', str(port), message, cwd=work)
        try:
            state = subprocess.check_output(**options, timeout=10, stderr=subprocess.DEVNULL).strip()
        except subprocess.SubprocessError:
            raise ValueError('uncertain visit; check pi-web before trying again') from None
    print(state.decode('ascii'))
    return int(state != b'accepted')
