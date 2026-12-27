"""Subscribe without consuming a pending wake before the clock charge."""
import hashlib
from pathlib import Path
import sys
import time

from .clock import lock, state
from .harness import query, verify_owner
from . import delivery, life
from .policy import eligible
from .positions import EventPositions
from .settings import Paths, config, subscriptions


def lock_name(signal):
    return 'listen-' + hashlib.sha256(signal.encode()).hexdigest() + '.lock'


def listen(paths, db, cfg, stopping, *, tick, signal=None):
    root = paths.home / 'resident'
    if signal is None and paths.guild:
        member, owner = paths, cfg['owner']
        sources = subscriptions(cfg['wake_events'])
    else:
        if signal not in cfg['signals'] or paths.guild:
            raise ValueError('select one authorized --signal')
        grant = cfg['signals'][signal]
        key = Path(grant['key'])
        member, owner = Paths(key.parent, guild=True), grant['owner']
        sources = subscriptions(grant['events'])
    if not sources or state(db)['paused']:
        print('idle')
        return 0
    cache = EventPositions(db, owner, sources, signal)
    port = cfg['port']

    def cancelled():
        return stopping() or cache.cancelled() or state(db)['paused'] or config(root) != cfg

    def delay(seconds):
        for _ in range(seconds):
            if cancelled():
                break
            time.sleep(1)

    def poll(seconds=0):
        nonlocal status
        if not interested():
            return None
        # Only the final, consent-checked poll can leave a link in this home's address book.
        target = {'resident_home': str(paths.home), 'owner': owner} if signal and not seconds else {}
        reply = query(member, port, 'poll', sources=sources, previous=cache.previous, seconds=seconds, **target)
        if cancelled() or not interested():
            return None
        if 'baseline' in reply:
            cache.save(reply['baseline'])  # Durable before the first long poll.
            return None
        status = reply['status']
        if status == 409:
            if reply.get('error') == 'identity_changed':
                raise ValueError('listener identity changed; verify node, guild and member, do not reset')
            raise ValueError('check listener positions and originals; pause before reset-events')
        if status != 200:
            return None
        if seconds and reply.get('initialized'):
            print('new listener positions; recheck originals for earlier changes', flush=True)
        if reply.get('reading'):
            delay(1)  # Let an active reader flush and mark the batch first.
            return None
        updates = reply.pop('updates')
        if reply['events']:
            return lambda: cache.save(updates), dict(reply, signal=signal)
        if updates:
            cache.save(updates)
        return None

    def interested():
        if signal is None:
            return True
        plan = life.get(db, 'plan', {})
        return life.interested(plan, cfg, signal) and time.time() >= plan.get('quiet_until', 0)

    verified = False
    retry, backoff, status = 1, 2, 200
    while not cancelled():
        if not interested():
            delay(1)
            continue
        if not verified:
            verify_owner(member, owner, port)
            verified = True
        batch = poll(10)
        if batch:
            with lock(root) as acquired:
                result = tick(paths, db, cfg, cancelled, refresh=poll) if acquired else 'busy'
        if cancelled():
            break
        if status == 429 or 500 <= status < 600:
            print('listener unavailable; retrying', file=sys.stderr, flush=True)
            delay(retry)
            retry = min(retry * 2, 60)
            continue
        if status != 200:
            raise ValueError(f'listener refused ({status}); verify me and source access; retain positions')
        retry = 1
        if not batch:
            backoff = 2
            continue
        if result in delivery.DEFERRED:
            print(result, flush=True)
            delay(backoff)
            backoff = min(backoff * 2, 60)
            continue
        backoff = 2
        if result in ('busy', 'idle'):
            delay(1)
            while not cancelled():
                now = int(time.time())
                due, _ = eligible(state(db), cfg, now, event=True)
                if now >= due:
                    break
                delay(min(60, due - now))
        else:
            print(result, flush=True)
            if result not in ('ok', 'stopped'):
                return 1
    return 0
