"""Host files, executable presets and resident configuration."""
import os
from pathlib import Path
import re
import stat
from tempfile import NamedTemporaryFile
import tomllib
from typing import NamedTuple

from ..backends import MODES, THINKING_LEVELS
from . import policy


class Paths(NamedTuple):
    home: Path

    @property
    def named(self):
        return self.home.parent.name == '.habitat'

    @classmethod
    def select(cls, args):
        home = Path(args.home or '')
        if not home.is_absolute() or home.resolve(strict=True) != home:
            raise ValueError('select an absolute --home directory without links')
        paths = cls(home)
        if paths.named:
            private(paths.home.parent, directory=True)
        return paths


CONFIG = '''format = 3
{workspace}
# Omit to open a new session. Existing sessions must match the effective workspace.
# wake_session = "⟬T1⟭"  # use the code from list sessions for this home
# wake_mode = "prompt"  # prompt for idle, steer or follow_up for running
# interruption_limit = 12  # across guilds per five minutes, zero declines passive speech
# For new sessions only; define [models.daily] etc. at the end (references/resident.md).
# wake_model = "daily"
# handoff_models = ["deep"]  # each handoff opens a new session; define [models.deep] below
interval = 3600
minimum = 300
# Session timeout in seconds: 0 waits for completion or host cancellation.
timeout = 0
# Omit for 86400 // minimum + 30 starts per UTC day (318 at 300 seconds).
# daily_limit = 318
# Optional early wake check: trusted argv, run from resident/ without a model (references/early.md).
# Print false, {{"wake":true,"reason":"public reason"}} or {{"wake":true,"reasons":{{"key":"public reason"}}}}.
# wake_check = ["/usr/bin/python3", "-I", "-B", "/absolute/path/to/check.py"]
# check_timeout = 15
# Optional seconds to suppress repeats of keyed reasons after a successful session.
# repeat_after = 1800
# Add [signals.NAME] tables at the end, then listen --signal NAME.
# See references/resident.md for the member key, owner, full IDs and resident opt-in.
'''
SKILL = Path(__file__).resolve().parents[2]


def yonder():
    return (SKILL.parent / 'yonder').resolve()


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
    base = paths.home.parent if paths.named else homes()
    protected = [paths.home.resolve(), base.resolve(), SKILL, yonder()]
    for directory in protected:
        if work.is_relative_to(directory) or directory.is_relative_to(work):
            raise ValueError('keep Skills and private homes separate from the workspace')
    if work != Path(value):
        raise ValueError('use the canonical workspace directory, not a link')
    return work


def subscriptions(rules):
    sources = {}
    for rule in rules:
        if rule in ('public:message', 'self:message'):
            source = rule.split(':')[0]
            sources[source] = source
            continue
        parts = rule.split(':')
        if (len(parts) != 3 or parts[0] not in ('room', 'space') or
                not re.fullmatch('[0-7][0-9a-f]{15}', parts[1]) or not int(parts[1], 16)):
            raise ValueError('invalid events source; use full IDs')
        kind, ref, event = parts
        field = kind + '_id'
        sources[field + ':' + ref] = {field: ref}
        if event != 'message':
            raise ValueError('expected message in events')
    if len(rules) != len(set(rules)):
        raise ValueError('use distinct events')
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
        if profile.get('thinking') not in (None, *THINKING_LEVELS):
            raise ValueError('invalid model thinking level')
    default = cfg['wake_model']
    if default is not None:
        if not isinstance(default, str) or default not in models or cfg['wake_session'] is not None:
            raise ValueError('wake_model requires a named model and a new session')
    offered = cfg['handoff_models']
    if not isinstance(offered, list) or not all(isinstance(name, str) and name in models for name in offered):
        raise ValueError('expected handoff_models to list named models')


def reference_number(code, kind):
    match = isinstance(code, str) and re.fullmatch(r'⟬' + kind + r'([1-9][0-9]{0,18})⟭', code)
    if not match or int(match[1]) >= 2**63:
        raise ValueError(f'expected a local ⟬{kind}…⟭ code')
    return int(match[1])


def check_route(code, mode):
    if code is not None:
        reference_number(code, 'T')
    if mode not in MODES or (code is None and mode != 'prompt'):
        raise ValueError('expected prompt, or steer/follow_up with an existing session')


def set_workspace(root, work):
    import json
    path = root / 'resident.toml'
    text = path.read_text(encoding='utf8')
    if 'workspace' in tomllib.loads(text):
        raise ValueError('workspace already set; edit resident.toml instead')
    with NamedTemporaryFile(dir=root, mode='w', encoding='utf8', delete=False) as tmp:
        tmp.write(f'workspace = {json.dumps(str(work), ensure_ascii=False)}\n{text}')
    os.replace(tmp.name, path)


def config(root):
    private(root / 'resident.toml')
    with (root / 'resident.toml').open('rb') as f:
        cfg = tomllib.load(f)
    if type(cfg.get('format')) is not int or cfg['format'] != 3:
        raise ValueError('expected resident.toml format = 3')
    cfg.setdefault('workspace', '')
    if not isinstance(cfg['workspace'], str):
        raise ValueError('expected a workspace path')
    cfg.setdefault('wake_session', None)
    cfg.setdefault('wake_mode', 'prompt')
    cfg.setdefault('interruption_limit', 12)
    if type(cfg['interruption_limit']) is not int or not 0 <= cfg['interruption_limit'] <= 120:
        raise ValueError('expected interruption_limit between 0 and 120')
    check_route(cfg['wake_session'], cfg['wake_mode'])
    cfg.setdefault('wake_check', [])
    cfg.setdefault('daily_limit', None)
    cfg.setdefault('check_timeout', 15)
    cfg.setdefault('repeat_after', 0)
    cfg.setdefault('model', None)
    cfg.setdefault('models', {})
    cfg.setdefault('wake_model', None)
    cfg.setdefault('handoff_models', [])
    cfg.setdefault('tools', [])
    cfg.setdefault('access', [])
    cfg.pop('post', None)  # Old configuration is inert; historic originals remain readable.
    cfg.setdefault('doorbell', False)
    cfg.setdefault('mail', False)
    cfg.setdefault('future', False)
    cfg.setdefault('projects', {})
    cfg.setdefault('signals', {})
    if cfg.keys() != {'format', 'workspace', 'interval', 'minimum', 'timeout', 'daily_limit',
                      'interruption_limit', 'wake_session', 'wake_mode', 'wake_model', 'models', 'handoff_models',
                      'wake_check', 'check_timeout', 'repeat_after',
                      'model', 'tools', 'access', 'doorbell', 'mail', 'future', 'projects', 'signals'}:
        raise ValueError('check resident.toml fields')
    cfg['daily_limit'] = policy.daily_limit(cfg)
    argv = cfg['wake_check']
    if not isinstance(argv, list) or not all(isinstance(s, str) and s and '\0' not in s for s in argv):
        raise ValueError('invalid wake_check: expected string array')
    validate_models(cfg)
    if cfg['model'] is not None and not isinstance(cfg['model'], str):
        raise ValueError('expected model description')
    for field in ('tools', 'access'):
        if not isinstance(cfg[field], list) or not all(isinstance(item, str) for item in cfg[field]):
            raise ValueError(f'expected {field} descriptions')
    if any(type(cfg[key]) is not bool for key in ('doorbell', 'mail', 'future')):
        raise ValueError('expected doorbell, mail and future booleans')
    for field in ('projects', 'signals'):
        if not isinstance(cfg[field], dict) or not all(k.isprintable() and k.strip() == k and k for k in cfg[field]):
            raise ValueError(f'expected named {field}')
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
