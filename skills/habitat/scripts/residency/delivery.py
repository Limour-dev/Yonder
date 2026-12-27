"""One fresh conversation, independent of the host's clock and identity."""
from pathlib import Path
import subprocess
import sys
from typing import Literal, NamedTuple, Protocol

from .. import pi_web
from . import harness
from .settings import SKILL, private


class Backend(Protocol):
    def configure(self, root: Path) -> str:
        """Validate local files only. Return a stable, non-secret destination."""
        ...

    def probe(self, root: Path, target: str) -> Literal['ready', 'busy', 'unknown']:
        """Read-only. No prompt, session creation or model call."""
        ...

    def deliver(self, root: Path, target: str, *, cwd: Path, prompt: str, wait: bool) -> None:
        """Submit once. Return on confirmed acceptance or, if wait, turn completion.

        Raise on failure or uncertainty. Never reopen, retry or switch targets.
        """
        ...


# Only installed code. A resident's configuration can name a backend, not import one.
BACKENDS: dict[str, Backend] = {'pi-web': pi_web}
WORKER = SKILL / 'scripts/dispatch.py'
_DEFER = {b'busy\n': 'backend_busy', b'unknown\n': 'backend_unknown'}
DEFERRED = _DEFER.values()


class Destination(NamedTuple):
    root: Path
    name: str
    target: str

    def _options(self, action, *, cwd, prompt=None):
        # Neither prompt nor receipt belongs on the process command line.
        env = {'HABITAT_ROOT': str(self.root)}
        if prompt is not None:
            env['HABITAT_PROMPT'] = prompt
        return dict(args=[sys.executable, '-I', '-B', WORKER, action, self.name, self.target],
                    env=env, cwd=cwd)

    def probe(self, db, stopping, previous):
        # Bound even a trickling response without claiming a clock slot.
        options = self._options('probe', cwd=self.root)
        result, _, data = harness.session(db, options, 5, stopping, checking=True, expected=previous)
        if result == 'stopped':
            return 'idle'
        if data == b'ready\n':
            return 'ready'
        return _DEFER.get(data, 'backend_unknown')

    def wake(self, db, cwd, prompt, timeout, stopping):
        options = self._options('wake', cwd=cwd, prompt=prompt)
        return harness.session(db, options, timeout, stopping)

    def visit(self, cwd, prompt):
        options = self._options('visit', cwd=cwd, prompt=prompt)
        try:
            data = subprocess.check_output(**options, stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
        except subprocess.SubprocessError:
            data = None
        if data == b'accepted\n':
            return 'accepted'
        if data in _DEFER:
            return _DEFER[data]
        raise ValueError('uncertain visit; check the backend before trying again')


def select(root):
    path = root / 'backend'
    try:
        private(path)
    except FileNotFoundError:
        name = 'pi-web'
    else:
        name = path.read_text(encoding='utf8').strip()
    if name not in BACKENDS:
        raise ValueError('unknown delivery backend; check resident/backend')
    if not WORKER.is_file():
        raise ValueError('missing bundled dispatch.py')
    target = BACKENDS[name].configure(root)
    if not isinstance(target, str) or '\0' in target:
        raise ValueError('invalid delivery target')
    return Destination(root, name, target)
