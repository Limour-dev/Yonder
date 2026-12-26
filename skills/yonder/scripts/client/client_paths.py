"""Select private credentials and keep local state with the chosen member."""
from dataclasses import dataclass
import hashlib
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


def private_scope(member, endpoint):
    # Keep continuations, observations, retries, and wait positions bound to
    # the same recipient across signing rotations. Never used for addressing.
    public = member.recipient.public_key().public_bytes_raw()
    return hashlib.sha256(public + endpoint.encode()).digest()


def default_member_key():
    # A broken link is an error, not an absent key.
    local = Path.cwd() / '.yonder' / 'member.key'
    if mode_of(local) is not None:
        return local, './.yonder'
    return Path.home() / '.yonder' / 'member.key', '~/.yonder'


def check_directory(directory):
    mode = mode_of(directory)
    if mode is not None and (not stat.S_ISDIR(mode) or (os.name == 'posix' and mode & 0o077)):
        if stat.S_ISDIR(mode):
            raise StateConflict(f'{directory}: {stat.S_IMODE(mode):03o}, expected 700; chmod 700 {shlex.quote(str(directory))}; member.key: 600')
        raise StateConflict(f'{directory}: expected a private directory, not a file or link')


def delivery_code(header, owner, trigger):
    # Public for one round only. Do not publish the session token, the
    # appointment file header itself or a stable identifier for the account.
    # Scheduling can append a delay after the fixed-length request header.
    prefix = header[:hashlib.sha256().digest_size + 1]
    return hashlib.sha256(prefix + owner.encode() + trigger).hexdigest()[:16]


def journal_key(home):
    configured = os.getenv('YONDER_MEMORY_KEY')
    if configured is not None:
        return Path(configured) if configured else None
    path = home / 'memory.key'
    if mode_of(path) is None:
        return None
    check_directory(path.parent)
    return path


def inspect_path(path, *, directory=False):
    """Metadata only: no open, passphrase prompt, binding, or permission changes."""
    info = {'path': str(path)}
    try:
        mode = mode_of(path)
    except OSError as err:
        return info | {'issue': type(err).__name__, 'hint': 'check parent directories and traversal permissions'}
    if mode is None:
        hint = ('verify --home; use a private directory (0700)' if directory else
                'verify --key or restore the original member file; do not rejoin to repair')
        return info | {'issue': 'missing', 'hint': hint}
    info['mode'] = f'{stat.S_IMODE(mode):04o}'
    if not (stat.S_ISDIR(mode) if directory else stat.S_ISREG(mode)):
        kind = 'directory' if directory else 'regular file'
        return info | {'issue': 'wrong_type', 'hint': f'select a private {kind}, not a link'}
    required = 0o700 if directory else 0o400
    if os.name == 'posix' and (mode & 0o077 or mode & required != required):
        expected = '700' if directory else '600'
        return info | {'issue': 'permissions', 'hint': f'verify ownership, then chmod {expected} {shlex.quote(str(path))}'}
    return info


@dataclass(frozen=True)
class MemberPaths:
    home: Path
    key: Path
    explicit: bool  # Only implicit credentials may use HOME/node.pub.
    home_source: str
    key_source: str

    @classmethod
    def select(cls, home, key, *, home_source='--home', key_source='--key'):
        if home == '' or key == '':
            raise StateConflict('empty path')
        if key is not None:
            key = Path(key).expanduser().absolute()
        if home is not None:
            home = Path(home).expanduser().absolute()
        elif key is not None:
            home, home_source = key.parent, 'key parent'
        else:
            default, home_source = default_member_key()
            home = default.parent
        if key is None:
            return cls(home, home / 'member.key', False, home_source, 'home/member.key')
        return cls(home, key, True, home_source, key_source)

    @property
    def owner(self):
        return self.home / 'member.owner'

    def diagnose(self):
        home = inspect_path(self.home, directory=True) | {'source': self.home_source}
        parent = home if self.key.parent == self.home else inspect_path(self.key.parent, directory=True)
        if parent.get('issue') == 'wrong_type':
            key = {'path': str(self.key), 'issue': 'invalid_parent', 'hint': 'check key directory first'}
        else:
            key = inspect_path(self.key)
        report = {'home': home, 'key': key | {'source': self.key_source}}
        if parent is not home:
            report['key_directory'] = parent
        default = self.home / 'member.key'
        if self.key != default and 'issue' not in home and mode_of(default) is not None:
            home.update(issue='ambiguous', hint='another member.key exists; verify --home and --key')
        return report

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
