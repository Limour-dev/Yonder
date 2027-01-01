"""Individual resident-owned documents. A damaged original is never a cache miss."""
import os
from tempfile import NamedTemporaryFile

from .cache import private
from .cli_credentials import sync_directory


def read(path):
    try:
        private(path.parent, directory=True)
        private(path)
        return path.read_bytes()
    except FileNotFoundError:
        return None


def save(path, data, *, replace=False):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    private(path.parent, directory=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        try:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
            if replace:
                os.replace(stream.name, path)
            else:
                os.link(stream.name, path)
        finally:
            if os.path.exists(stream.name):
                os.unlink(stream.name)
    sync_directory(path.parent)
