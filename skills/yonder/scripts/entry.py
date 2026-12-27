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
    parser = argparse.ArgumentParser(prog='yonder install', description=__doc__, allow_abbrev=False)
    target = parser.add_mutually_exclusive_group()
    target.add_argument('home', nargs='?', type=Path, help='existing resident home; omit for ./.yonder')
    target.add_argument('--member', type=Path, help='existing single-member directory')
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
