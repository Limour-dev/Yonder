"""Resume subscribed events without consuming a pending wake before charge."""
from contextlib import closing
import os
import sys
import time

from .clock import state
from .harness import check_env, verify_owner
from .policy import eligible, matches
from .positions import EventPositions
from .settings import config, subscriptions


def listen(paths, db, cfg, stopping, *, tick):
    import fcntl
    from ..client import wait_client
    from ..client.client_rpc import connection
    from ..client.transport import TransportError
    from ..client.addresses import origin_of
    from ..client.brief import References

    root = paths.home / 'resident'
    sources, states = subscriptions(cfg['wake_events'])
    if not sources or state(db)['paused']:
        print('idle')
        return 0
    cache = EventPositions(db, cfg['owner'], sources)

    def cancelled():
        return stopping() or cache.cancelled() or state(db)['paused'] or config(root) != cfg

    def delay(seconds):
        for _ in range(seconds):
            if cancelled():
                break
            time.sleep(1)

    verify_owner(paths, cfg['owner'], check_env(cfg))
    member = paths.load()
    port = int(os.environ['YONDER_PORT']) if check_env(cfg) else None
    status, resolved = connection(paths, member.connection, port)
    if status != 200:
        raise ValueError('check listener connection settings')
    port, origin, public, endpoint = resolved
    retry = 1
    with closing(wait_client.WaitSession(member, port, origin, public)) as listener:
        def poll(seconds=0, *, delivery=None):
            nonlocal status
            commits = []
            try:
                status, reply = wait_client.resume(listener, cache, sources, False, time.monotonic() + seconds,
                                                   commits, latest_incoming=True, delivery=delivery)
            except TransportError as exc:
                if exc.connection == 'tls' and not exc.transient:
                    raise
                status = 503
                print(f'listener {exc.connection}: {exc.reason}; positions retained', file=sys.stderr, flush=True)
                return None
            except (KeyError, TypeError, IndexError, RecursionError, ValueError) as exc:
                if cancelled():
                    return None
                if isinstance(exc, wait_client.Damaged):
                    raise ValueError('damaged listener positions; verify me and originals before reset-events') from None
                status = 502
                print('invalid listener response; positions retained', file=sys.stderr, flush=True)
                return None
            if cancelled():
                return None
            if status == 409 and reply.get('error') in ('cursor_lost', 'source_changed'):
                raise ValueError('listener source changed or cursor lost; review originals, then pause before reset-events')
            if status == 409 and reply.get('error') == 'identity_changed':
                raise ValueError('listener identity changed; verify node, guild and member, do not reset')
            if status != 200:
                return None
            if seconds and reply.get('initialized'):
                print('new listener positions; recheck originals for earlier changes', flush=True)
            if events := [e for e in reply['events'] if matches([e], states)]:
                # Give an active local reader first chance to flush and mark this batch.
                # No cursor commit on deferral: if it dies or delivery fails we still wake.
                if all(e['kind'] in ('dm', 'group') and wait_client.active_reader(paths.home, e['room_id'])
                       for e in events):
                    delay(1)
                    return None
                if delivery is not None:
                    # The trigger and listener positions still use the original IDs.
                    refs = References(origin_of(reply))
                    visible = refs.shorten({
                        'notices': events, 'chat': reply['chat'], 'context': reply.get('context')})
                    reply.update(visible)
                return commits[0], reply | {'events': events}
            for commit in commits:
                commit()
            return None

        backoff = 2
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
