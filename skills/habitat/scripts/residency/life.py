"""Resident choices. A trusted host tool pins one home and exposes only `self`."""
import json
import sys
import time

from . import clock, policy, post, settings


def commands(subs):
    subs.add_parser('request', help='host: inspect the current request, without acting on it')
    own = subs.add_parser('self', help='resident choices in the home selected by the host')
    actions = own.add_subparsers(dest='choice', required=True)
    actions.add_parser('conditions', help='see grants and plans, not host files or credentials')
    actions.add_parser('request', help='replace a private note to the host from stdin; empty withdraws')
    project = actions.add_parser('project', help='choose where to wake; omit the name to return home')
    project.add_argument('name', nargs='?')
    plan = actions.add_parser('plan', help='replace the wake plan; no arguments restores the host schedule')
    timer = plan.add_mutually_exclusive_group()
    timer.add_argument('--after', type=int, metavar='SECONDS', help='one appointment, then regular intervals')
    timer.add_argument('--every', type=int, metavar='SECONDS')
    timer.add_argument('--sleep', action='store_true', help='no timer; only the selected signals')
    plan.add_argument('--on', action='append', default=[], metavar='SIGNAL')
    plan.add_argument('--quiet-until', type=int, default=0, metavar='UNIX_SECONDS')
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
    return get(db, 'plan', {}), get(db, 'project')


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
    plan, project = selected
    if not plan and project is None:
        return row, cfg
    cfg = dict(cfg, quiet_until=plan.get('quiet_until', 0))
    if project is not None:
        cfg['workspace'] = cfg['projects'].get(destination(cfg, project), '')
    if plan:
        if not interested(plan, cfg, 'check'):
            cfg['wake_check'] = []
        if plan['every']:
            cfg['interval'] = plan['every']
        if plan['sleep']:
            row = dict(row, due=policy.NEVER)
        elif plan['at']:
            row = dict(row, due=plan['at'], early=1)
    return row, cfg


def consume(db, selected, now):
    plan, _ = selected
    if plan.get('at') and plan['at'] <= now:
        put(db, 'plan', dict(plan, at=None))


def conditions(db, cfg):
    selected = choices(db)
    row, current = effective(clock.state(db), cfg, selected)
    now = int(time.time())
    eligible, used = policy.eligible(row, current, now)
    plan, project = selected
    if plan:
        plan = dict(plan, on=[name for name in plan['on'] if interested(plan, cfg, name)])
    return dict(model=cfg['model'], tools=cfg['tools'], access=cfg['access'], post=cfg['post'],
                projects=list(cfg['projects']), project=destination(cfg, project),
                signals=list(signals(cfg)), plan=plan, last_signal=get(db, 'last_signal'),
                paused=bool(row['paused']), now=now, timer=None if row['due'] == policy.NEVER else row['due'],
                eligible_at=None if eligible == policy.NEVER else eligible, used_today=used,
                **{k: cfg[k] for k in ('minimum', 'interval', 'daily_limit', 'timeout')})


def schedule(db, cfg, args):
    now = int(time.time())
    if not 0 <= args.quiet_until < policy.NEVER:
        raise ValueError('expected a Unix timestamp')
    for seconds in (args.after, args.every):
        if seconds is not None and not 1 <= seconds < policy.NEVER - now:
            raise ValueError('expected a positive delay')
    offered = signals(cfg)
    if set(args.on) - offered.keys():
        raise ValueError('choose signals from conditions')
    at = now + args.after if args.after else None
    plan = dict(at=at, every=args.every, sleep=args.sleep, quiet_until=args.quiet_until,
                on={name: offered[name] for name in args.on})
    if not any(plan.values()):
        plan = {}
    put(db, 'plan', plan)
    if args.every:
        db.execute('UPDATE clock SET due=?, early=0', (now + args.every,))
    else:
        db.execute('UPDATE clock SET due=started+?, early=0', (cfg['interval'],))


def run(args, paths, db, cfg):
    if paths.key is not None or cfg['owner'] != 'standalone':
        raise ValueError('select a resident with HABITAT_HOME')
    if args.action == 'request':
        result = get(db, 'request')
    elif args.choice == 'conditions':
        result = conditions(db, cfg)
    elif args.choice == 'request':
        note = sys.stdin.buffer.read().decode('utf8')
        with db:
            put(db, 'request', note or None)
        return 0
    elif args.choice in ('project', 'plan'):
        with db:
            db.execute('BEGIN IMMEDIATE')
            if args.choice == 'plan':
                schedule(db, cfg, args)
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
        result = post.run(args, db, paths.home.name)
    print(json.dumps(result, ensure_ascii=False))
    return 0
