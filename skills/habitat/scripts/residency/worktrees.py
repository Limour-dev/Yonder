"""Prepare a resident's checkout for a host-authorized visit, never for a wake."""
import os
import subprocess
from urllib.parse import quote

from . import settings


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

    # Resident names can contain spaces, dots and other characters forbidden in refs.
    branch = 'habitat/' + quote(name).replace('.', '%2E').replace('~', '%7E')
    if not target.exists():
        git(repo, 'worktree', 'add', '-b', branch, target, 'HEAD')

    # An existing directory alone is not a binding. Verify both directions without
    # checking out a branch, resetting files or taking over another working tree.
    records = git(repo, 'worktree', 'list', '--porcelain', '-z').split('\0\0')
    registered = any(row.startswith(f'worktree {target}\0') and f'branch refs/heads/{branch}' in row.split('\0')
                     for row in records)
    if (not registered or not (target / '.git').is_file() or (target / '.git').is_symlink()
            or git(target, 'rev-parse', '--show-toplevel', '--path-format=absolute', '--git-common-dir',
                   '--symbolic-full-name', 'HEAD') != f'{target}\n{common}\nrefs/heads/{branch}\n'):
        raise ValueError(f'expected the registered worktree for {branch}; check git worktree list')
    return target
