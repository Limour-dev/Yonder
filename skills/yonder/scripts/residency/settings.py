"""Host files, executable presets and resident configuration."""
import os
from pathlib import Path
import re
import stat
import sys
import tomllib

from . import policy


PRESETS = {
    'codex': ['codex', 'exec', '--ephemeral', '--skip-git-repo-check'],
    'agy': ['agy', '-p'],
    'pi': ['pi', '--no-session', '-p'],
    'pi-web': 'pi-web',  # Built-in dispatcher, not the pi-web server executable.
}
CONFIG = '''# Trusted argv prefix, or "pi-web" for local web delivery with headless pi fallback.
command = {command}
owner = {owner}
workspace = {workspace}
interval = 3600
minimum = 300
# Session timeout in seconds: 0 waits for completion or host cancellation.
timeout = 0
# Omit for 86400 // minimum + 30 starts per UTC day (318 at 300 seconds).
# daily_limit = 318
# Optional bundled lobby check or trusted argv array, run from resident/ without a model.
# Print false, {{"wake":true,"reason":"public reason"}} or {{"wake":true,"reasons":{{"key":"public reason"}}}}.
# wake_check = "builtin"
# check_timeout = 15
# Optional seconds to suppress repeats of keyed reasons after a successful session.
# repeat_after = 1800
# Optional host-only resident listen subscriptions; use full IDs. See references/resident.md.
# wake_events = ["discussion:notice", "room:ROOM_ID:message", "task:TASK_ID:submitted"]
# Names only. Use a dedicated service environment, not a developer login.
pass_env = {pass_env}
# Optional guidance, not a sandbox. Put these tables AFTER all top-level settings.
# [behavior]
# read_unread_messages = true
# handle_incoming_events = true
# reply_to_direct_messages = true
# mark_processed_messages_read = true
# [live]
# allow_presence = false
# allow_accept_invitation = false
# allow_renew = false
# max_session_seconds = 600
# idle_timeout_seconds = 120
# [permissions]
# allow_external_browsing = false
# allow_accept_tasks = false
# allow_spend_gold = false
# public_web_read = "ask"
# public_web_summary_dm = "ask"
# private_web_read = "ask"
# localhost_access = "ask"
# private_data_disclosure = "deny"
# real_money = "deny"
# [capabilities]
# discover_installed_skills = false
# [resources]
# max_pages = 0
'''
SKILL = Path(__file__).resolve().parents[2]
BUILTIN = [sys.executable, '-I', '-B', str(SKILL / 'scripts/wake_if.py')]


def private(path, *, directory=False):
    info = path.lstat()
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    if not expected(info.st_mode) or info.st_mode & 0o077 or info.st_uid != os.getuid():
        raise ValueError('expected private member directories (0700) and files (0600)')


def workspace(paths, value):
    if not isinstance(value, str) or not Path(value).is_absolute() or not Path(value).is_dir():
        raise ValueError('workspace must be an existing absolute directory')
    work = Path(value).resolve()
    for directory in (paths.home.resolve(), paths.key.parent.resolve(), SKILL):
        if work.is_relative_to(directory) or directory.is_relative_to(work):
            raise ValueError('keep Skill and member directories separate from workspace')
    return work


def subscriptions(rules):
    from yonder.common import valid_id
    sources, states = {}, {}
    for rule in rules:
        if rule == 'public:message':
            sources['public'] = 'public'
            continue
        if rule == 'discussion:notice':
            sources['discussion'] = 'discussion'
            continue
        parts = rule.split(':')
        if len(parts) != 3 or parts[0] not in ('room', 'space', 'task') or not valid_id(parts[1]):
            raise ValueError('invalid wake_events source; use full IDs')
        kind, ref, event = parts
        field = kind + '_id'
        sources[field + ':' + ref] = {field: ref}
        if kind == 'task':
            if event not in ('open', 'working', 'submitted', 'disputed', 'completed', 'cancelled'):
                raise ValueError('invalid wake_events task state')
            states.setdefault(ref, set()).add(event)
        elif event != 'message':
            raise ValueError('expected message in wake_events')
    if len(sources) > 8 or len(rules) != len(set(rules)):
        raise ValueError('use distinct wake_events and at most 8 sources')
    return sources, states


def config(root):
    private(root / 'resident.toml')
    with (root / 'resident.toml').open('rb') as f:
        cfg = tomllib.load(f)
    cfg.setdefault('wake_check', [])
    if cfg['wake_check'] == 'builtin':
        cfg['wake_check'] = BUILTIN
    cfg.setdefault('daily_limit', None)
    cfg.setdefault('check_timeout', 15)
    cfg.setdefault('repeat_after', 0)
    cfg.setdefault('wake_events', [])
    if cfg.keys() - policy.POLICY.keys() != {'owner', 'workspace', 'command', 'interval', 'minimum', 'timeout', 'daily_limit', 'pass_env',
                      'wake_check', 'check_timeout', 'repeat_after', 'wake_events'}:
        raise ValueError('check resident.toml fields')
    if not isinstance(cfg['owner'], str) or not re.fullmatch('[0-7][0-9a-f]{15}:[0-7][0-9a-f]{15}', cfg['owner']):
        raise ValueError('expected owner = "guild_id:member_id" from --full me')
    cfg['daily_limit'] = policy.daily_limit(cfg)
    for key in ('command', 'wake_check', 'wake_events', 'pass_env'):
        if key == 'command' and cfg[key] == 'pi-web':
            continue
        if not isinstance(cfg[key], list) or not all(isinstance(s, str) and s and '\0' not in s for s in cfg[key]):
            raise ValueError(f'invalid {key}: expected string array')
    if not cfg['command'] or any(not name.isidentifier() for name in cfg['pass_env']):
        raise ValueError('check command and pass_env')
    policy.guidance(cfg)
    subscriptions(cfg['wake_events'])
    return cfg
