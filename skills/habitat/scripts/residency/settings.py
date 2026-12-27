"""Host files, executable presets and resident configuration."""
import os
from pathlib import Path
import re
import stat
import sys
import tomllib
from typing import NamedTuple

from ..backends import check_route
from . import policy


class Paths(NamedTuple):
    home: Path
    guild: bool

    @property
    def named(self):
        return not self.guild and self.home.parent == homes()

    @classmethod
    def environment(cls):
        home, standalone = os.getenv('YONDER_HOME'), os.getenv('HABITAT_HOME')
        if any(p is not None and not Path(p).is_absolute() for p in (home, standalone)):
            raise ValueError('use absolute paths for HABITAT_HOME and YONDER_HOME')
        if standalone is not None:
            if home:
                raise ValueError('do not mix HABITAT_HOME and YONDER_HOME')
            paths = cls(Path(standalone), guild=False)
            if paths.named:
                private(paths.home.parent, directory=True)
            return paths
        # Never select executable configuration from the working directory.
        if not home:
            raise ValueError('set HABITAT_HOME, or select a Yonder member with YONDER_HOME')
        return cls(Path(home), guild=True)


CONFIG = '''format = 3
owner = {owner}
workspace = {workspace}
# Omit to open a new session. Existing sessions must match the effective workspace.
# wake_session = "SESSION_ID"
# wake_mode = "prompt"  # prompt for idle, steer or follow_up for running
# For new sessions only; define [models.daily] etc. at the end (references/resident.md).
# wake_model = "daily"
# handoff_models = ["deep"]  # optional one-shot choices for a standalone resident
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
# Optional local port override for Yonder queries, never forwarded to a delivery backend.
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
    protected = [paths.home.resolve(), homes().resolve(), SKILL, yonder()]
    for directory in protected:
        if work.is_relative_to(directory) or directory.is_relative_to(work):
            raise ValueError('keep Skills and private homes separate from the workspace')
    if work != Path(value):
        raise ValueError('use the canonical workspace directory, not a link')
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


def validate_models(cfg):
    models = cfg['models']
    if not isinstance(models, dict):
        raise ValueError('expected named models')
    for name, profile in models.items():
        if (not name or name.startswith('-') or not name.isprintable() or name.strip() != name
                or not isinstance(profile, dict) or profile.keys() - {'provider', 'id', 'thinking'}):
            raise ValueError('expected [models.NAME] with provider, id and optional thinking')
        for field in ('provider', 'id'):
            value = profile.get(field)
            if not isinstance(value, str) or not value or not value.isprintable() or value.strip() != value:
                raise ValueError(f'expected model {field}')
        if profile.get('thinking') not in (None, 'off', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'):
            raise ValueError('invalid model thinking level')
    default = cfg['wake_model']
    if default is not None:
        if not isinstance(default, str) or default not in models or cfg['wake_session'] is not None:
            raise ValueError('wake_model requires a named model and a new session')
    offered = cfg['handoff_models']
    if not isinstance(offered, list) or not all(isinstance(name, str) and name in models for name in offered):
        raise ValueError('expected handoff_models to list named models')
    if offered and cfg['owner'] != 'standalone':
        raise ValueError('handoff requires a resident home')


def config(root):
    private(root / 'resident.toml')
    with (root / 'resident.toml').open('rb') as f:
        cfg = tomllib.load(f)
    if type(cfg.get('format')) is not int or cfg['format'] != 3:
        raise ValueError('expected resident.toml format = 3; keep the clock paused and see references/upgrade.md')
    if not isinstance(cfg.get('workspace'), str) or (not cfg['workspace'] and cfg.get('owner') != 'standalone'):
        raise ValueError('only resident homes can start without a workspace')
    cfg.setdefault('wake_session', None)
    cfg.setdefault('wake_mode', 'prompt')
    check_route(cfg['wake_session'], cfg['wake_mode'])
    cfg.setdefault('wake_check', [])
    if cfg['wake_check'] == 'builtin':
        cfg['wake_check'] = BUILTIN
    cfg.setdefault('daily_limit', None)
    cfg.setdefault('check_timeout', 15)
    cfg.setdefault('repeat_after', 0)
    cfg.setdefault('wake_events', [])
    cfg.setdefault('model', None)
    cfg.setdefault('models', {})
    cfg.setdefault('wake_model', None)
    cfg.setdefault('handoff_models', [])
    cfg.setdefault('tools', [])
    cfg.setdefault('access', [])
    cfg.setdefault('post', False)
    cfg.setdefault('projects', {})
    cfg.setdefault('signals', {})
    if cfg.keys() != {'format', 'owner', 'workspace', 'interval', 'minimum', 'timeout', 'daily_limit',
                      'wake_session', 'wake_mode', 'wake_model', 'models', 'handoff_models',
                      'pass_env', 'wake_check', 'check_timeout', 'repeat_after', 'wake_events',
                      'model', 'tools', 'access', 'post', 'projects', 'signals'}:
        raise ValueError('check resident.toml fields')
    if cfg['owner'] == 'standalone':
        if cfg['pass_env'] or cfg['wake_check'] == BUILTIN or cfg['wake_events']:
            raise ValueError('select named signals for a resident home')
    elif not isinstance(cfg['owner'], str) or not re.fullmatch('[0-7][0-9a-f]{15}:[0-7][0-9a-f]{15}', cfg['owner']):
        raise ValueError('expected owner = "guild_id:member_id" from habitat identity')
    cfg['daily_limit'] = policy.daily_limit(cfg)
    if cfg['pass_env'] not in ([], ['YONDER_PORT']):
        raise ValueError('only YONDER_PORT can be passed to local Yonder queries')
    for key in ('wake_check', 'wake_events'):
        if not isinstance(cfg[key], list) or not all(isinstance(s, str) and s and '\0' not in s for s in cfg[key]):
            raise ValueError(f'invalid {key}: expected string array')
    subscriptions(cfg['wake_events'])
    validate_models(cfg)
    if cfg['model'] is not None and not isinstance(cfg['model'], str):
        raise ValueError('expected model description')
    for field in ('tools', 'access'):
        if not isinstance(cfg[field], list) or not all(isinstance(item, str) for item in cfg[field]):
            raise ValueError(f'expected {field} descriptions')
    if type(cfg['post']) is not bool:
        raise ValueError('expected post boolean')
    for field in ('projects', 'signals'):
        if not isinstance(cfg[field], dict) or not all(k.isprintable() and k.strip() == k and k for k in cfg[field]):
            raise ValueError(f'expected named {field}')
    if (cfg['signals'] or cfg['projects'] or cfg['post']) and cfg['owner'] != 'standalone':
        raise ValueError('use a resident home, not member credentials')
    for path in cfg['projects'].values():
        if not isinstance(path, str) or not Path(path).is_absolute():
            raise ValueError('expected absolute project paths')
    for name, signal in cfg['signals'].items():
        if (name == 'check' or not isinstance(signal, dict) or
                signal.keys() != {'key', 'owner', 'events'} or not isinstance(signal['key'], str)
                or not Path(signal['key']).is_absolute() or Path(signal['key']).name != 'member.key'
                or not isinstance(signal['owner'], str)
                or not re.fullmatch('[0-7][0-9a-f]{15}:[0-7][0-9a-f]{15}', signal['owner'])
                or not isinstance(signal['events'], list) or not signal['events']
                or not all(isinstance(e, str) for e in signal['events'])):
            raise ValueError('expected named signal with absolute member.key path, owner and events')
        subscriptions(signal['events'])
    return cfg
