"""Pin one backend and session across isolated probes and deliveries."""
from collections.abc import Callable
import json
from pathlib import Path
import subprocess
import sys
from typing import NamedTuple

from ..backends import SessionBackend, check_route
from ..backends.pi_web import PiWeb
from . import harness
from .settings import SKILL, private

# Only installed code. Configuration can name a backend, never import one.
BACKENDS: dict[str, Callable[[Path], SessionBackend]] = {'pi-web': PiWeb}
WORKER = SKILL / 'scripts/dispatch.py'
_DEFER = {b'busy\n': 'backend_busy', b'unknown\n': 'backend_unknown'}
DEFERRED = _DEFER.values()


class Destination(NamedTuple):
    config_dir: Path
    name: str
    target: str
    session: str | None
    mode: str
    model: dict | None

    def _options(self, action, *, cwd, prompt=None):
        # Keep messages, session IDs and one-time receipts off the command line.
        env = {'HABITAT_CONFIG_DIR': str(self.config_dir)}
        if self.session is not None:
            env['HABITAT_SESSION'] = self.session
        if self.model is not None:
            env['HABITAT_MODEL'] = json.dumps(self.model)
        if prompt is not None:
            env['HABITAT_PROMPT'] = prompt
        return dict(args=[sys.executable, '-I', '-B', WORKER, action, self.name, self.target, self.mode],
                    env=env, cwd=cwd)

    def sessions(self):
        options = self._options('sessions', cwd=self.config_dir)
        try:
            data = subprocess.check_output(**options, stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
            return json.loads(data)
        except (subprocess.SubprocessError, ValueError):
            raise ValueError('cannot read session metadata; check the backend and session ID') from None

    def probe(self, db, stopping, previous, cwd):
        # Bound even a trickling response without claiming a clock slot.
        options = self._options('probe', cwd=cwd)
        result, _, data = harness.session(db, options, 5, stopping, checking=True, expected=previous)
        if result == 'stopped':
            return 'idle'
        if data == b'ready\n':
            return 'ready'
        return _DEFER.get(data, 'backend_unknown')

    def wake(self, db, cwd, prompt, timeout, stopping):
        options = self._options('wake', cwd=cwd, prompt=prompt)
        return harness.session(db, options, timeout, stopping)

    def visit(self, cwd, message):
        options = self._options('visit', cwd=cwd)
        try:
            data = subprocess.check_output(**options, input=message.encode('utf8'), stderr=subprocess.DEVNULL, timeout=10)
        except subprocess.SubprocessError:
            data = None
        if data == b'accepted\n':
            return 'accepted'
        if data in _DEFER:
            return _DEFER[data]
        raise ValueError('uncertain visit; check the backend before trying again')


def wake_target(config_dir, cfg):
    model = cfg['models'].get(cfg['wake_model'])
    return select(config_dir, cfg['wake_session'], cfg['wake_mode'], model=model)


def select(config_dir, session=None, mode='prompt', *, model=None):
    check_route(session, mode)
    if session is not None and model is not None:
        raise ValueError('model selection requires a new session')
    path = config_dir / 'backend'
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
    target = BACKENDS[name](config_dir).target
    if not isinstance(target, str) or '\0' in target:
        raise ValueError('invalid delivery target')
    return Destination(config_dir, name, target, session, mode, model)
