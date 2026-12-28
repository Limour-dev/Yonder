"""One isolated operation on a host-selected session backend."""
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.backends import MODES, Model, session_id
from scripts.residency.delivery import BACKENDS
from scripts.residency import perception, turns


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


def main(action):
    if action == 'turn':
        print(turns.current(Path.cwd()) or '')
        return
    payload = json.load(sys.stdin.buffer)
    config_dir = Path(payload['config_dir'])
    name, target, mode = payload['name'], payload['target'], payload['mode']
    sid, message = payload['session'], payload['message']
    model = Model(**payload['model']) if payload['model'] else None
    backend = BACKENDS[name](config_dir)
    if backend.target != target or mode not in MODES:
        raise ValueError('invalid or changed destination')
    if action in ('sessions', 'models'):
        if backend.probe() != 'ready':
            raise ValueError('backend unavailable')
        if action == 'models':
            # Optional host-only capability, never part of a wake preflight.
            print(json.dumps(backend.discover_models(Path.cwd())))
        else:
            items = backend.list_sessions() if sid is None else [backend.get_session(sid)]
            print(json.dumps([metadata(item) for item in items]))
        return
    if action not in ('probe', 'visit', 'wake'):
        raise ValueError('invalid delivery action')
    cwd = Path.cwd()
    try:
        state = ('unknown' if sid is not None and payload['directory'] != str(cwd)
                 else preflight(backend, sid, mode, cwd))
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
    if sid is None:
        sid = session_id(backend.create(cwd, message, model=model))
    else:
        send = {'prompt': backend.prompt, 'steer': backend.steer, 'follow_up': backend.follow_up}
        if send[mode](sid, message) is not None:
            raise ValueError('unexpected delivery result')
    if action == 'visit':
        print(json.dumps({'accepted': sid}), flush=True)
        # A visit returns on acceptance. Only a new turn needs an observer;
        # steering an existing one must not add a second route or create another presence.
        if mode != 'prompt' or 'hearing' not in payload:
            return
        if not perception.enabled(config_dir) or os.fork():
            return
        os.setsid()
        os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    with perception.listening(config_dir, sid, cwd, payload):
        if backend.wait(sid) is not None:
            raise ValueError('unexpected wait result')


if __name__ == '__main__':
    main(*sys.argv[1:])
