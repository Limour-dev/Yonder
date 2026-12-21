"""Select private credentials and keep local state with the chosen member."""
from dataclasses import dataclass
import os
from pathlib import Path
import shlex
import stat
from tempfile import NamedTemporaryFile


class StateConflict(ValueError):
    pass


def mode_of(path):
    try:
        return path.lstat().st_mode
    except FileNotFoundError:
        return None


def default_key(name):
    # Check each key independently. A broken link is an error, not an absent key.
    local = Path.cwd() / '.yonder' / name
    return local if mode_of(local) is not None else Path.home() / '.yonder' / name


def check_directory(directory):
    mode = mode_of(directory)
    if mode is not None and (not stat.S_ISDIR(mode) or (os.name == 'posix' and mode & 0o077)):
        if stat.S_ISDIR(mode):
            raise StateConflict(f'{directory}: {stat.S_IMODE(mode):03o}, expected 700; chmod 700 {shlex.quote(str(directory))}; member.key: 600')
        raise StateConflict(f'{directory}: expected a private directory, not a file or link')


def journal_key(home, pinned):
    configured = os.getenv('YONDER_MEMORY_KEY')
    if configured is not None:
        return Path(configured) if configured else None
    path = home / 'memory.key'
    # Legacy cross-directory lookup requires an explicit guild/member pin.
    if pinned and mode_of(path) is None:
        path = default_key('memory.key')
    if mode_of(path) is None:
        return None
    check_directory(path.parent)
    return path


@dataclass(frozen=True)
class MemberPaths:
    home: Path
    key: Path
    explicit: bool  # Only implicit credentials may use HOME/node.pub.

    @classmethod
    def select(cls, home, key):
        if home == '' or key == '':
            raise StateConflict('empty path')
        if key is not None:
            key = Path(key).expanduser().absolute()
        if home is None:
            home = key.parent if key is not None else default_key('member.key').parent
        else:
            home = Path(home).expanduser().absolute()
        return cls(home, key if key is not None else home / 'member.key', key is not None)

    @property
    def owner(self):
        return self.home / 'member.owner'

    def load(self):
        from .identity import Member
        for directory in {self.home, self.key.parent}:
            check_directory(directory)
        default = self.home / 'member.key'
        # Never open an alternate credential, even to resolve an ambiguous selection.
        if self.key != default and mode_of(default) is not None:
            raise StateConflict('another member file in state directory')
        mode = mode_of(self.key)
        if mode is None:
            if mode_of(self.owner) is not None:
                raise StateConflict('missing credential for bound state')
            return None
        if os.name == 'posix' and stat.S_ISREG(mode) and mode & 0o077:
            raise StateConflict(f'{self.key}: {stat.S_IMODE(mode):03o}, expected 600; chmod 600 {shlex.quote(str(self.key))}')
        member = Member.load(self.key)
        self.bind(member)
        return member

    def bind(self, member):
        from .identity import fingerprint, read_file
        # Local mix-up guard only, NOT a guild/member ID. The recipient survives
        # signing rotation and pin updates. Never overwrite an existing binding.
        tag = (fingerprint(member.recipient.public_key()) + '\n').encode()
        if mode_of(self.owner) is None:
            self.home.mkdir(mode=0o700, parents=True, exist_ok=True)
            # Concurrent first launches must never see a partial marker or replace
            # a competing member's claim. Publish the complete file exclusively.
            with NamedTemporaryFile(dir=self.home) as stream:
                stream.write(tag)
                stream.flush()
                os.fsync(stream.fileno())
                try:
                    os.link(stream.name, self.owner)
                except FileExistsError:
                    pass
        if read_file(self.owner) != tag:
            raise StateConflict('state belongs to another credential')

    def save_new(self, member):
        for directory in sorted({self.home, self.key.parent}, key=lambda p: len(p.parts)):
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        member.save(self.key)
        self.bind(member)
