"""Pin one backend and session across isolated probes and deliveries."""
from collections.abc import Callable
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from typing import NamedTuple

from ..backends import SessionBackend, session_id
from ..backends.pi_web import PiWeb
from . import harness, references
from .settings import SKILL, check_route, private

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
    directory: str | None
    mode: str
    model: dict | None

    def _options(self, action, *, cwd, prompt=None, hearing=None):
        # Keep routing details, messages and one-time receipts off the command line.
        payload = dict(self._asdict(), config_dir=str(self.config_dir), message=prompt)
        if action in ('wake', 'visit') and (self.config_dir.parent / 'yonder/guilds.sqlite3').is_file():
            payload.update(client_home=os.environ.get('HOME'), hearing=hearing or {})
        return dict(args=[sys.executable, '-I', '-B', WORKER, action],
                    input=json.dumps(payload).encode(), env={}, cwd=cwd)

    def _code(self, db, sid, cwd):
        return references.intern(db, 'T', self.name, self.target, session_id(sid), str(cwd))

    def inspect(self, action, cwd):
        options = self._options(action, cwd=cwd)
        try:
            data = subprocess.check_output(**options, stderr=subprocess.DEVNULL, timeout=10)
            return json.loads(data)
        except (subprocess.SubprocessError, ValueError):
            raise ValueError(f'cannot read {action}; check backend availability, access and version') from None

    def sessions(self):
        items = self.inspect('sessions', self.config_dir)
        with references.book(self.config_dir, writing=True) as db:
            for item in items:
                sid = item.pop('id')
                if self.session is not None and (sid != self.session or item['cwd'] != self.directory):
                    raise ValueError('session changed; list again')
                item['code'] = self._code(db, sid, item['cwd'])
        return items

    def probe(self, db, stopping, previous, cwd):
        # Bound even a trickling response without claiming a clock slot.
        options = self._options('probe', cwd=cwd)
        result, _, data = harness.session(db, options, 5, stopping, checking=True, expected=previous)
        if result == 'stopped':
            return 'idle'
        if data == b'ready\n':
            return 'ready'
        return _DEFER.get(data, 'backend_unknown')

    def wake(self, db, cwd, prompt, timeout, stopping, *, hearing=None):
        options = self._options('wake', cwd=cwd, prompt=prompt, hearing=hearing)
        return harness.session(db, options, timeout, stopping)

    def visit(self, cwd, message):
        options = self._options('visit', cwd=cwd, prompt=message)
        try:
            data = subprocess.check_output(**options, stderr=subprocess.DEVNULL, timeout=10)
        except subprocess.SubprocessError:
            data = None
        if data in _DEFER:
            return _DEFER[data], None
        try:
            sid = session_id(json.loads(data)['accepted'])
        except (ValueError, KeyError, TypeError):
            raise ValueError('uncertain visit; check before trying again') from None
        try:
            with references.book(self.config_dir, writing=True) as db:
                return 'accepted', self._code(db, sid, cwd)
        except (ValueError, OSError, sqlite3.Error):
            raise ValueError('visit accepted; code unavailable, list sessions instead of resending') from None


def wake_route(paths, cfg):
    work = harness.wake_directory(paths, cfg)
    destination = wake_target(paths.home / 'resident', cfg)
    if destination.directory is not None and destination.directory != str(work):
        raise ValueError('workspace conflicts with wake_session; choose its original location or ask the host to change sessions')
    return destination, work


def wake_target(config_dir, cfg):
    model = cfg['models'].get(cfg['wake_model'])
    return select(config_dir, cfg['wake_session'], cfg['wake_mode'], model=model)


def configured_backend(config_dir):
    path = config_dir / 'backend'
    try:
        private(path)
    except FileNotFoundError:
        name = 'pi-web'
    else:
        name = path.read_text(encoding='utf8').strip()
    if name not in BACKENDS:
        raise ValueError('unknown delivery backend; check resident/backend')
    backend = BACKENDS[name](config_dir)
    if not isinstance(backend.target, str) or '\0' in backend.target:
        raise ValueError('invalid delivery target')
    return name, backend


def select(config_dir, session=None, mode='prompt', *, model=None):
    check_route(session, mode)
    if session is not None and model is not None:
        raise ValueError('model selection requires a new session')
    if not WORKER.is_file():
        raise ValueError('missing bundled dispatch.py')
    name, backend = configured_backend(config_dir)
    sid = directory = None
    if session is not None:
        sid, directory = references.lookup(config_dir, session, 'T', name, backend.target)
        session_id(sid)
        if not isinstance(directory, str) or not Path(directory).is_absolute():
            raise ValueError('invalid session directory')
    return Destination(config_dir, name, backend.target, sid, directory, mode, model)
