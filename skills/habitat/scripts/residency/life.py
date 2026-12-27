"""Resident choices. A trusted host tool pins one home and exposes only `self`."""
import argparse
from datetime import datetime
import json
from pathlib import PurePosixPath
import re
import sys
import time

from . import clock, policy, post, settings


def duration(value):
    if value in ('host', 'cancel'):
        return value
    match = re.fullmatch(r'([0-9]{1,12})([smhd]?)', value)
    if not match:
        raise argparse.ArgumentTypeError('use a positive duration, e.g. 30m, 8h or 2d')
    return int(match[1]) * {'': 1, 's': 1, 'm': 60, 'h': 3600, 'd': 86400}[match[2]]


def deadline(value):
    if re.fullmatch('[0-9]{1,12}', value):
        return int(value)
    try:
        moment = datetime.fromisoformat(value)
        if moment.tzinfo is not None and not moment.microsecond:
            return int(moment.timestamp())
    except ValueError:
        pass
    raise argparse.ArgumentTypeError('use a time with zone, e.g. 2030-01-02T09:00+08:00')


def commands(subs):
    subs.add_parser('request', help='host: inspect the current request, without acting on it')
    own = subs.add_parser('self', help='resident choices in the home selected by the host')
    actions = own.add_subparsers(dest='choice', required=True)
    actions.add_parser('conditions', help='see grants and plans, not host files or credentials')
    actions.add_parser('request', help='replace a private note to the host from stdin; empty withdraws')
    project = actions.add_parser('project', help='choose where to wake; omit the name to return home')
    project.add_argument('name', nargs='?')
    handoff = actions.add_parser('handoff', help='wake once in a new session with a model and a note left at home',
                                 allow_abbrev=False)
    handoff.add_argument('model', nargs='?', help='one of handoff_models in conditions')
    handoff.add_argument('file', nargs='?', help='note path relative to your home; Habitat never opens it')
    handoff.add_argument('--cancel', action='store_true', help='withdraw a pending handoff')
    plan = actions.add_parser('plan', help='change only the specified choices; no arguments restores host defaults',
                              allow_abbrev=False)
    rhythm = plan.add_mutually_exclusive_group()
    rhythm.add_argument('--every', type=duration, metavar='2d|host', help='regular interval or the host interval')
    rhythm.add_argument('--sleep', action='store_true', help='stop regular starts; keep appointments and signals')
    plan.add_argument('--after', type=duration, metavar='8h|cancel', help='one appointment, independent of rhythm')
    plan.add_argument('--on', action='append', default=[], metavar='SIGNAL', help='accept this signal')
    plan.add_argument('--off', action='append', default=[], metavar='SIGNAL', help='decline this signal')
    plan.add_argument('--quiet-until', type=deadline, metavar='TIME', help='ISO time with zone, Unix seconds, or 0 to end')
    post.commands(actions)


def get(db, key, default=None):
    if db.execute("SELECT 1 FROM sqlite_schema WHERE name='choices'").fetchone():
        row = db.execute('SELECT value FROM choices WHERE name=?', (key,)).fetchone()
        if row:
            return json.loads(row[0])
    return default


def put(db, key, value):
    db.execute('CREATE TABLE IF NOT EXISTS choices(name TEXT PRIMARY KEY, value TEXT NOT NULL) STRICT')
    db.execute('INSERT OR REPLACE INTO choices VALUES (?,?)', (key, json.dumps(value)))


def choices(db):
    return get(db, 'plan', {}), get(db, 'project'), get(db, 'handoff')


def signals(cfg):
    return cfg['signals'] | ({'check': cfg['wake_check']} if cfg['wake_check'] else {})


def interested(plan, cfg, name):
    # Consent is to a particular source, not to whatever reuses its local name.
    return name in plan.get('on', {}) and plan['on'][name] == signals(cfg).get(name)


def destination(cfg, project):
    if project and project['path'] == cfg['projects'].get(project['name']):
        return project['name']
    return None


def effective(row, cfg, selected):
    plan, project, handoff = selected
    if not plan and project is None and not handoff:
        return row, cfg
    cfg = dict(cfg, quiet_until=plan.get('quiet_until', 0))
    if project is not None:
        cfg['workspace'] = cfg['projects'].get(destination(cfg, project), '')
    if plan:
        if not interested(plan, cfg, 'check'):
            cfg['wake_check'] = []
        if plan['every']:
            cfg['interval'] = plan['every']
        if plan['at']:
            row = dict(row, due=plan['at'], early=1)
        elif plan['sleep']:
            row = dict(row, due=policy.NEVER, early=0)
    # A new grant with the same name must not redirect a pending handoff.
    if (handoff and handoff['model'] in cfg['handoff_models']
            and handoff['profile'] == cfg['models'][handoff['model']]):
        cfg.update(wake_session=None, wake_mode='prompt', wake_model=handoff['model'], handoff=handoff)
        row = dict(row, due=handoff['at'], early=1)
    return row, cfg


def consume(db, selected, cfg, now):
    plan, _, _ = selected
    if cfg.get('handoff'):
        put(db, 'handoff', None)
    if plan.get('at') and plan['at'] <= now:
        put(db, 'plan', dict(plan, at=None))


def timing(row, cfg, now):
    eligible, used = policy.eligible(row, cfg, now)
    return dict(timer=None if row['due'] == policy.NEVER else row['due'],
                eligible_at=None if eligible == policy.NEVER else eligible, used_today=used,
                **{k: cfg[k] for k in ('minimum', 'interval', 'daily_limit', 'timeout')})


def conditions(db, cfg):
    selected = choices(db)
    row, current = effective(clock.state(db), cfg, selected)
    now = int(time.time())
    plan, project, handoff = selected
    pending = None
    if handoff:
        pending = dict(model=handoff['model'], file=handoff['file'], active=bool(current.get('handoff')))
    active = [name for name in signals(cfg) if interested(plan, cfg, name)]
    if not plan and cfg['wake_check']:
        active.append('check')
    return dict(model=cfg['model'], tools=cfg['tools'], access=cfg['access'], post=cfg['post'],
                wake_session=cfg['wake_session'], wake_model=cfg['wake_model'],
                handoff_models=cfg['handoff_models'], handoff=pending,
                projects=list(cfg['projects']), project=destination(cfg, project),
                signals=list(signals(cfg)), plan=dict(plan, on=active), last_signal=get(db, 'last_signal'),
                host_interval=cfg['interval'], paused=bool(row['paused']), now=now, **timing(row, current, now))


def queue_handoff(db, cfg, args):
    if args.cancel:
        if args.model is not None or args.file is not None:
            raise ValueError('use handoff --cancel alone')
        put(db, 'handoff', None)
        return
    if args.model not in cfg['handoff_models']:
        raise ValueError('choose a model from handoff_models in conditions')
    path = PurePosixPath(args.file or '')
    if (not path.parts or path.is_absolute() or '..' in path.parts or path.parts[0] == 'resident'
            or not args.file.isprintable()):
        raise ValueError('provide a note path relative to your home, outside resident/')
    put(db, 'handoff', dict(model=args.model, profile=cfg['models'][args.model], file=str(path), at=int(time.time())))


def schedule(db, cfg, args):
    now = int(time.time())
    if args.quiet_until is not None and not 0 <= args.quiet_until < policy.NEVER:
        raise ValueError('expected a Unix timestamp or a time with zone')
    for seconds, clear in ((args.after, 'cancel'), (args.every, 'host')):
        if seconds not in (None, clear) and not (isinstance(seconds, int) and 1 <= seconds < policy.NEVER - now):
            raise ValueError('expected a positive delay')
    if not (args.on or args.off or args.sleep or args.after or args.every or args.quiet_until is not None):
        put(db, 'plan', {})
        db.execute('UPDATE clock SET due=started+?, early=0', (cfg['interval'],))
        return

    offered = signals(cfg)
    plan = get(db, 'plan') or dict(at=None, every=None, sleep=False, quiet_until=0,
                                  on={'check': cfg['wake_check']} if cfg['wake_check'] else {})
    # Never renew consent to a changed source while editing a different choice.
    if set(args.on) - offered.keys() or set(args.off) - (offered.keys() | plan['on'].keys()):
        raise ValueError('choose signals from conditions')
    if set(args.on) & set(args.off):
        raise ValueError('choose either --on or --off for each signal')
    for name in args.off:
        plan['on'].pop(name, None)
    for name in args.on:
        plan['on'][name] = offered[name]
    if args.quiet_until is not None:
        plan['quiet_until'] = args.quiet_until
    if args.after is not None:
        plan['at'] = None if args.after == 'cancel' else now + args.after
    if args.sleep:
        plan.update(sleep=True, every=None)
    if args.every is not None:
        interval = None if args.every == 'host' else args.every
        plan.update(sleep=False, every=interval)
        db.execute('UPDATE clock SET due=?, early=0', (now + (interval or cfg['interval']),))
    put(db, 'plan', plan)


def run(args, paths, db, cfg):
    if paths.guild or cfg['owner'] != 'standalone':
        raise ValueError('select a resident with --home')
    if args.action == 'request':
        result = get(db, 'request')
    elif args.choice == 'conditions':
        result = conditions(db, cfg)
    elif args.choice == 'request':
        note = sys.stdin.buffer.read().decode('utf8')
        with db:
            put(db, 'request', note or None)
        return 0
    elif args.choice in ('project', 'plan', 'handoff'):
        with db:
            db.execute('BEGIN IMMEDIATE')
            if args.choice == 'plan':
                schedule(db, cfg, args)
            elif args.choice == 'handoff':
                queue_handoff(db, cfg, args)
            else:
                if args.name is not None:
                    if args.name not in cfg['projects']:
                        raise ValueError('choose a project from conditions')
                    path = cfg['projects'][args.name]
                    settings.workspace(paths, path)
                    put(db, 'project', dict(name=args.name, path=path))
                else:
                    put(db, 'project', {})
            result = conditions(db, cfg)
    else:
        if not paths.named or not cfg['post']:
            raise ValueError('local post requires a named home and host permission')
        result = post.run(args, db, paths.home)
    print(json.dumps(result, ensure_ascii=False))
    return 0
