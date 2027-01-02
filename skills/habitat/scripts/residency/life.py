"""Resident choices. A trusted host tool pins one home and exposes only `self`."""
import argparse
from datetime import datetime
import json
from pathlib import PurePosixPath
import re
import sys
import time
from types import MappingProxyType
from typing import NamedTuple

from . import clock, delivery, ledger, reminders, policy, post, settings
from .store import get, put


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
    subs.add_parser('request', help='宿主查看居民留下的便条，不代为执行')
    own = subs.add_parser('self', help='居民在自己家里的选择', description=(
        "用家里的 bin/habitat 看书桌、等待和经历，加 '?' 看生活条件和可选的做法。"
        "打开或填写 C 不实施，决定实施才在末尾单独加 '!'。self plan 等直接操作无需这个符号。"))
    actions = own.add_subparsers(dest='choice', required=True)
    actions.add_parser('open', help="打开家里的短码，加 '?' 看还有哪些去处").add_argument('words', nargs=argparse.REMAINDER)
    actions.add_parser('conditions', help='查看生活条件、许可和作息')
    actions.add_parser('request', help='从标准输入给宿主留便条，替换旧便条；空输入撤回')
    project = actions.add_parser('project', help='选择醒来的地点和交谈，省略项目名就回家', allow_abbrev=False)
    project.add_argument('name', nargs='?', help='self conditions 里的项目名')
    session = project.add_mutually_exclusive_group()
    session.add_argument('--new', action='store_true', help='以后每次醒来都新开交谈，不续聊')
    session.add_argument('--reset', action='store_true', help='恢复默认地点和交谈，单独使用')
    handoff = actions.add_parser('handoff', help='预约一次新会话，替换待交接的预约', allow_abbrev=False)
    handoff.add_argument('model', nargs='?', help='从 self conditions 的 handoff_models 选一个名字')
    handoff.add_argument('file', nargs='?', help='交接笔记相对于家的路径。只传路径，Habitat 不读笔记')
    handoff.add_argument('--cancel', action='store_true', help='撤回预约，不删笔记；单独使用')
    plan = actions.add_parser('plan', help='查看或调整日常作息与提醒', allow_abbrev=False,
                              description='不加选项只查看。只改指定的选择，不改变独立的安排 W。')
    plan.add_argument('--reset', action='store_true', help='恢复宿主默认作息，清除定时预约、作息勿扰和自选提醒；单独使用')
    rhythm = plan.add_mutually_exclusive_group()
    rhythm.add_argument('--every', type=duration, metavar='2d|host', help='定时醒来的间隔，host 沿用宿主间隔')
    rhythm.add_argument('--sleep', action='store_true', help='停止常规定时，保留预约和提醒')
    plan.add_argument('--after', type=duration, metavar='8h|cancel', help='预约下一次定时醒来，cancel 取消')
    plan.add_argument('--on', action='append', default=[], metavar='SIGNAL', help='长期提醒：填提醒名或 U、R、M 短码')
    plan.add_argument('--off', action='append', default=[], metavar='SIGNAL', help='按提醒名或短码撤下提醒')
    plan.add_argument('--quiet-until', type=deadline, metavar='TIME', help='暂停自动醒来，谢绝拜访、敲门和公会插话。填带时区的时间或 Unix 秒，0 结束作息勿扰')
    plan.add_argument('--once', action='append', default=[], metavar='CODE', help='只等一次：U 的私信、R 的来信或提到 M 的回音')
    plan.add_argument('--knocks', choices=('on', 'off'), help='接受或谢绝本机敲门')
    actions.add_parser('knock', help='尝试敲门，不传文字，不报告对方是否在家').add_argument('who', metavar='⟬U3⟭')
    post.commands(actions)


class Choices(NamedTuple):
    plan: dict
    project: dict | None
    handoff: dict | None
    outlook: ledger.Outlook = ledger.Outlook()


class Intent(NamedTuple):
    row: dict | None
    settings: MappingProxyType
    handoff: dict | None


def choices(db):
    plan = get(db, 'plan', {})
    return Choices(plan, get(db, 'project'), get(db, 'handoff'), ledger.outlook(db, plan))


def signals(cfg):
    return cfg['signals'] | ({'check': cfg['wake_check']} if cfg['wake_check'] else {})


def interested(plan, cfg, name):
    # Consent is to a particular source, not to whatever reuses its local name.
    return name in plan.get('on', {}) and plan['on'][name] == signals(cfg).get(name)


def destination(cfg, project):
    if project and 'name' in project and project['path'] == cfg['projects'].get(project['name']):
        return project['name']
    return None


def effective(row, host, selected):
    plan, project, handoff, outlook = selected
    cfg = dict(host, quiet_until=outlook.quiet)
    if project is not None:
        cfg['workspace'] = cfg['projects'].get(destination(cfg, project), '')
        if project.get('new'):
            cfg.update(wake_session=None, wake_mode='prompt')
    if plan:
        if not interested(plan, cfg, 'check'):
            cfg['wake_check'] = []
        if plan['every']:
            cfg['interval'] = plan['every']
        if row and plan['at']:
            row = dict(row, due=plan['at'], early=1)
        elif row and plan['sleep']:
            row = dict(row, due=policy.NEVER, early=0)
    # A new grant with the same name must not redirect a pending handoff.
    if (handoff and handoff['model'] in cfg['handoff_models']
            and handoff['profile'] == cfg['models'][handoff['model']]):
        cfg.update(wake_session=None, wake_mode='prompt', wake_model=handoff['model'])
        if row:
            row = dict(row, due=handoff['at'], early=1)
    else:
        handoff = None
    if row and outlook.pending:
        row = dict(row, due=outlook.first, early=1)
    return Intent(row, MappingProxyType(cfg), handoff)


def consume(db, selected, intent, now, signal):
    if selected.outlook.pending:
        ledger.claim(db, selected.outlook.pending)
    plan = selected.plan
    if signal or get(db, 'last_signal'):
        put(db, 'last_signal', signal)
    if intent.handoff:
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
    row = clock.state(db) if clock.installed(db) else None
    row, current, active_handoff = effective(row, cfg, selected)
    now = int(time.time())
    plan, project, handoff, outlook = selected
    pending = None
    if handoff:
        pending = dict(model=handoff['model'], file=handoff['file'], active=bool(active_handoff))
    active = [name for name in signals(cfg) if interested(plan, cfg, name)]
    if not plan and cfg['wake_check']:
        active.append('check')
    fresh = bool(project and project.get('new'))
    return dict(model=cfg['model'], tools=cfg['tools'], access=cfg['access'],
                wake_session=None if fresh else cfg['wake_session'], new_session=fresh, wake_model=cfg['wake_model'],
                handoff_models=cfg['handoff_models'], handoff=pending,
                projects=list(cfg['projects']), project=destination(cfg, project),
                signals=list(signals(cfg)), plan=reminders.display(plan, active), last_signal=get(db, 'last_signal'),
                doorbell=cfg['doorbell'], mail=cfg['mail'],
                quiet_until=outlook.quiet, host_interval=cfg['interval'], now=now,
                **(dict(paused=bool(row['paused']), **timing(row, current, now)) if row else {'clock': None}))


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


def plan_changes(args):
    return bool(args.knocks or args.once or args.on or args.off or args.sleep or args.after is not None or args.every is not None
                or args.quiet_until is not None)


def viewing(args):
    return args.choice == 'conditions' or (args.choice == 'plan' and not args.reset and not plan_changes(args))


def schedule(db, cfg, args):
    now = int(time.time())
    if args.quiet_until is not None and not 0 <= args.quiet_until < policy.NEVER:
        raise ValueError('expected a Unix timestamp or a time with zone')
    for seconds, clear in ((args.after, 'cancel'), (args.every, 'host')):
        if seconds not in (None, clear) and not (isinstance(seconds, int) and 1 <= seconds < policy.NEVER - now):
            raise ValueError('expected a positive delay')
    if args.reset:
        if plan_changes(args):
            raise ValueError('use --reset alone')
        put(db, 'plan', {})
        clock.reschedule(db, now, cfg['interval'], reset=True)
        return

    offered = signals(cfg)
    plan = get(db, 'plan') or dict(at=None, every=None, sleep=False, quiet_until=0,
                                  on={'check': cfg['wake_check']} if cfg['wake_check'] else {})
    reminders.update(plan, args)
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
        clock.reschedule(db, now, interval or cfg['interval'])
    put(db, 'plan', plan)


def choose_project(db, cfg, paths, name, *, new=False, reset=False):
    if reset and name is not None:
        raise ValueError('use project --reset alone')
    project = {'new': new}
    if name is not None:
        if name not in cfg['projects']:
            raise ValueError('choose a project from conditions')
        path = cfg['projects'][name]
        settings.workspace(paths, path)
        project.update(name=name, path=path)
    put(db, 'project', None if reset else project)
    if cfg['wake_session'] and not new:
        # A one-off handoff must not mask a conflict on the regular route.
        regular = choices(db)._replace(handoff=None)
        delivery.wake_route(paths, effective(None, cfg, regular).settings)


def run(args, paths, db, cfg):
    if args.action == 'request':
        result = get(db, 'request')
    elif viewing(args):
        with db:
            db.execute('BEGIN')
            result = conditions(db, cfg)
    elif args.choice == 'read' and args.letter.startswith('⟬T'):
        if args.letter != cfg['wake_session']:
            raise ValueError('not your configured wake session')
        result = dict(session=args.letter, wake_session=not (get(db, 'project') or {}).get('new'))
    elif args.choice == 'request':
        note = sys.stdin.buffer.read().decode('utf8')
        with db:
            put(db, 'request', note or None)
        return 0
    elif args.choice == 'knock':
        reminders.knock(paths, cfg, args.who)
        result = '已尝试敲门。不保证对方听见。'
    elif args.choice in ('project', 'plan', 'handoff'):
        if args.choice == 'plan':
            reminders.prepare(paths, cfg, args)
        with db:
            db.execute('BEGIN IMMEDIATE')
            if args.choice == 'plan':
                schedule(db, cfg, args)
            elif args.choice == 'handoff':
                queue_handoff(db, cfg, args)
            else:
                choose_project(db, cfg, paths, args.name, new=args.new, reset=args.reset)
            result = conditions(db, cfg)
            if args.choice == 'plan' and args.arrived:
                result['arrived'] = args.arrived
    else:
        if not paths.named:
            raise ValueError('historical letters require the original named home')
        result = post.run(args, db, paths.home)
    print(json.dumps(result, ensure_ascii=False))
    return 0
