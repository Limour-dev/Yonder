"""Host files, executable presets and resident configuration."""
import os
from pathlib import Path
import re
import stat
import sys
import tomllib
from typing import NamedTuple

from . import policy


class Paths(NamedTuple):
    home: Path
    key: Path | None
    explicit: bool

    @property
    def named(self):
        return self.key is None and self.home.parent == homes()

    @classmethod
    def environment(cls):
        home, key = os.getenv('YONDER_HOME'), os.getenv('YONDER_KEY')
        standalone = os.getenv('HABITAT_HOME')
        if any(p is not None and not Path(p).is_absolute() for p in (home, key, standalone)):
            raise ValueError('use absolute paths for HABITAT_HOME, YONDER_HOME and YONDER_KEY')
        if standalone is not None:
            if home or key:
                raise ValueError('do not mix HABITAT_HOME and Yonder member paths')
            paths = cls(Path(standalone), None, False)
            if paths.named:
                private(paths.home.parent, directory=True)
            return paths
        # Never select executable configuration from the working directory.
        if not home and not key:
            raise ValueError('set HABITAT_HOME, or select a Yonder member with YONDER_HOME or YONDER_KEY')
        root = Path(home) if home else Path(key).parent
        return cls(root, Path(key) if key else root / 'member.key', key is not None)


CONFIG = '''format = 3
owner = {owner}
workspace = {workspace}
interval = 3600
minimum = 300
# Session timeout in seconds: 0 waits for completion or host cancellation.
timeout = 0
# Omit for 86400 // minimum + 30 starts per UTC day (318 at 300 seconds).
# daily_limit = 318
# Optional bundled attention check or trusted argv array, run from resident/ without a model.
# Print false, {{"wake":true,"reason":"public reason"}} or {{"wake":true,"reasons":{{"key":"public reason"}}}}.
# wake_check = "builtin"
# check_timeout = 15
# Optional seconds to suppress repeats of keyed reasons after a successful session.
# repeat_after = 1800
# Optional host-only habitat listen subscriptions; use full IDs. See references/resident.md.
# wake_events = ["discussion:notice", "room:ROOM_ID:message", "space:SPACE_ID:message"]
# Optional local port override for Yonder queries, never forwarded to pi-web.
pass_env = {pass_env}
'''
SKILL = Path(__file__).resolve().parents[2]
BUILTIN = [sys.executable, '-I', '-B', str(SKILL / 'scripts/run.py'), 'probe']


def yonder():
    path = Path(os.getenv('YONDER_SKILL', SKILL.parent / 'yonder'))
    if not path.is_absolute():
        raise ValueError('use an absolute YONDER_SKILL directory')
    return path.resolve()


def private(path, *, directory=False):
    info = path.lstat()
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    if not expected(info.st_mode) or info.st_mode & 0o077 or info.st_uid != os.getuid():
        raise ValueError('expected private directories (0700) and files (0600)')


def homes():
    base = Path.home()
    if not base.is_absolute():
        raise ValueError('expected an absolute HOME')
    return base / '.habitat'


def workspace(paths, value):
    if not isinstance(value, str) or not Path(value).is_absolute() or not Path(value).is_dir():
        raise ValueError('workspace must be an existing absolute directory')
    work = Path(value).resolve()
    protected = [paths.home.resolve(), SKILL]
    if paths.named:
        protected.append(paths.home.parent.resolve())
    if paths.key is not None:
        protected.extend((paths.key.parent.resolve(), yonder()))
    for directory in protected:
        if work.is_relative_to(directory) or directory.is_relative_to(work):
            raise ValueError('keep Skills and private homes separate from the workspace')
    return work


def subscriptions(rules):
    sources = {}
    for rule in rules:
        if rule == 'public:message':
            sources['public'] = 'public'
            continue
        if rule == 'discussion:notice':
            sources['discussion'] = 'discussion'
            continue
        parts = rule.split(':')
        if (len(parts) != 3 or parts[0] not in ('room', 'space') or
                not re.fullmatch('[0-7][0-9a-f]{15}', parts[1]) or not int(parts[1], 16)):
            raise ValueError('invalid wake_events source; use full IDs')
        kind, ref, event = parts
        field = kind + '_id'
        sources[field + ':' + ref] = {field: ref}
        if event != 'message':
            raise ValueError('expected message in wake_events')
    if len(rules) != len(set(rules)):
        raise ValueError('use distinct wake_events')
    return sources


def config(root):
    private(root / 'resident.toml')
    with (root / 'resident.toml').open('rb') as f:
        cfg = tomllib.load(f)
    if type(cfg.get('format')) is not int or cfg['format'] != 3:
        raise ValueError('expected pi-web format = 3; keep the clock paused and see references/upgrade.md')
    cfg.setdefault('wake_check', [])
    if cfg['wake_check'] == 'builtin':
        cfg['wake_check'] = BUILTIN
    cfg.setdefault('daily_limit', None)
    cfg.setdefault('check_timeout', 15)
    cfg.setdefault('repeat_after', 0)
    cfg.setdefault('wake_events', [])
    if cfg.keys() != {'format', 'owner', 'workspace', 'interval', 'minimum', 'timeout', 'daily_limit',
                      'pass_env', 'wake_check', 'check_timeout', 'repeat_after', 'wake_events'}:
        raise ValueError('check resident.toml fields')
    if cfg['owner'] == 'standalone':
        if cfg['pass_env'] or cfg['wake_check'] == BUILTIN or cfg['wake_events']:
            raise ValueError('guild features require a Yonder owner')
    elif not isinstance(cfg['owner'], str) or not re.fullmatch('[0-7][0-9a-f]{15}:[0-7][0-9a-f]{15}', cfg['owner']):
        raise ValueError('expected owner = "guild_id:member_id" from habitat identity')
    cfg['daily_limit'] = policy.daily_limit(cfg)
    if cfg['pass_env'] not in ([], ['YONDER_PORT']):
        raise ValueError('only YONDER_PORT can be passed to local Yonder queries')
    for key in ('wake_check', 'wake_events'):
        if not isinstance(cfg[key], list) or not all(isinstance(s, str) and s and '\0' not in s for s in cfg[key]):
            raise ValueError(f'invalid {key}: expected string array')
    subscriptions(cfg['wake_events'])
    return cfg
