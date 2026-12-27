"""Map a local backend turn to unrelated, ephemeral per-guild route names."""
from contextlib import contextmanager
import os
from secrets import token_hex

from .common import digest


def marker(root, sid):
    return root / ('listening-' + digest(sid))


def route(seed, name):
    return digest(seed + ':' + name)


@contextmanager
def listening(root, sid):
    import fcntl
    path = marker(root, sid)
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        seed = token_hex(32)
        os.ftruncate(fd, 0)
        os.write(fd, seed.encode())
        try:
            yield seed
        finally:
            path.unlink(missing_ok=True)
    finally:
        os.close(fd)


def current(home):
    """No guessing from the cwd or the most recent session. A stale file grants nothing."""
    sid = os.getenv('PI_SESSION_ID')
    if not sid or os.name != 'posix' or home.parent.parts[-2:] != ('yonder', 'guilds'):
        return None
    import fcntl
    try:
        path = marker(home.parent.parent, sid)
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as stream:
            try:
                fcntl.flock(stream, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                seed = stream.read(65).decode()
                if len(seed) == 64:
                    return route(seed, home.name)
    except (OSError, ValueError):
        pass
    return None
