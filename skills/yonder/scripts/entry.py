"""Install a local, relocatable entry without copying the shared Skill or any secrets."""
import argparse
import os
from pathlib import Path
import shlex
import stat
import sys
from tempfile import NamedTemporaryFile

from .client.secret_files import check_layout


def private(path):
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
        raise ValueError(f'expected an owned private directory (0700), not a link: {path}')


def binding(entry, resident):
    base = entry.parent.parent
    if entry != base / 'bin/yonder' or entry.resolve(strict=True) != entry:
        raise ValueError('use the original bin/yonder, not a link')
    private(base)
    private(entry.parent)
    if resident:
        private(base / 'yonder')
        return dict(resident=base / 'yonder')
    return dict(home=base)


def install(argv):
    parser = argparse.ArgumentParser(prog='yonder install', allow_abbrev=False,
                                     description='宿主为居民安装入口，不复制凭据，不注册身份。目录须为私有绝对路径，不用链接。')
    target = parser.add_mutually_exclusive_group()
    target.add_argument('home', nargs='?', type=Path, help='已有的家。省略则在当前专用目录安装单成员入口 ./.yonder/bin/yonder')
    target.add_argument('--member', type=Path, help='已有的单成员目录')
    args = parser.parse_args(argv)
    base = args.home or args.member
    if base is None:
        base = Path.cwd() / '.yonder'
        base.mkdir(mode=0o700, exist_ok=True)
    if not base.is_absolute() or base.resolve(strict=True) != base:
        parser.error('use an absolute directory without links')
    private(base)
    resident = args.home is not None
    state = base / 'yonder' if resident else base
    if resident:
        state.mkdir(mode=0o700, exist_ok=True)
        private(state)
    check_layout(state, resident=resident)
    folder = base / 'bin'
    folder.mkdir(mode=0o700, exist_ok=True)
    private(folder)
    entry = folder / 'yonder'
    flag = '--resident-entry' if resident else '--member-entry'
    command = shlex.join([sys.executable, '-I', '-B', str(Path(__file__).with_name('run.py')), flag])
    with NamedTemporaryFile(mode='w', encoding='utf8', dir=folder) as script:
        script.write(f'#!/bin/sh\nexec {command} "$0" "$@"\n')
        script.flush()
        os.fchmod(script.fileno(), 0o500)
        os.link(script.name, entry)  # Never follow or replace an existing entry.
    print(entry)
