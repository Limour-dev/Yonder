"""Settle and visit residents, or schedule independent wake-ups."""
import argparse
import json
import os
import signal
import sqlite3
import sys
import time
import tomllib

from .residency.settings import Paths
from .residency import clock, delivery, harness, homes, life, listener, policy, positions, settings, store
from .residency import language, ledger, wishes


def init(paths, work):
    root = paths.home / 'resident'
    work = '' if work is None else settings.workspace(paths, work)
    if paths.named:
        settings.private(root, directory=True)
    else:
        root.mkdir(mode=0o700)
        store.create(root, work)
    with store.open_home(root) as db, db:
        db.execute('BEGIN IMMEDIATE')
        if clock.installed(db):
            raise ValueError('clock already exists; do not repeat init')
        cfg = settings.config(root)
        if work and cfg['workspace'] != str(work):
            settings.set_workspace(root, work)
        now = int(time.time())
        clock.install(db, now + (life.choices(db).plan.get('every') or 0))


def check_wake(paths, db, cfg, stopping, row, now):
    options = harness.check_args(paths, cfg)
    if not clock.begin_check(db):
        return 'idle', None
    timeout = min(cfg['check_timeout'], row['due'] - now)
    result, _, data = harness.session(db, options, timeout, stopping, checking=True)
    if not clock.end_check(db, row['result']):
        return 'stopped', None
    if result != 'ok':
        return ('stopped' if result == 'stopped' else 'check_' + result), None
    return policy.parse_check(data)


def checked_plan(db, row, cfg, now, decision, reasons):
    reason, reminders = '', ()
    if decision == 'wake' and now < row['due']:
        reason, reminders = clock.pending_reasons(db, reasons, cfg['repeat_after'], now)
    return policy.decide(row, cfg, now, check=(decision, reason, reminders))


def choose_plan(paths, db, intent, stopping, event):
    row, cfg, handoff = intent
    now = int(time.time())
    plan = policy.decide(row, cfg, now, event=event, handoff=handoff)
    if stopping():
        return policy.Plan('idle')
    if plan.action != 'check':
        return plan
    decision, reasons = check_wake(paths, db, cfg, stopping, row, now)
    if stopping():
        return policy.Plan('stopped')
    # A slow check may cross the appointment, UTC midnight or a clock adjustment.
    return checked_plan(db, row, cfg, int(time.time()), decision, reasons)


def tick(paths, db, host, stopping, *, refresh=None):
    now = int(time.time())
    if ledger.exists(db) and not stopping():
        row = clock.state(db)
        if not row['paused'] and row['result'] not in ('running', 'checking', 'stopping'):
            wishes.observe(paths, db, host, now, stopping)
    selected = life.choices(db)
    intent = life.effective(clock.state(db), host, selected)
    row, cfg, handoff = intent
    if refresh is None and policy.can_start(row, cfg, now, event=True):
        refresh = life.reminders.pending(paths, db, cfg, selected.plan)
    event = refresh is not None
    if not policy.can_start(row, cfg, now, event=event) or stopping():
        return 'idle'
    root = paths.home / 'resident'
    # A pause followed by resume invalidates even an otherwise eligible tick
    # while a predicate or the backend probe is in flight.
    generation = positions.pause_generation(db)

    def cancelled():
        return (stopping() or positions.pause_generation(db) != generation or settings.config(root) != host
                or life.choices(db) != selected)

    plan = choose_plan(paths, db, intent, stopping, event)
    if plan.action != 'wake':
        return plan.action
    destination, work = delivery.wake_route(paths, cfg)
    decision = destination.probe(db, cancelled, row['result'], work)
    if decision != 'ready':
        return decision
    snapshot = {}
    if event:
        # Recheck from the same cursor: the resident may have read the mail meanwhile.
        batch = refresh()
        if batch is None:
            return 'idle'
        acknowledge, snapshot = batch
    now = int(time.time())
    if cancelled() or not policy.can_start(row, cfg, now, event=event):
        return 'idle'
    if delivery.wake_route(paths, cfg) != (destination, work):
        return 'idle'
    if pending := selected.outlook.pending:
        codes = ' '.join(dict.fromkeys(ledger.code(w) for _, w in pending))
        snapshot['notice'] = (snapshot.get('notice') or '') + '\n等到了 · ' + codes
    prompt = harness.wake_prompt(paths, plan.trigger, cfg, handoff, snapshot.get('notice'))
    # Commit all effects together before spawning. An ambiguous start still spends a slot.
    with db:
        db.execute('BEGIN IMMEDIATE')
        if cancelled() or not clock.claim(db, policy.charge(row, cfg, now)):
            return 'idle'
        life.consume(db, selected, intent, now, snapshot.get('signal'))
        undo = acknowledge() if event else None
    rooms = [e['room_id'] for e in snapshot.get('events', ()) if e['kind'] == 'dm']
    hearing = {}
    if rooms and snapshot.get('notice'):
        hearing = dict(rooms=rooms, owner=cfg['signals'][snapshot['signal']]['owner'], node=snapshot['node_id'])
    result, code, _ = destination.wake(db, work, prompt, cfg['timeout'], stopping, hearing=hearing)
    end = int(time.time())
    with db:
        db.execute('BEGIN IMMEDIATE')
        if undo and result == 'launch_error' and positions.pause_generation(db) == generation:
            undo()  # No child existed. Keep the charge, but retry this cursor after restart.
        if pending:
            ledger.finish(db, pending, result)
        return clock.finish(db, result, code, plan.reminders, end + cfg['repeat_after'], end)


def dispatch(args, paths, db, stopping):
    root = paths.home / 'resident'
    action = args.action
    if action == 'self' and args.choice == 'open':
        return language.open_home(paths, db, settings.config(root), args.words)
    if action in ('self', 'request'):
        return life.run(args, paths, db, settings.config(root))
    if action == 'models':
        cfg = life.effective(None, settings.config(root), life.choices(db)).settings
        work = harness.wake_directory(paths, cfg)
        print(json.dumps(delivery.select(root).inspect('models', work), ensure_ascii=False))
        return 0
    if action != 'check' and not clock.installed(db):
        raise ValueError('no clock installed; use init to add a paused clock')
    if action == 'resume':
        settings.config(root)
        clock.resume(db)
        return 0
    if action == 'pause':
        clock.pause(db)
        return 0
    if action == 'reset-events':
        clock.reset_events(db)
        return 0
    if action == 'status':
        host = settings.config(root)
        row, cfg, handoff = life.effective(clock.state(db), host, life.choices(db))
        timing = life.timing(row, cfg, int(time.time()))
        print(json.dumps(dict(row, due=timing['timer'], host_interval=host['interval'], **timing,
                              wake_model=cfg['wake_model'], handoff_pending=bool(handoff),
                              wake_check_enabled=bool(cfg['wake_check']),
                              wake_event_rules=sum(len(s['events']) for s in cfg['signals'].values()))))
        return 0
    if action == 'check':
        cfg = settings.config(root)
        for work in cfg['projects'].values():
            settings.workspace(paths, work)
        harness.wake_directory(paths, cfg)  # Validate the default as well as the current choice.
        selected = life.choices(db)._replace(handoff=None)
        regular = life.effective(None, cfg, selected).settings
        destination, _ = delivery.wake_route(paths, regular)
        harness.wake_prompt(paths, '', regular)
        if cfg['wake_check']:
            harness.check_args(paths, cfg)
        print(f'local configuration checked; {destination.name} not contacted')
        return 0
    lock_name = listener.lock_name(args.signal) if action == 'listen' else 'clock.lock'
    with clock.lock(root, lock_name) as acquired:
        if not acquired:
            if action == 'tick':
                print('busy')
                return 0
            raise ValueError('another runner is active') from None
        if action == 'listen':
            return listener.listen(paths, db, settings.config(root), stopping, tick=tick, signal=args.signal)
        if action == 'recover':
            clock.recover(db)
            return 0
        result = tick(paths, db, settings.config(root), stopping)
    print(result)
    return int(result not in ('idle', 'ok', *delivery.DEFERRED))


def run(argv):
    if argv[:1] == ['--self-entry'] and len(argv) >= 2:
        argv = homes.self_command(argv[1], argv[2:])
    parser = argparse.ArgumentParser(prog='habitat', description=__doc__, allow_abbrev=False)
    parser.add_argument('--home', help='absolute resident home')
    subs = parser.add_subparsers(dest='action', required=True)
    homes.commands(subs)
    life.commands(subs)
    for name, help_text in {
        'init': 'create a paused clock',
        'check': 'validate local files and configuration without contacting the backend',
        'status': 'show clock and usage',
        'pause': 'pause wake-ups and stop local waiting, not the backend itself',
        'resume': 'allow future wake-ups; does not run tick or restart listeners',
        'tick': 'check once; may start a paid model session; a failed preflight does not spend a clock slot',
        'listen': 'watch subscribed Yonder events until paused or interrupted (host only)',
        'reset-events': 'while paused, discard listener positions after rechecking originals',
        'recover': 'after stopping orphaned processes, mark an interrupted clock paused',
    }.items():
        sub = subs.add_parser(name, help=help_text, description=help_text)
        if name == 'listen':
            sub.add_argument('--signal', required=True, help='name from [signals.NAME]; listens only when the resident opts in')
        if name == 'init':
            sub.add_argument('--workspace', help='authorized absolute directory; defaults to the resident home')
    args = parser.parse_args(argv)
    os.umask(0o077)
    if os.name != 'posix':
        parser.error('resident needs a POSIX host (e.g. Linux)')
    if args.action in ('deliver', 'settle', 'residents', 'visit') or (args.action == 'sessions' and args.name is not None):
        if args.home is not None:
            parser.error('named commands do not accept a second home')
        return homes.run(args)
    paths = Paths.select(args)
    if args.action == 'install':
        homes.install(paths.home)
        return 0
    if args.action == 'sessions':
        homes.check(paths.home)
        return homes.sessions(paths.home, args.session)
    settings.private(paths.home, directory=True)
    root = paths.home / 'resident'
    if not hasattr(os, 'waitid') or not hasattr(os, 'WNOWAIT'):
        parser.error('resident needs waitid with WNOWAIT (e.g. Linux)')
    if args.action == 'init':
        init(paths, args.workspace)
        return 0
    settings.private(root, directory=True)
    stopped = False

    def stop(*_):
        nonlocal stopped
        stopped = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    readonly = args.action in ('status', 'models', 'check', 'request') or (args.action == 'self' and life.viewing(args))
    with store.open_home(root, readonly=readonly) as db:
        return dispatch(args, paths, db, lambda: stopped)


def main(argv):
    try:
        return run(argv)
    except tomllib.TOMLDecodeError:
        sys.exit('invalid resident.toml')
    except (OSError, sqlite3.Error) as exc:
        sys.exit(f'resident storage or process error: {type(exc).__name__}')
    except ValueError as exc:
        sys.exit(str(exc))
