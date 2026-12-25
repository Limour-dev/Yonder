"""Run a resident CLI on a timer or on explicitly subscribed events."""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import secrets
import signal
import sqlite3
import sys
import time
import tomllib

from .client.client_paths import MemberPaths, delivery_code
from .residency import clock, harness, listener, policy, positions, settings


def init(paths, preset, owner, work):
    root = paths.home / 'resident'
    work = settings.workspace(paths, work)
    extra = ['YONDER_PORT'] if 'YONDER_PORT' in os.environ else []
    harness.verify_owner(paths, owner, extra)
    root.mkdir(mode=0o700)
    text = settings.CONFIG.format(command=json.dumps(settings.PRESETS[preset]), owner=json.dumps(owner),
                                  pass_env=json.dumps(extra), workspace=json.dumps(str(work), ensure_ascii=False))
    (root / 'resident.toml').write_text(text, encoding='utf8')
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
    options = harness.launch_args(paths, cfg, checking=True)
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


def tick(paths, db, cfg, stopping, *, acknowledge=None, refresh=None):
    now = int(time.time())
    row = clock.state(db)
    event = acknowledge is not None
    if not policy.can_start(row, cfg, now, event=event) or stopping():
        return 'idle'
    root = paths.home / 'resident'
    # A pause followed by resume invalidates even an otherwise eligible tick
    # while owner verification, a predicate or private prefetch is in flight.
    generation = positions.pause_generation(db)

    def cancelled():
        return stopping() or positions.pause_generation(db) != generation or settings.config(root) != cfg

    harness.verify_owner(paths, cfg['owner'], harness.check_env(cfg))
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
    fallback, port = False, None
    if cfg['command'] == 'pi-web':
        port = harness.pi_web_port(root, cfg)
        decision = harness.web_probe(paths, db, port, cancelled, row['result'])
        if decision not in ('ready', 'cli'):
            return decision
        fallback = decision == 'cli'
    if cancelled():
        return 'idle'
    options = harness.launch_args(paths, cfg, trigger=plan.trigger, fallback=fallback, port=port)
    data = harness.prefetch(paths, cfg, options['env']) if cfg['initial'] else None
    if data is not None and port is not None:
        # A directory scan may take seconds. Don't rely on a stale idle or
        # connection-refused observation when choosing the delivery route.
        current = harness.web_probe(paths, db, port, cancelled, row['result'])
        if current != decision:
            return current if current in ('web_busy', 'web_unknown') else 'idle'
    grant = options['env'].get('YONDER_WAKE_CONTEXT') if data is not None else None
    snapshot = {}
    if refresh is not None:
        # The final poll delivers events and permitted mail from one snapshot.
        delivery = {} if data is not None else None
        if grant is not None:
            guild, member, room = grant.split(':')
            if f'{guild}:{member}' != cfg['owner']:
                raise ValueError('check YONDER_WAKE_CONTEXT owner')
            delivery.update(context_guild_id=guild, context_member_id=member, context_room_id=room)
        batch = refresh(delivery=delivery)
        if batch is None:
            return 'idle'
        acknowledge, snapshot = batch
        if data is not None:
            data['events'] = snapshot['events']
    elif data is not None or (cfg['wake_check'] == settings.BUILTIN and now < row['due']):
        snapshot = harness.delivery_snapshot(paths, cfg, grant)
        if cfg['wake_check'] == settings.BUILTIN and now < row['due']:
            reasons = policy.wake_reasons(dict(
                dm_unread=snapshot['chat']['unread']['dm'], dm_state=snapshot['chat'].get('dm_state'),
                opportunities=snapshot['opportunities']['total'], submitted=snapshot['review_counts']['submitted'],
                jury_count=snapshot['jury_count']))
            now = int(time.time())
            plan = checked_plan(db, row, cfg, now, 'wake' if reasons else 'idle', reasons)
            if plan.action != 'wake':
                return plan.action
            options = harness.launch_args(paths, cfg, trigger=plan.trigger, fallback=fallback, port=port)
    if data is not None:
        harness.mail(data, snapshot)
    now = int(time.time())
    if cancelled() or not policy.can_start(row, cfg, now, event=event):
        return 'idle'
    if port is not None and harness.pi_web_port(root, cfg) != port:
        return 'idle'
    initial = harness.initial_input(options, cfg, data) if data is not None else None
    charge = policy.charge(row, cfg, now)
    request = root / 'wake-after'
    request.unlink(missing_ok=True)
    token = secrets.token_hex(32)
    options['env']['YONDER_SESSION'] = token
    options['env']['YONDER_WAKE_REASON'] = plan.trigger
    # Commit before spawning: even an ambiguous start spends one slot. The file
    # lock spans the child lifetime, but pause/status do not need that lock.
    with db:
        db.execute('BEGIN IMMEDIATE')
        if cancelled():
            return 'idle'
        claimed = db.execute('''UPDATE clock SET day=?, used=?, started=?, due=?,
                              result=1, exit_code=NULL, early=0 WHERE paused=0''', charge)
        if claimed.rowcount and acknowledge is not None:
            previous = db.execute('SELECT positions FROM listener').fetchone()[0]
            # Charge and consume the batch together, even on an ambiguous launch.
            acknowledge()
    if not claimed.rowcount:
        return 'idle'
    header = clock.request_header(token)
    # Bind only verified routing metadata, never preloaded letters or memory, to this one delivery.
    trigger = json.dumps(dict(reason=plan.trigger, events=snapshot.get('events', []),
                              dm_state=snapshot.get('chat', {}).get('dm_state'), node_id=snapshot.get('node_id'))).encode()
    options['env']['YONDER_DELIVERY'] = delivery_code(header, cfg['owner'], trigger)
    record = root / 'wake-trigger'
    record.unlink(missing_ok=True)
    try:
        with record.open('xb') as stream:
            stream.write(trigger)
        with request.open('xb') as stream:
            stream.write(header)
        result, code, _ = harness.session(db, options, cfg['timeout'], stopping, initial=initial)
        delay = clock.appointment(request, cfg, token) if result == 'ok' else None
    finally:
        request.unlink(missing_ok=True)
        record.unlink(missing_ok=True)
    end = int(time.time())
    due, early = policy.next_due(charge.due, end, delay)
    with db:
        if event and result == 'launch_error':
            # No child existed. Keep the charge but let a restarted listener
            # re-query this batch. Never do this after an uncertain delivery.
            db.execute('UPDATE listener SET positions=? WHERE generation=?', (previous, generation))
        finished = db.execute("UPDATE clock SET due=?, result=?, exit_code=?, early=? WHERE result=1",
                              (due, clock.RESULTS.index(result), code, early))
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
    if action in ('schedule', 'cancel'):
        clock.change_request(root, db, getattr(args, 'seconds', None))
        return 0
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
        row = clock.state(db)
        cfg = settings.config(root)
        due, used = policy.eligible(row, cfg, int(time.time()))
        print(json.dumps(dict(row, eligible_at=due, used_today=used, daily_limit=cfg['daily_limit'],
                              timeout=cfg['timeout'], wake_check_enabled=bool(cfg['wake_check']),
                              wake_event_rules=len(cfg['wake_events']))))
        return 0
    if action == 'check':
        cfg = settings.config(root)
        harness.launch_args(paths, cfg)
        if cfg['wake_check']:
            harness.launch_args(paths, cfg, checking=True)
        print('local files and executable found; no session started')
        return 0
    try:
        import fcntl
    except ImportError:
        raise ValueError('resident needs POSIX file locking (e.g. Linux)') from None
    lock_name = 'listen.lock' if action == 'listen' else 'clock.lock'
    with (root / lock_name).open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if action == 'tick':
                print('busy')
                return 0
            raise ValueError('another runner is active') from None
        if action == 'listen':
            return listener.listen(paths, db, settings.config(root), stopping, tick=tick)
        if action == 'recover':
            (root / 'wake-after').unlink(missing_ok=True)
            (root / 'wake-trigger').unlink(missing_ok=True)
            with db:
                db.execute('UPDATE clock SET result=5, paused=1 WHERE result IN (1,2,3)')
            return 0
        result = tick(paths, db, settings.config(root), stopping)
    print(result)
    return int(result not in ('idle', 'ok', 'web_busy', 'web_unknown'))


def run(argv):
    parser = argparse.ArgumentParser(prog='yonder resident', description=__doc__,
                                     epilog='Optional Linux host setup: references/resident.md')
    subs = parser.add_subparsers(dest='action', required=True)
    for name, help_text in {
        'identity': 'show online node and owner IDs for host setup only',
        'init': 'verify owner and create a paused clock under the selected member home',
        'probe': 'query the bundled lobby check without a model or scheduler',
        'schedule': 'request an earlier wake after this successful session',
        'cancel': 'withdraw this session’s request',
        'check': 'validate local files, clock configuration and executable without probing or launching',
        'status': 'show clock, appointment and usage',
        'pause': 'pause and request cancellation of an active session',
        'resume': 'allow future ticks to launch sessions',
        'tick': 'check once; pi-web defers without charge on web_busy or web_unknown',
        'listen': 'watch subscribed wake_events until paused or interrupted (host only)',
        'reset-events': 'while paused, discard listener positions after rechecking originals',
        'recover': 'after stopping orphaned processes, mark an interrupted clock paused',
    }.items():
        sub = subs.add_parser(name, help=help_text, description=help_text)
        if name == 'init':
            sub.add_argument('--harness', required=True, choices=settings.PRESETS,
                             help='pi-web prefers a trusted local web session, falling back to headless pi')
            sub.add_argument('--workspace', required=True, help='absolute project directory')
            sub.add_argument('--owner', required=True, help='verified guild_id:member_id from resident identity')
        if name == 'schedule':
            sub.add_argument('seconds')
    args = parser.parse_args(argv)
    if 'YONDER_SESSION' in os.environ and args.action not in ('status', 'schedule', 'cancel', 'probe'):
        parser.error('host action unavailable in a resident session')
    home, key = os.getenv('YONDER_HOME'), os.getenv('YONDER_KEY')
    if any(p is not None and not Path(p).is_absolute() for p in (home, key)):
        parser.error('use absolute YONDER_HOME and YONDER_KEY paths')
    # A working directory must never select an executable resident.toml.
    if home is None and key is None:
        home = Path.home() / '.yonder'
    paths = MemberPaths.select(home, key)
    os.umask(0o077)
    if os.name != 'posix':
        parser.error('resident needs a POSIX host (e.g. Linux)')
    settings.private(paths.home, directory=True)
    root = paths.home / 'resident'
    if args.action in ('identity', 'probe'):
        extra = ['YONDER_PORT'] if 'YONDER_PORT' in os.environ else []
        if args.action == 'identity':
            me = harness.query(paths, extra, 'me')
            print(f"node {me['node_id']}\nowner {me['guild_id']}:{me['member_id']}")
            return 0
        if root.exists():
            settings.private(root, directory=True)
            cfg = settings.config(root)
            extra = harness.check_env(cfg)
            harness.verify_owner(paths, cfg['owner'], extra)
        print(harness.client_output(settings.BUILTIN, paths, extra).decode().strip())
        return 0
    if not hasattr(os, 'waitid') or not hasattr(os, 'WNOWAIT'):
        parser.error('resident needs waitid with WNOWAIT (e.g. Linux)')
    if args.action == 'init':
        init(paths, args.harness, args.owner, args.workspace)
        return 0
    settings.private(root, directory=True)
    stopped = False

    def stop(*_):
        nonlocal stopped
        stopped = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    database = root / 'clock.db'
    settings.private(database)
    mode = 'ro' if args.action in ('status', 'schedule', 'cancel', 'check') else 'rw'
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
