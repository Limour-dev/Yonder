"""Subscribe without consuming a pending wake before the clock charge."""
import sys
import time

from .clock import state
from .harness import check_env, query, verify_owner
from .policy import eligible
from .positions import EventPositions
from .settings import config, subscriptions


def listen(paths, db, cfg, stopping, *, tick):
    import fcntl
    root = paths.home / 'resident'
    sources = subscriptions(cfg['wake_events'])
    if not sources or state(db)['paused']:
        print('idle')
        return 0
    cache = EventPositions(db, cfg['owner'], sources)
    extra = check_env(cfg)

    def cancelled():
        return stopping() or cache.cancelled() or state(db)['paused'] or config(root) != cfg

    def delay(seconds):
        for _ in range(seconds):
            if cancelled():
                break
            time.sleep(1)

    def poll(seconds=0, *, delivery=None):
        nonlocal status
        reply = query(paths, extra, 'poll', sources=sources, previous=cache.previous,
                      seconds=seconds, delivery=delivery)
        if cancelled():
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
            return lambda: cache.save(updates), reply
        if updates:
            cache.save(updates)
        return None

    verify_owner(paths, cfg['owner'], extra)
    retry, backoff, status = 1, 2, 200
    while not cancelled():
        batch = poll(10)
        if batch:
            with (root / 'clock.lock').open('a') as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    result = 'busy'
                else:
                    result = tick(paths, db, cfg, cancelled, acknowledge=batch[0], refresh=poll)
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
        if result in ('web_busy', 'web_unknown'):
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
