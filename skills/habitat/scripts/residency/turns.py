"""A live Habitat turn is local to one home, backend instance and session."""
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from secrets import token_hex

from . import delivery, settings


def marker(root, name, target, sid):
    identity = json.dumps([name, target, sid]).encode()
    return root / ('listening-' + sha256(identity).hexdigest())


@contextmanager
def active(root, name, target, sid):
    import fcntl
    path = marker(root, name, target, sid)
    flags = os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(path, flags, 0o600), 'wb') as stream:
        # A steer into an existing turn must not replace its listener.
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        turn = token_hex(32)
        try:
            stream.truncate(0)
            stream.write(turn.encode())
            stream.flush()
            yield turn
        finally:
            path.unlink(missing_ok=True)


def current(root):
    """Resolve a tool invocation locally. Neither a stale file nor the cwd identifies a turn."""
    import fcntl
    settings.private(root, directory=True)
    name, backend = delivery.configured_backend(root)
    identify = getattr(backend, 'tool_session', None)
    if not identify or not (sid := identify()):
        return None
    path = marker(root, name, backend.target, sid)
    settings.private(path)
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return stream.read(65).decode('ascii')
    return None
