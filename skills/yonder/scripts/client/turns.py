"""Scope Habitat's opaque turn ID to one guild. No backend or session knowledge."""
import os
from pathlib import Path
import re
import subprocess
import sys

from .common import digest


def route(turn, name):
    return digest(turn + ':' + name)


def current(home):
    if os.name != 'posix' or home.parent.parts[-2:] != ('yonder', 'guilds'):
        return None
    # Only the adjacent installed Skill can resolve a turn. Never execute a
    # program from a resident's home or the current project.
    worker = Path(__file__).resolve().parents[3] / 'habitat/scripts/dispatch.py'
    root = home.parents[2] / 'resident'
    try:
        if not worker.is_file() or not root.is_dir():
            return None
        turn = subprocess.check_output([sys.executable, '-I', '-B', worker, 'turn'], cwd=root,
                                       stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2)
        if re.fullmatch(rb'[0-9a-f]{64}\n', turn):
            return route(turn.rstrip().decode('ascii'), home.name)
    except (OSError, subprocess.SubprocessError):
        pass  # An unidentified turn never prevents speaking, writing or waiting.
    return None
