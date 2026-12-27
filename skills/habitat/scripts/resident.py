"""Settle and visit residents, or schedule independent wake-ups."""
import argparse
from contextlib import closing
import json
import os
import signal
import sqlite3
import sys
import time
import tomllib

from .residency.settings import Paths
from .residency import clock, delivery, harness, homes, life, listener, policy, positions, settings


def init(paths, owner, work, port=None):
    root = paths.home / 'resident'
    if work is None and paths.guild:
        raise ValueError('use --home to wake at home; never start in a credential directory')
    work = '' if work is None else settings.workspace(paths, work)
    if port is not None and (not paths.guild or not 1 <= port <= 65535):
        raise ValueError('use a valid loopback port with --member')
    harness.verify_owner(paths, owner, port)
    root.mkdir(mode=0o700, exist_ok=paths.named)
    settings.private(root, directory=True)
    if os.path.lexists(root / 'clock.db'):
        raise ValueError('clock already exists; do not repeat init')
    text = settings.CONFIG.format(owner=json.dumps(owner), port=f'port = {port}' if port else '# port = 8787',
                                  workspace=json.dumps(str(work), ensure_ascii=False))
    with (root / 'resident.toml').open('x', encoding='utf8') as stream:
        stream.write(text)
    (root / 'clock.db').touch(exist_ok=False)
    with closing(sqlite3.connect(root / 'clock.db')) as db, db:
        db.executescript('''
            BEGIN IMMEDIATE;
            CREATE TABLE clock (
                paused INTEGER NOT NULL CHECK (paused IN (0,1)), day INTEGER NOT NULL, used INTEGER NOT NULL,
                started INTEGER NOT NULL, due INTEGER NOT NULL,
                result INTEGER NOT NULL CHECK (result BETWEEN 0 AND 9), exit_code INTEGER,
                early INTEGER NOT NULL CHECK (early IN (0,1))
            ) STRICT;
            CREATE TABLE reminders (digest BLOB PRIMARY KEY, expires INTEGER NOT NULL) STRICT, WITHOUT ROWID;
            CREATE INDEX reminders_expiry ON reminders(expires);
            CREATE TABLE listener (
                id INTEGER PRIMARY KEY CHECK(id=1), generation INTEGER NOT NULL, positions TEXT NOT NULL
            ) STRICT;
            INSERT INTO listener VALUES (1,0,'{}');
            INSERT INTO clock VALUES (1, 0, 0, 0, 0, 0, NULL, 0);
        ''')
        db.execute(f'PRAGMA user_version={clock.CLOCK_VERSION}')


def check_wake(paths, db, cfg, stopping, row, now):
    options = harness.check_args(paths, cfg)
    with db:
        if not db.execute("UPDATE clock SET result=2 WHERE paused=0").rowcount:
            return 'idle', None
    timeout = min(cfg['check_timeout'], row['due'] - now)
    result, _, data = harness.session(db, options, timeout, stopping, checking=True)
    with db:
        previous = clock.RESULTS.index(row['result'])
        if not db.execute('UPDATE clock SET result=? WHERE result=2', (previous,)).rowcount:
            # A pause cancels the decision even if a resume raced with cleanup.
            db.execute('UPDATE clock SET result=?', (previous,))
            return 'stopped', None
    if result != 'ok':
        return ('stopped' if result == 'stopped' else 'check_' + result), None
    return policy.parse_check(data)


def checked_plan(db, row, cfg, now, decision, reasons):
    reason, reminders = '', ()
    if decision == 'wake' and now < row['due']:
        reason, reminders = clock.pending_reasons(db, reasons, cfg['repeat_after'], now)
    return policy.decide(row, cfg, now, check=(decision, reason, reminders))


def tick(paths, db, cfg, stopping, *, refresh=None):
    now = int(time.time())
    host = cfg
    selected = life.choices(db)
    row, cfg = life.effective(clock.state(db), host, selected)
    event = refresh is not None
    if not policy.can_start(row, cfg, now, event=event) or stopping():
        return 'idle'
    root = paths.home / 'resident'
    # A pause followed by resume invalidates even an otherwise eligible tick
    # while owner verification, a predicate or the backend probe is in flight.
    generation = positions.pause_generation(db)

    def cancelled():
        return (stopping() or positions.pause_generation(db) != generation or settings.config(root) != host
                or life.choices(db) != selected)

    harness.verify_owner(paths, cfg['owner'], cfg['port'])
    now = int(time.time())
    plan = policy.decide(row, cfg, now, event=event)
    if stopping():
        return 'idle'
    if plan.action == 'check':
        decision, reasons = check_wake(paths, db, cfg, stopping, row, now)
        if stopping():
            return 'stopped'
        # A slow check may cross the appointment, UTC midnight or a clock adjustment.
        now = int(time.time())
        plan = checked_plan(db, row, cfg, now, decision, reasons)
    if plan.action != 'wake':
        return plan.action
    destination = delivery.wake_target(root, cfg)
    work = harness.wake_directory(paths, cfg)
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
    elif cfg['wake_check'] == settings.BUILTIN and now < row['due']:
        summary = harness.query(paths, cfg['port'], 'attention')
        reasons = policy.wake_reasons(summary)
        plan = checked_plan(db, row, cfg, int(time.time()), 'wake' if reasons else 'idle', reasons)
        if plan.action != 'wake':
            return plan.action
        snapshot = {'chat': summary}
    now = int(time.time())
    if cancelled() or not policy.can_start(row, cfg, now, event=event):
        return 'idle'
    if (delivery.wake_target(root, cfg) != destination
            or harness.wake_directory(paths, cfg) != work):
        return 'idle'
    message = harness.wake_prompt(paths, plan.trigger)
    if handoff := cfg.get('handoff'):
        note = json.dumps(handoff['file'], ensure_ascii=False)
        message += f'\n这是你为自己开启的新会话。交接笔记在家中，相对路径为 {note}。'
    charge = policy.charge(row, cfg, now)
    # Commit before spawning: even an ambiguous start spends one slot. The file
    # lock spans the child lifetime, but pause/status do not need that lock.
    with db:
        db.execute('BEGIN IMMEDIATE')
        if cancelled():
            return 'idle'
        claimed = db.execute('''UPDATE clock SET day=?, used=?, started=?, due=?,
                              result=1, exit_code=NULL, early=0 WHERE paused=0''', charge)
        if claimed.rowcount:
            life.consume(db, selected, cfg, now)
            if snapshot.get('signal') or life.get(db, 'last_signal'):
                life.put(db, 'last_signal', snapshot.get('signal'))
        if claimed.rowcount and event:
            undo_batch = acknowledge()
    if not claimed.rowcount:
        return 'idle'
    with harness.receipt(paths, cfg['owner'], plan.trigger, snapshot, message) as prompt:
        result, code, _ = destination.wake(db, work, prompt, cfg['timeout'], stopping)
    end = int(time.time())
    with db:
        db.execute('BEGIN IMMEDIATE')
        if event and result == 'launch_error':
            # No child existed. Keep the charge but let a restarted listener
            # re-query this batch. Never do this after an uncertain delivery.
            if positions.pause_generation(db) == generation:
                undo_batch()
        finished = db.execute('UPDATE clock SET result=?, exit_code=? WHERE result=1',
                              (clock.RESULTS.index(result), code))
        if not finished.rowcount:
            # A pause won the race with a clean exit. Keep the original charge and due time.
            db.execute("UPDATE clock SET result=4")
            return 'stopped'
        if result == 'ok' and plan.reminders:
            db.execute('DELETE FROM reminders WHERE expires<=?', (end,))
            db.executemany('INSERT OR REPLACE INTO reminders VALUES (?, ?)',
                           ((digest, end + cfg['repeat_after']) for digest in plan.reminders))
    return result


def dispatch(args, paths, db, stopping):
    root = paths.home / 'resident'
    action = args.action
    if action in ('self', 'request'):
        return life.run(args, paths, db, settings.config(root))
    if action in ('pause', 'resume'):
        if action == 'resume':
            settings.config(root)  # Keep pause available even with a retired or broken config.
        with db:
            db.execute('UPDATE clock SET paused=?', (action == 'pause',))
            if action == 'pause':
                db.execute('UPDATE clock SET result=3 WHERE result IN (1,2)')
                db.execute('UPDATE listener SET generation=generation+1')
        return 0
    if action == 'reset-events':
        with db:
            if not clock.state(db)['paused']:
                raise ValueError('pause before reset-events')
            db.execute("UPDATE listener SET generation=generation+1, positions='{}'")
        return 0
    if action == 'status':
        host = settings.config(root)
        row, cfg = life.effective(clock.state(db), host, life.choices(db))
        timing = life.timing(row, cfg, int(time.time()))
        print(json.dumps(dict(row, due=timing['timer'], host_interval=host['interval'], **timing,
                              wake_model=cfg['wake_model'], handoff_pending=bool(cfg.get('handoff')),
                              wake_check_enabled=bool(cfg['wake_check']),
                              wake_event_rules=len(cfg['wake_events']) + sum(
                                  len(s['events']) for s in cfg['signals'].values()))))
        return 0
    if action == 'check':
        cfg = settings.config(root)
        harness.environment(paths)
        for work in cfg['projects'].values():
            settings.workspace(paths, work)
        destination = delivery.wake_target(root, cfg)
        harness.wake_directory(paths, cfg)
        harness.wake_prompt(paths, '')
        if cfg['wake_check']:
            harness.check_args(paths, cfg)
        print(f'local configuration checked; {destination.name} not contacted')
        return 0
    lock_name = 'listen.lock' if action == 'listen' else 'clock.lock'
    if action == 'listen' and args.signal:
        lock_name = listener.lock_name(args.signal)
    with clock.lock(root, lock_name) as acquired:
        if not acquired:
            if action == 'tick':
                print('busy')
                return 0
            raise ValueError('another runner is active') from None
        if action == 'listen':
            return listener.listen(paths, db, settings.config(root), stopping, tick=tick, signal=args.signal)
        if action == 'recover':
            (root / 'wake-after').unlink(missing_ok=True)
            (root / 'wake-trigger').unlink(missing_ok=True)
            with db:
                db.execute('UPDATE clock SET result=5, paused=1 WHERE result IN (1,2,3)')
            return 0
        result = tick(paths, db, settings.config(root), stopping)
    print(result)
    return int(result not in ('idle', 'ok', *delivery.DEFERRED))


def run(argv):
    if argv[:1] == ['--self-entry'] and len(argv) >= 2:
        argv = homes.self_command(argv[1], argv[2:])
    parser = argparse.ArgumentParser(prog='habitat', description=__doc__, allow_abbrev=False)
    target = parser.add_mutually_exclusive_group()
    target.add_argument('--home', help='absolute resident home')
    target.add_argument('--member', help='absolute single-member directory for dedicated Yonder delivery')
    subs = parser.add_subparsers(dest='action', required=True)
    homes.commands(subs)
    life.commands(subs)
    for name, help_text in {
        'identity': 'show online node and owner IDs for host setup only',
        'init': 'create a paused clock; verify owner when using Yonder',
        'probe': 'query Yonder attention counts without a model or scheduler',
        'check': 'validate local files and configuration without contacting the backend',
        'status': 'show clock and usage',
        'pause': 'pause wake-ups and stop local waiting, not the backend itself',
        'resume': 'allow future wake-ups',
        'tick': 'check once; defer without charge if the backend is busy or unavailable',
        'listen': 'watch subscribed Yonder events until paused or interrupted (host only)',
        'reset-events': 'while paused, discard listener positions after rechecking originals',
        'recover': 'after stopping orphaned processes, mark an interrupted clock paused',
    }.items():
        sub = subs.add_parser(name, help=help_text, description=help_text)
        if name == 'listen':
            sub.add_argument('--signal', help='host-approved signal in this resident’s home')
        if name in ('identity', 'init'):
            sub.add_argument('--port', type=int, help='override the member loopback port')
        if name == 'init':
            sub.add_argument('--workspace', help='authorized absolute directory; default: home')
            sub.add_argument('--owner', help='verified guild_id:member_id from habitat identity (Yonder only)')
    args = parser.parse_args(argv)
    os.umask(0o077)
    if os.name != 'posix':
        parser.error('resident needs a POSIX host (e.g. Linux)')
    if args.action in ('settle', 'residents', 'visit') or (args.action == 'sessions' and args.name is not None):
        if args.home is not None or args.member is not None:
            parser.error('named commands do not accept a second home')
        return homes.run(args)
    paths = Paths.select(args)
    if args.action == 'install':
        if paths.guild:
            parser.error('install requires --home')
        homes.install(paths.home)
        return 0
    if args.action == 'sessions':
        homes.check(paths.home)
        return homes.sessions(paths.home, args.session)
    if not paths.guild and args.action in ('identity', 'probe'):
        parser.error('this action needs a Yonder identity')
    settings.private(paths.home, directory=True)
    root = paths.home / 'resident'
    if args.action in ('identity', 'probe'):
        if args.action == 'identity':
            me = harness.query(paths, args.port, 'me')
            print(f"node {me['node_id']}\nowner {me['guild_id']}:{me['member_id']}")
            return 0
        port = None
        if root.exists():
            settings.private(root, directory=True)
            cfg = settings.config(root)
            port = cfg['port']
            harness.verify_owner(paths, cfg['owner'], port)
        reasons = policy.wake_reasons(harness.query(paths, port, 'attention'))
        print(json.dumps({'wake': True, 'reasons': reasons} if reasons else False, ensure_ascii=False))
        return 0
    if not hasattr(os, 'waitid') or not hasattr(os, 'WNOWAIT'):
        parser.error('resident needs waitid with WNOWAIT (e.g. Linux)')
    if args.action == 'init':
        if (not paths.guild and args.owner is not None) or (paths.guild and not args.owner):
            parser.error('use --home alone, or --member with --owner from habitat identity')
        init(paths, args.owner or 'standalone', args.workspace, args.port)
        return 0
    settings.private(root, directory=True)
    if (not paths.guild and args.action == 'self' and args.choice == 'conditions'
            and not os.path.lexists(root / 'clock.db') and not os.path.lexists(root / 'resident.toml')):
        print(json.dumps({'clock': None}))
        return 0
    stopped = False

    def stop(*_):
        nonlocal stopped
        stopped = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    database = root / 'clock.db'
    settings.private(database)
    mode = 'ro' if args.action in ('status', 'check') else 'rw'
    with closing(sqlite3.connect(database.as_uri() + '?mode=' + mode, uri=True)) as db:
        db.row_factory = sqlite3.Row
        if db.execute('PRAGMA user_version').fetchone()[0] != clock.CLOCK_VERSION:
            raise ValueError('unsupported resident clock; keep the data and use the matching Skill')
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
