"""Prepare a resident's checkout for a host-authorized visit, never for a wake."""
from hashlib import sha256
import os
from pathlib import Path
import subprocess
from urllib.parse import quote

from . import settings, store


def git(directory, *args):
    # Don't inherit a caller's repository, credentials, PATH or checkout hooks.
    env = dict(PATH=os.defpath, GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull,
               GIT_ALLOW_PROTOCOL='')
    try:
        result = subprocess.run(['git', '-c', 'core.hooksPath=/dev/null', *args],
                                cwd=directory, env=env, stdin=subprocess.DEVNULL, capture_output=True)
    except FileNotFoundError:
        raise ValueError('install Git to use --project') from None
    if result.returncode:
        raise ValueError(f'git {args[0]} failed; check the local checkout, branch and worktree registrations')
    return os.fsdecode(result.stdout)


def prepare(paths, project, workspace):
    repo = settings.workspace(paths, project)
    name = paths.home.name
    if workspace is None:
        workspace = str(repo.parent / 'worktrees' / repo.name / name)
    target = settings.workspace(paths, workspace, must_exist=False)
    if target.is_relative_to(repo) or repo.is_relative_to(target):
        raise ValueError('keep the worktree separate from the source checkout')

    common = repo / '.git'
    if (not common.is_dir() or common.is_symlink() or (common / 'worktrees').is_symlink()
            or git(repo, 'rev-parse', '--show-toplevel') != f'{repo}\n'):
        raise ValueError('use the root of a trusted main Git checkout for --project')

    creating = not target.exists()
    if creating:
        # Resident names can contain spaces, dots and other characters forbidden in refs.
        branch = 'habitat/' + quote(name).replace('.', '%2E').replace('~', '%7E')
        git(repo, 'worktree', 'add', '-b', branch, target, 'HEAD')

    pointer = target / '.git'
    if not pointer.is_file() or pointer.is_symlink():
        raise ValueError('expected a linked worktree; check git worktree list')
    admin = Path(git(target, 'rev-parse', '--absolute-git-dir').removesuffix('\n'))
    if (admin.parent != common / 'worktrees' or admin.is_symlink()
            or git(target, 'rev-parse', '--show-toplevel', '--path-format=absolute', '--git-common-dir')
            != f'{target}\n{common}\n'):
        raise ValueError('worktree belongs to a different checkout')
    backlink = admin / 'gitdir'
    if (backlink.is_symlink() or not backlink.is_file()
            or (admin / os.fsdecode(backlink.read_bytes()).removesuffix('\n')).resolve() != pointer):
        raise ValueError('worktree registration mismatch; check git worktree list')

    # Bind only our own creation, outside the checkout. A branch name is not
    # evidence of ownership, even if it happens to be the initial name.
    with store.open_home(paths.home / 'resident', readonly=True) as db:
        identity = store.identity(db)
    binding = sha256(os.fsencode(f'{identity}\0{admin}\0{target}')).hexdigest().encode()
    marker = admin / 'habitat'
    if creating:
        with marker.open('xb') as stream:
            stream.write(binding)
    if marker.is_symlink() or not marker.is_file() or marker.read_bytes() != binding:
        raise ValueError('expected this resident’s worktree; check git worktree list')
    return target
