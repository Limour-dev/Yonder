"""One isolated operation on a host-selected session backend."""
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.backends import MODES, Model, session_id
from scripts.residency.delivery import BACKENDS


def metadata(item):
    return dict(id=item.id, cwd=item.cwd, status=item.status, title=item.title, modified=item.modified)


def preflight(backend, sid, mode, cwd):
    state = backend.probe()
    if state != 'ready':
        return 'busy' if state == 'busy' else 'unknown'
    if sid is None:
        return 'ready' if mode == 'prompt' else 'unknown'
    item = backend.get_session(sid)
    if item.id != sid or item.cwd != str(cwd):
        return 'unknown'
    required = 'idle' if mode == 'prompt' else 'running'
    return 'ready' if item.status == required else 'busy'


def main(action, name, target, mode):
    config_dir = Path(os.environ.pop('HABITAT_CONFIG_DIR'))
    sid = os.environ.pop('HABITAT_SESSION', None)
    message = os.environ.pop('HABITAT_PROMPT', None)
    profile = os.environ.pop('HABITAT_MODEL', None)
    model = Model(**json.loads(profile)) if profile else None
    backend = BACKENDS[name](config_dir)
    if backend.target != target or mode not in MODES:
        raise ValueError('invalid or changed destination')
    if action == 'sessions':
        if backend.probe() != 'ready':
            raise ValueError('backend unavailable')
        items = backend.list_sessions() if sid is None else [backend.get_session(sid)]
        print(json.dumps([metadata(item) for item in items]))
        return
    if action not in ('probe', 'visit', 'wake'):
        raise ValueError('invalid delivery action')
    cwd = Path.cwd()
    try:
        state = preflight(backend, sid, mode, cwd)
    except Exception:
        state = 'unknown'
    if action == 'probe':
        print(state)
        return
    if state != 'ready':
        if action == 'wake':
            # The clock already claimed the slot. Do not record a successful turn.
            raise ValueError('destination no longer ready')
        print(state)
        return
    if action == 'visit':
        message = sys.stdin.buffer.read().decode('utf8')
    if sid is None:
        sid = session_id(backend.create(cwd, message, model=model))
    else:
        send = {'prompt': backend.prompt, 'steer': backend.steer, 'follow_up': backend.follow_up}
        if send[mode](sid, message) is not None:
            raise ValueError('unexpected delivery result')
    if action == 'wake':
        if backend.wait(sid) is not None:
            raise ValueError('unexpected wait result')
    else:
        print('accepted')


if __name__ == '__main__':
    main(*sys.argv[1:])
