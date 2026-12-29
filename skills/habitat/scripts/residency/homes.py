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
from . import clock, delivery, harness, ledger, settings, store, worktrees


def commands(subs):
    listing = subs.add_parser('list', help='查看居民、交谈或模型').add_subparsers(dest='action', required=True)
    listing.add_parser('residents', help='列出本机居民，不打开私人物品')
    listing.add_parser('models', help='查询唤醒目录中已启用的模型，须指定 --home')
    settle = subs.add_parser('settle', help='安家，不开启会话或时钟')
    settle.add_argument('name', help='本机居民名，不是路径')
    deliver = subs.add_parser('deliver', help='投递私有邀请，不代为回应')
    deliver.add_argument('name', help='收信人的本机居民名')
    deliver.add_argument('file', type=Path, help='来源已核实的私有邀请文件')
    sessions = listing.add_parser('sessions', help='查看交谈短码和状态，不读消息')
    sessions.add_argument('name', nargs='?', help='本机居民名；指定 --home 时省略')
    subs.add_parser('install', help='为 --home 指定的已有住处安装 bin/habitat')
    sessions.add_argument('--session', metavar='CODE', help='只看这一段交谈')
    visit = subs.add_parser('visit', help='新开交谈，或用 --session 续聊。两者都可能产生模型费用')
    visit.add_argument('name', help='本机居民名')
    visit.add_argument('--workspace', help='本次工作目录的绝对路径。配合 --project 指定 worktree 位置，续聊须与原目录一致')
    start = visit.add_mutually_exclusive_group()
    start.add_argument('--project', metavar='REPO', help='本地 Git 仓库绝对路径；创建或复用这位居民的独立 worktree')
    start.add_argument('--session', metavar='CODE', help='从 list sessions 选交谈短码，消息从标准输入读')
    visit.add_argument('--mode', choices=MODES, default='prompt', help='prompt 继续空闲会话（默认）；交谈进行中用 steer 插话，或用 follow_up 排到本轮之后')
    visit.add_argument('--model', help='从 resident.toml 选择模型，只用于本次新会话')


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
    if argv in (['--help'], ['-h']):
        return ['--home', str(home), 'self', '--help']
    if not argv or argv == ['?'] or (argv[0].startswith('⟬') and argv[0].endswith('⟭')):
        if not argv or argv == ['?'] or argv[0].startswith(('⟬C0', '⟬Q0', '⟬W', '⟬T', '⟬N')):
            return ['--home', str(home), 'self', 'open', *argv]
        entry = home / 'bin/yonder'
        if not entry.is_file():
            raise ValueError('此原件需要家里的 Yonder。')
        worker = settings.yonder() / 'scripts/run.py'
        os.execv(sys.executable, [sys.executable, '-I', '-B', worker, '--resident-entry', entry, *argv])
    if argv[:1] != ['self']:
        raise ValueError("请用家里的 bin/habitat '?' 看短码，或用 bin/habitat --help 查居民用法。")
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
        if args.project is not None:
            cwd = worktrees.prepare(paths, args.project, args.workspace)
        else:
            work = args.workspace if args.workspace is not None else destination.directory
            cwd = paths.home if work in (None, str(paths.home)) else settings.workspace(paths, work)
        state, code = destination.visit(cwd, message)
    print(f'{state} {code}' if code else state)
    return int(state != 'accepted')
