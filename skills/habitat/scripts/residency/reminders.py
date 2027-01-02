"""Consent, one-shot wake cursors and coalesced knocks; no mailbox or message bodies."""
import re
import sqlite3
import time

from . import harness, ledger, settings, store


def prepare(paths, cfg, args):
    args.watches = {}
    args.arrived = {}
    if args.knocks == 'on' and not cfg['doorbell']:
        raise ValueError('ask the host to enable doorbell')
    for ref in args.once + [s for s in args.on if s.startswith('⟬')]:
        if not cfg['mail']:
            raise ValueError('ask the host to enable mail reminders')
        if ref in args.watches or ref in args.arrived or ref in args.off:
            raise ValueError('choose one arrangement per original')
        result = harness.query(paths.home, 'notices', ref=ref)
        notice = result.pop('notice', None)
        if ref in args.once and notice:
            args.arrived[ref] = notice  # This wait is over; don't schedule a second wake-up.
            args.off.append(ref)
        else:
            args.watches[ref] = dict(result, once=ref in args.once)


def update(plan, args):
    if args.knocks:
        plan['knocks'] = args.knocks == 'on'
    watches = plan.get('watches', {})
    for ref in args.off:
        watches.pop(ref, None)
    for ref, watch in args.watches.items():
        previous = watches.get(ref)
        if previous and previous['token'] == watch['token']:
            # Renewing a watch must not skip mail waiting for the next tick.
            watch['after'] = previous['after']
        watches[ref] = watch
    if watches:
        plan['watches'] = watches
    args.on = [s for s in args.on if not s.startswith('⟬')]
    args.off = [s for s in args.off if not s.startswith('⟬')]


def display(plan, active):
    view = dict(plan, on=active)
    for ref, watch in view.pop('watches', {}).items():
        view.setdefault('once' if watch['once'] else 'on', []).append(ref)
    return view


def knock(paths, cfg, ref):
    if not re.fullmatch('⟬U[1-9][0-9]*⟭', ref):
        raise ValueError('choose a member')
    if not cfg['doorbell'] or not paths.named:
        return
    try:
        route = harness.query(paths.home, 'resolve', ref=ref)
    except (ValueError, OSError):
        return
    for home in paths.home.parent.iterdir():
        if home == paths.home:
            continue
        try:
            root = home / 'resident'
            settings.private(home, directory=True)
            settings.private(root, directory=True)
            if not settings.config(root)['doorbell']:
                continue
            with store.open_home(root) as db, db:
                if not store.get(db, 'plan', {}).get('knocks'):
                    continue
                sender = harness.query(home, 'knock', **route)['sender']
                db.execute('BEGIN IMMEDIATE')
                plan = store.get(db, 'plan', {})
                if plan.get('knocks') and time.time() >= ledger.quiet_until(db, plan):
                    store.put(db, 'knock', [sender, int(time.time())])
        except (ValueError, OSError, sqlite3.Error):
            continue  # No residence, presence or refusal oracle.


def pending(paths, db, cfg, plan):
    notices = []
    if db.execute("SELECT 1 FROM sqlite_schema WHERE name='notices'").fetchone():
        notices = [code for code, in db.execute('SELECT code FROM notices')]
    lines = ['有一封邀请到了 ' + code for code in notices]
    bell = store.get(db, 'knock') if cfg['doorbell'] and plan.get('knocks') else None
    if bell and bell[1] <= time.time() < bell[1] + 300:
        lines.append(bell[0] + ' 敲了敲门。')
    updates = {}
    if cfg['mail']:
        for ref, watch in plan.get('watches', {}).items():
            try:
                result = harness.query(paths.home, 'notices', ref=ref, watching=True, **watch)
            except (OSError, ValueError):
                continue  # An offline guild must not stop another alarm or consume this one.
            if result.get('notice'):
                lines.append(result['notice'])
                updates[ref] = result['after']
    if not lines:
        return None

    def consume():
        current = store.get(db, 'plan', {})
        if updates:
            for ref, cursor in updates.items():
                if current['watches'][ref]['once']:
                    del current['watches'][ref]
                else:
                    current['watches'][ref]['after'] = cursor
            store.put(db, 'plan', current)
        if notices:
            db.executemany('DELETE FROM notices WHERE code=?', [(x,) for x in notices])
        if bell and store.get(db, 'knock') == bell:
            store.put(db, 'knock', None)

        def undo():
            if updates and store.get(db, 'plan', {}) == current:
                current['watches'] = plan['watches']
                store.put(db, 'plan', current)
            if notices:
                db.executemany('INSERT OR IGNORE INTO notices VALUES (?)', [(x,) for x in notices])
            if bell and not store.get(db, 'knock'):
                store.put(db, 'knock', bell)
        return undo

    return lambda: (consume, dict(notice='\n'.join(dict.fromkeys(lines))))
