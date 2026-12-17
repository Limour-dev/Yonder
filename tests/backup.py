"""Online SQLite backup under write load. Only use temporary synthetic guilds."""

import argparse
import asyncio
from datetime import datetime, timezone
from functools import partial
import json
from pathlib import Path
import tempfile
import time
from unittest.mock import patch

from tests.capacity import POST, TIMERS, TimedLock, audit, seed, seed_timers, summary, writer_session
from tests.guild import key_hash
from yonder import server, service, store, transitions
from yonder.validation import PAGE_SIZE


def online_copy(directory, target, started):
    wal = directory / (store.DB_NAME + '-wal')
    initial = wal.stat().st_size
    start = time.monotonic()
    started()
    store.backup(directory, target)
    end = time.monotonic()
    return start, end, initial, wal.stat().st_size


async def exercise(app, publisher, target, posts):
    lock = app.writer = TimedLock()
    receipts = {}

    async def post(key):
        request = publisher, 'post', POST, key
        status, receipt = await app.outcome(*request)
        if status != 200 or key in receipts:
            raise RuntimeError('expected a new post')
        receipts[key] = receipt
        if await app.outcome(*request) != (200, receipt):
            raise RuntimeError('replay did not return the original receipt')

    async def stream(first):
        for index in range(first, posts, 2):
            await post(f'load-{index}')

    # Bound the snapshot on both sides even if the copy finishes very quickly.
    await post('before')
    lock.scanner = asyncio.current_task()
    batches = [await app.scan()]
    loop = asyncio.get_running_loop()
    started = asyncio.Event()
    async with asyncio.TaskGroup() as group:
        copy = group.create_task(asyncio.to_thread(online_copy, app.directory, target,
                                                   partial(loop.call_soon_threadsafe, started.set)))
        await started.wait()
        group.create_task(stream(0))
        group.create_task(stream(1))
        await asyncio.sleep(0)  # queue the second scan behind the first two new posts
        batches.append(await app.scan())
    batches.append(await app.scan())
    lock.scanner = None
    await post('after')
    if batches != [PAGE_SIZE, PAGE_SIZE, TIMERS - 2 * PAGE_SIZE] or len(receipts) != posts + 2:
        raise RuntimeError('unexpected live workload')

    start, end, initial, final = copy.result()
    waits = [wait for wait, (acquired, _) in zip(lock.writes, lock.holds, strict=True)
             if start <= acquired <= end]
    scan = lock.scans[1]
    return receipts, dict(backup_ms=round((end - start) * 1000, 3),
                          wal_start_bytes=initial, wal_end_bytes=final, wal_growth_bytes=final - initial,
                          write_wait_ms=summary(waits, 3) if waits else None,
                          scan_wait_ms=round((scan.acquired - scan.waiting) * 1000, 3),
                          scan_acquired_during_backup=start <= scan.acquired <= end)


def check_prefix(live, snapshot, missing):
    # In this workload each concurrent transaction adds one event and transfer
    # per new post or expired attempt. No updates, deletes or VACUUM on these tables.
    for table, order in [('events', 'rowid'), ('transfers', 'seq')]:
        query = f'SELECT * FROM {table} ORDER BY {order}'
        source = live.execute(query)
        for row in snapshot.execute(query):
            if row != source.fetchone():
                raise RuntimeError(f'snapshot is not a prefix of live {table}')
        if sum(1 for _ in source) != missing:
            raise RuntimeError(f'unexpected number of missing {table}')


def restore(directory, target, publisher, worker, tasks, receipts, history, clock):
    def verify(path, settled, posts):
        audit(path, publisher, worker, settled, posts, history, TIMERS - len(settled), 0,
              peers={}, load_pair=(publisher, worker), writer_handle=publisher)

    verify(directory, tasks, receipts)
    report = server.inspect_guild(target, clock=clock)
    timers = report['timers']
    due = timers['due_count']
    if (due not in (TIMERS - PAGE_SIZE, TIMERS - 2 * PAGE_SIZE) or timers['active_count'] != due
            or timers['due_deposit_g'] != due * POST['deposit_g']):
        raise RuntimeError('snapshot split an expiry batch or lost a deposit')
    with store.connect(directory, readonly=True) as live, store.connect(target, readonly=True) as snapshot:
        keys = snapshot.execute("SELECT request_key FROM events WHERE action='post'")
        saved = {key: receipts[key] for key, in keys if key in receipts}
        if 'before' not in saved or 'after' in saved:
            raise RuntimeError('snapshot outside the expected commit interval')
        check_prefix(live, snapshot, len(receipts) - len(saved) + due)
        # Tied deadlines do not guarantee a particular task order. Use the actual
        # committed ledger, not the order in which the attempts were seeded.
        refunds = live.execute('''SELECT a.task_id FROM transfers f JOIN attempts a ON a.id=f.reference
                                  JOIN events e ON e.id=f.event_id WHERE f.kind='return' AND e.action='timeout'
                                  ORDER BY f.seq LIMIT ?''', (TIMERS - due,))
        settled = [f'{r[0]:016x}' for r in refunds]
    verify(target, settled, saved)
    # Only replay receipts present in the snapshot. A missing key would create a NEW order.
    with store.connect(target):
        for key, receipt in saved.items():
            if service.execute(target, publisher, 'post', POST, key) != receipt:
                raise RuntimeError('restored receipt mismatch')
        batches = [transitions.expire_due(target, clock=clock) for _ in range(3)]
    if batches != [min(due, PAGE_SIZE), max(0, due - PAGE_SIZE), 0]:
        raise RuntimeError('unexpected expiry batches after restore')
    verify(target, tasks, saved)
    return dict(saved_posts=len(saved), omitted_posts=len(receipts) - len(saved),
                due_count=due, restored_batches=batches)


def drill(root, posts, history):
    directory, target = root / 'guild', root / 'snapshot'
    publisher, worker = key_hash(), key_hash()
    seed(directory, publisher, worker, history, 0, 0, reconcile_orders=False, reopen=None, records=None)
    tasks, timestamp = seed_timers(directory, publisher, worker)
    deadline = datetime.fromtimestamp(timestamp, timezone.utc).isoformat(timespec='microseconds')

    def clock():
        return deadline

    app = server.GuildServer(directory)
    with (patch.object(server, 'expire_due', partial(transitions.expire_due, clock=clock)),
          writer_session(app, 'reuse') as stats):
        receipts, window = asyncio.run(exercise(app, publisher, target, posts))
    if stats['opens'] != 1 or stats['requests'] != 2 * len(receipts) + 3:
        raise RuntimeError('unexpected writer request counts')
    recovery = restore(directory, target, publisher, worker, tasks, receipts, history, clock)
    return dict(history=history, live_posts=len(receipts), backup=window,
                write_connection=stats, recovery=recovery)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--posts', type=int, default=256, help='posts racing the copy (2..1000)')
    parser.add_argument('--history', type=int, default=0, help='previously completed commissions (0..10000)')
    args = parser.parse_args()
    if not 2 <= args.posts <= 1000 or not 0 <= args.history <= 10000:
        parser.error('expected --posts 2..1000 and --history 0..10000')
    with tempfile.TemporaryDirectory() as tmp:
        print(json.dumps(drill(Path(tmp), **vars(args)), indent=2))


if __name__ == '__main__':
    main()
